"""Job model of the app: protocol events, overall fraction, remaining time, reading the process output, cancelling
what depended on a step that failed or was cancelled, and a cancel that waits for the process to really end."""
import json

import pytest
from job_queue_double import StubbornProcess, end_job, enqueue_stage, held_queue, idle_queue, job_process

from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.jobs import (
    Job,
    JobQueue,
    JobRequest,
    JobStatus,
    StepStatus,
    apply_event,
    dependent_stages,
    last_log_line,
    last_traceback,
    settle_steps,
)
from zapada.app.tasks.step_groups import job_groups
from zapada.errors import NO_ERROR, UNEXPECTED_ERROR, ErrorInfo
from zapada.progress import PREFIX
from zapada.runtime import device, resource_budget
from zapada.runtime.resource_budget import DEFAULT_MANUAL_CPU_JOBS
from zapada.works.work import WorkPaths


def event(**fields) -> dict:
    return fields


def plan(job: Job, *steps: tuple[str, float]) -> None:
    apply_event(job, event(event="plan", steps=[{"id": step, "weight": weight} for step, weight in steps]), 0.0)


def test_step_transitions_and_weighted_fraction():
    job = Job(1, "Import", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("metadata", 1), ("download-video", 3))
    assert job.overall_fraction() == 0.0
    apply_event(job, event(event="start", step="metadata"), 1.0)
    assert job.step("metadata").status == StepStatus.RUNNING
    assert job.step("metadata").fraction is None
    apply_event(job, event(event="done", step="metadata"), 2.0)
    assert job.overall_fraction() == pytest.approx(0.25)
    apply_event(job, event(event="progress", step="download-video", done=50, total=100, unit="bytes",
                           rate=10.0, remaining=5.0), 3.0)
    assert job.step("download-video").status == StepStatus.RUNNING
    assert job.current_step.id == "download-video"
    assert job.overall_fraction() == pytest.approx(0.25 + 0.75 * 0.5)
    apply_event(job, event(event="done", step="download-video"), 4.0)
    assert job.step("download-video").done == 100
    assert job.step("download-video").duration(9.0) == pytest.approx(1.0)
    assert job.overall_fraction() == pytest.approx(1.0)


def test_an_indeterminate_step_counts_zero_and_a_skipped_one_whole():
    job = Job(1, "Score", ["score"], status=JobStatus.RUNNING)
    plan(job, ("tempo-map", 1), ("engrave", 1))
    apply_event(job, event(event="skip", step="tempo-map"), 1.0)
    apply_event(job, event(event="start", step="engrave"), 1.0)
    assert job.step("tempo-map").status == StepStatus.SKIPPED
    assert job.overall_fraction() == pytest.approx(0.5)


def group_of(job: Job, group_id: str):
    return next(group for group in job_groups(job) if group.id == group_id)


def test_a_group_already_up_to_date_reads_as_done_with_the_time_of_its_earlier_run():
    job = Job(1, "Notes", ["transcribe-tracks"], status=JobStatus.RUNNING)
    apply_event(job, event(event="plan", steps=[{"id": "bass:read", "weight": 1, "group": "track:bass"},
                                                {"id": "bass:find", "weight": 1, "group": "track:bass"}]), 0.0)
    apply_event(job, event(event="skip", step="bass:read", up_to_date=True, seconds=3.2), 5.0)
    apply_event(job, event(event="skip", step="bass:find", up_to_date=True), 5.0)
    group = group_of(job, "track:bass")
    assert group.is_up_to_date and group.status == StepStatus.DONE
    assert group.duration(99.0) == pytest.approx(3.2)
    assert group.fraction == 1.0


def test_a_group_up_to_date_without_known_seconds_has_no_time():
    job = Job(1, "Notes", ["transcribe-tracks"], status=JobStatus.RUNNING)
    apply_event(job, event(event="plan", steps=[{"id": "bass:read", "weight": 1, "group": "track:bass"}]), 0.0)
    apply_event(job, event(event="skip", step="bass:read", up_to_date=True), 5.0)
    assert group_of(job, "track:bass").duration(9.0) is None


def test_a_real_skip_stays_skipped_and_keeps_its_reason():
    job = Job(1, "Voice", ["transcribe-tracks"], status=JobStatus.RUNNING)
    apply_event(job, event(event="plan", steps=[{"id": "voice:read", "weight": 1, "group": "track:voice"},
                                                {"id": "choir:read", "weight": 1, "group": "track:choir"}]), 0.0)
    reason = ErrorInfo("discarded-vocals")
    apply_event(job, event(event="skip", step="voice:read", error=reason.to_payload()), 1.0)
    apply_event(job, event(event="skip", step="choir:read"), 1.0)
    voice, choir = group_of(job, "track:voice"), group_of(job, "track:choir")
    assert voice.status == choir.status == StepStatus.SKIPPED
    assert not voice.is_up_to_date and not choir.is_up_to_date
    assert job.step("voice:read").skip_reason == reason


def test_a_step_that_starts_again_forgets_it_was_up_to_date():
    job = Job(1, "Notes", ["transcribe-tracks"], status=JobStatus.RUNNING)
    plan(job, ("bass:read", 1))
    apply_event(job, event(event="skip", step="bass:read", up_to_date=True, seconds=2.0), 1.0)
    apply_event(job, event(event="start", step="bass:read"), 2.0)
    step = job.step("bass:read")
    assert not step.is_up_to_date and step.earlier_seconds is None and step.status == StepStatus.RUNNING


def test_a_failure_and_what_was_still_running():
    job = Job(1, "Video", ["analyze"], status=JobStatus.RUNNING)
    plan(job, ("scan", 1), ("write-midi", 1))
    apply_event(job, event(event="start", step="scan"), 1.0)
    apply_event(job, event(event="fail", step="write-midi", error="disk full"), 2.0)
    assert job.failed_step.id == "write-midi"
    assert job.failed_step.error == ErrorInfo(detail="disk full")
    job.status = JobStatus.FAILED
    settle_steps(job, 3.0)
    assert job.step("scan").status == StepStatus.CANCELLED
    assert job.step("scan").error == NO_ERROR
    cancelled = Job(2, "Video", ["analyze"], status=JobStatus.CANCELLED)
    plan(cancelled, ("scan", 1))
    apply_event(cancelled, event(event="start", step="scan"), 1.0)
    settle_steps(cancelled, 2.0)
    assert cancelled.step("scan").status == StepStatus.CANCELLED


def test_a_step_outside_the_plan_is_appended():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    plan(job, ("a", 1))
    apply_event(job, event(event="start", step="b"), 1.0)
    assert [step.id for step in job.steps] == ["a", "b"]


def test_without_a_plan_there_is_no_fraction_unless_done():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    assert job.overall_fraction() is None
    job.status = JobStatus.DONE
    assert job.overall_fraction() == 1.0


def test_remaining_time_from_the_cli_on_the_last_step_and_from_the_slope_otherwise():
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    plan(job, ("a", 1), ("b", 1))
    for second in range(0, 11):
        apply_event(job, event(event="progress", step="a", done=second, total=10, unit="seconds",
                               rate=1.0, remaining=10 - second), float(second))
    # b is still ahead: the remaining time comes from the slope of the overall bar (5 % per second, 50 % left).
    assert job.remaining(10.0) == pytest.approx(10.0)
    apply_event(job, event(event="done", step="a"), 10.0)
    apply_event(job, event(event="progress", step="b", done=2, total=10, unit="seconds", rate=1.0,
                           remaining=8.0), 12.0)
    # Only b is left: what the CLI reported minus the time since the report.
    assert job.remaining(15.0) == pytest.approx(5.0)
    job.status = JobStatus.DONE
    assert job.remaining(15.0) is None


def test_transitive_dependencies():
    # The score and the sung voice are built from the notes of the transcription: if it fails, neither runs.
    assert dependent_stages("transcribe-tracks") == {"score", "sing-lyrics"}
    assert dependent_stages("analyze") == set()
    assert dependent_stages("fetch") >= {"transcribe-tracks", "analyze", "import-score", "score"}


def line(**fields) -> str:
    return PREFIX + json.dumps(fields)


def test_reading_the_output_splits_progress_from_the_log(qapp):
    now = [100.0]
    queue = JobQueue(clock=lambda: now[0])
    job = Job(1, "x", ["x"], status=JobStatus.RUNNING)
    changes, logs = [], []
    queue.job_changed.connect(changes.append)
    queue.log_appended.connect(lambda _job, text: logs.append(text))
    plan_line = line(event="plan", steps=[{"id": "a", "weight": 1}])
    queue._consume(job, plan_line[:20], is_final=False)
    assert job.steps == [] and changes == []
    queue._consume(job, plan_line[20:] + "\nhello\r\n" + line(event="start", step="a") + "\n50%\r60%", False)
    assert [step.id for step in job.steps] == ["a"]
    assert job.step("a").status == StepStatus.RUNNING
    assert logs == ["hello\n50%\n"]
    assert PREFIX not in job.log
    queue._consume(job, "", is_final=True)
    assert logs[-1] == "60%\n"
    queue._consume(job, PREFIX + "{broken\n", is_final=False)
    assert "{broken" in job.log


def test_when_a_step_fails_what_needed_it_is_cancelled(qapp, tmp_path):
    queue = idle_queue()
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage) for stage in
                ("fetch", "transcribe-piano-stem", "analyze", "score")]
    group = queue.enqueue_group("What is missing", tmp_path, requests)
    fetch = group.jobs[0]
    assert fetch.status == JobStatus.RUNNING
    end_job(queue, fetch, 1)
    statuses = {job.stage: job.status for job in group.jobs}
    assert statuses == {"fetch": JobStatus.FAILED, "transcribe-piano-stem": JobStatus.CANCELLED,
                        "analyze": JobStatus.CANCELLED, "score": JobStatus.CANCELLED}
    assert group.jobs[1].error
    assert group.status == JobStatus.FAILED
    assert 0.0 <= group.overall_fraction() < 1.0


@pytest.fixture
def queue_without_processes(qapp):
    """A queue whose steps start a process that runs nothing: it tests what the queue decides to start."""
    return idle_queue()


@pytest.fixture
def queue_that_starts_nothing(qapp):
    """A queue with no slot for anything: a step's preparation runs only when the test calls it."""
    return held_queue()


def test_when_the_transcription_fails_the_queued_score_does_not_run(queue_without_processes, tmp_path):
    queue = queue_without_processes
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage) for stage in
                ("transcribe-tracks", "analyze", "score")]
    transcription, analysis, score = queue.enqueue_group("Import", tmp_path, requests).jobs
    end_job(queue, transcription, 1)
    assert score.status == JobStatus.CANCELLED
    assert score.error == ErrorInfo("step-not-run")
    assert analysis.status == JobStatus.RUNNING


def test_a_failing_backup_fails_the_job_without_running_it(qapp, tmp_path):
    queue = idle_queue()
    finished = []
    queue.job_finished.connect(finished.append)

    def fail(_job):
        raise OSError("permission denied")

    job = queue.enqueue("Redo", ["analyze", str(tmp_path)], tmp_path, "analyze", fail)
    assert job.status == JobStatus.FAILED
    assert job.error == ErrorInfo("backup-failed", detail="permission denied")
    assert finished == [job]


# --- Scheduler: resources, dependencies and the audio milestone -------------------------------------------------------

def statuses(*jobs):
    return [job.status for job in jobs]


def test_the_gpu_runs_one_job_at_a_time_and_the_cpu_in_parallel(queue_without_processes, tmp_path):
    queue = queue_without_processes
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "transcribe-piano-stem")
    analysis = enqueue_stage(queue, tmp_path / "b", "analyze")
    assert statuses(first, second, analysis) == [JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.RUNNING]
    end_job(queue, first)
    assert first.status == JobStatus.DONE and second.status == JobStatus.RUNNING


def test_the_cpu_steps_of_a_work_run_beside_its_gpu_step_at_a_lower_priority(queue_without_processes, tmp_path):
    """While separate-others holds the GPU, the spectrograms of the tracks and of the mix of the same work (they do
    not need "other") start on the CPU, and only they are asked to lower their priority."""
    queue = queue_without_processes
    mega = enqueue_stage(queue, tmp_path, "separate-others")
    tracks_analysis = enqueue_stage(queue, tmp_path, "analyze-tracks")
    mix_analysis = enqueue_stage(queue, tmp_path, "analyze")
    assert statuses(mega, tracks_analysis, mix_analysis) == [JobStatus.RUNNING] * 3
    priority = [job_process(queue, job).processEnvironment().value(device.LOW_PRIORITY_ENV)
                for job in (mega, tracks_analysis, mix_analysis)]
    assert priority == ["", "1", "1"]


def test_the_disk_heavy_steps_never_all_run_at_once(queue_without_processes, tmp_path):
    queue = queue_without_processes
    mega = enqueue_stage(queue, tmp_path / "a", "separate-others")
    tracks_analysis = enqueue_stage(queue, tmp_path / "a", "analyze-tracks")
    fetch = enqueue_stage(queue, tmp_path / "b", "fetch")
    mix_analysis = enqueue_stage(queue, tmp_path / "a", "analyze")
    assert resource_budget.MAX_DISK_HEAVY_JOBS == 2
    assert statuses(mega, tracks_analysis, fetch, mix_analysis) == [
        JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.RUNNING]
    end_job(queue, tracks_analysis)
    assert fetch.status == JobStatus.RUNNING


def test_the_cpu_has_a_limit_of_jobs_at_once(queue_without_processes, tmp_path):
    queue = queue_without_processes
    jobs = [enqueue_stage(queue, tmp_path / str(number), "analyze") for number in range(DEFAULT_MANUAL_CPU_JOBS + 2)]
    assert [job.status for job in jobs].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS
    end_job(queue, jobs[0])
    assert [job.status for job in jobs].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_a_step_waits_for_its_prerequisite_and_for_the_same_step_of_its_work(queue_without_processes, tmp_path):
    queue = queue_without_processes
    fetch = enqueue_stage(queue, tmp_path, "fetch")
    score_import = enqueue_stage(queue, tmp_path, "import-score")
    other_work = enqueue_stage(queue, tmp_path / "other", "import-score")
    repeated = enqueue_stage(queue, tmp_path / "other", "import-score")
    assert statuses(fetch, score_import, other_work, repeated) == [
        JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.QUEUED]
    end_job(queue, fetch)
    assert score_import.status == JobStatus.RUNNING


def test_with_the_audio_ready_the_audio_steps_start_without_waiting_for_the_rest_of_the_fetch(
        queue_without_processes, tmp_path):
    queue = queue_without_processes
    fetch = enqueue_stage(queue, tmp_path, "fetch")
    transcription = enqueue_stage(queue, tmp_path, "separate-stems")
    analysis = enqueue_stage(queue, tmp_path, "analyze")
    score_import = enqueue_stage(queue, tmp_path, "import-score")
    assert statuses(transcription, analysis) == [JobStatus.QUEUED, JobStatus.QUEUED]
    milestones = []
    queue.job_milestone.connect(lambda job, milestone: milestones.append((job.stage, milestone)))
    job_process(queue, fetch).print_text(line(event="ready", milestone="audio") + "\n")
    assert milestones == [("fetch", "audio")] and fetch.milestones == ["audio"]
    assert statuses(transcription, analysis, score_import) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED]
    end_job(queue, fetch)
    assert score_import.status == JobStatus.RUNNING


def test_if_the_fetch_fails_after_the_audio_the_queued_analysis_goes_on(queue_without_processes, tmp_path):
    queue = queue_without_processes
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage) for stage in ("fetch", "analyze", "import-score")]
    fetch, analysis, score_import = queue.enqueue_group("Import", tmp_path, requests).jobs
    job_process(queue, fetch).print_text(line(event="ready", milestone="audio") + "\n")
    end_job(queue, fetch, 1)
    assert analysis.status == JobStatus.RUNNING
    assert score_import.status == JobStatus.CANCELLED


def test_cancelling_a_running_job_does_not_touch_the_ones_running_beside_it(queue_without_processes, tmp_path):
    queue = queue_without_processes
    analysis = enqueue_stage(queue, tmp_path / "a", "analyze")
    other = enqueue_stage(queue, tmp_path / "b", "analyze")
    queue.cancel(analysis)
    assert statuses(analysis, other) == [JobStatus.CANCELLED, JobStatus.RUNNING]


def test_if_the_process_dies_without_marking_a_step_that_step_fails_with_the_job_error():
    job = Job(1, "Video", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("download-video", 1), ("download-audio", 1))
    apply_event(job, event(event="start", step="download-video"), 1.0)
    apply_event(job, event(event="start", step="download-audio"), 1.0)
    job.status, job.error = JobStatus.FAILED, "Killed"
    settle_steps(job, 2.0)
    failed = [step for step in job.steps if step.status == StepStatus.FAILED]
    assert [(step.id, step.error) for step in failed] == [("download-video", "Killed")]
    assert job.step("download-audio").status == StepStatus.CANCELLED


def test_a_step_running_beside_the_one_that_failed_is_cancelled_and_the_failed_one_keeps_its_error():
    job = Job(1, "Video", ["fetch"], status=JobStatus.RUNNING)
    plan(job, ("download-video", 1), ("download-audio", 1))
    apply_event(job, event(event="start", step="download-video"), 1.0)
    apply_event(job, event(event="start", step="download-audio"), 1.0)
    apply_event(job, event(event="fail", step="download-audio", error="HTTP 404"), 2.0)
    job.status = JobStatus.FAILED
    settle_steps(job, 3.0)
    assert job.failed_step.id == "download-audio" and job.failed_step.error == ErrorInfo(detail="HTTP 404")
    assert job.step("download-video").status == StepStatus.CANCELLED


# --- Cancelling a running step
# ------------------------------------------------------------------------------------------

def test_a_cancelled_ai_step_keeps_the_gpu_until_its_process_ends(qapp, tmp_path):
    queue = idle_queue(create_process=StubbornProcess)
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "transcribe-piano-stem")
    changes = []
    queue.job_changed.connect(changes.append)
    queue.cancel(first)
    assert first.status == JobStatus.RUNNING and first.is_cancel_requested and first in changes
    assert job_process(queue, first).terminate_count == 1
    queue.reschedule()
    assert second.status == JobStatus.QUEUED
    queue.cancel(first)
    assert job_process(queue, first).terminate_count == 1
    end_job(queue, first, 15)
    assert first.status == JobStatus.CANCELLED and second.status == JobStatus.RUNNING


def test_a_step_that_ignores_sigterm_is_killed_after_the_grace_period(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs_module, "CANCEL_KILL_MILLISECONDS", 50)
    queue = idle_queue(create_process=StubbornProcess)
    job = enqueue_stage(queue, tmp_path, "analyze")
    queue.cancel(job)
    assert job.status == JobStatus.RUNNING
    qtbot.waitUntil(lambda: job.status == JobStatus.CANCELLED, timeout=5000)


def test_cancelling_a_step_of_a_group_does_not_run_what_needed_it(queue_without_processes, tmp_path):
    queue = queue_without_processes
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage)
                for stage in ("separate-stems", "separate-vocals", "separate-drums", "analyze")]
    stems, vocals, drums, analysis = queue.enqueue_group("What is missing", tmp_path, requests).jobs
    assert statuses(stems, vocals, drums, analysis) == [
        JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED, JobStatus.RUNNING]
    queue.cancel(stems)
    assert statuses(stems, vocals, drums, analysis) == [
        JobStatus.CANCELLED, JobStatus.CANCELLED, JobStatus.CANCELLED, JobStatus.RUNNING]
    assert vocals.error == drums.error == ErrorInfo("step-not-run")
    assert stems.error == NO_ERROR


def test_the_chords_wait_for_the_notes_of_the_parts_and_run_from_the_audio_if_they_fail(queue_without_processes,
                                                                                        tmp_path):
    queue = queue_without_processes
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage)
                for stage in ("transcribe-tracks", "chords", "structure")]
    transcription, chords, structure = queue.enqueue_group("Import", tmp_path, requests).jobs
    assert statuses(transcription, chords, structure) == [JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED]
    end_job(queue, transcription, 1)
    assert statuses(transcription, chords, structure) == [JobStatus.FAILED, JobStatus.RUNNING, JobStatus.QUEUED]
    assert chords.error == NO_ERROR


def test_cancelling_the_notes_of_the_parts_leaves_the_chords_queued(queue_that_starts_nothing, tmp_path):
    queue = queue_that_starts_nothing
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage)
                for stage in ("transcribe-tracks", "chords", "structure")]
    transcription, chords, structure = queue.enqueue_group("Import", tmp_path, requests).jobs
    queue.cancel(transcription)
    assert statuses(transcription, chords, structure) == [JobStatus.CANCELLED, JobStatus.QUEUED, JobStatus.QUEUED]


def test_cancelling_a_queued_step_of_a_group_does_not_run_what_needed_it(queue_that_starts_nothing, tmp_path):
    queue = queue_that_starts_nothing
    requests = [JobRequest(stage, [stage, str(tmp_path)], stage) for stage in
                ("transcribe-tracks", "analyze", "score")]
    transcription, analysis, score = queue.enqueue_group("Import", tmp_path, requests).jobs
    queue.cancel(transcription)
    assert statuses(transcription, analysis, score) == [JobStatus.CANCELLED, JobStatus.QUEUED, JobStatus.CANCELLED]
    assert score.error == ErrorInfo("step-not-run")


# --- Transcription on the CPU
# ------------------------------------------------------------------------------------------

def test_two_transcriptions_on_the_cpu_never_run_together(qapp, tmp_path):
    queue = idle_queue(has_gpu=lambda: False)
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "transcribe-piano-stem")
    assert first.is_cpu_transcription
    assert statuses(first, second) == [JobStatus.RUNNING, JobStatus.QUEUED]
    end_job(queue, first)
    assert second.status == JobStatus.RUNNING


def test_with_a_transcription_on_the_cpu_the_rest_of_the_cpu_drops_to_one_step(qapp, tmp_path):
    queue = idle_queue(has_gpu=lambda: False)
    transcription = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    steps = [enqueue_stage(queue, tmp_path / str(number), "analyze") for number in range(3)]
    assert statuses(transcription, *steps) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED]
    end_job(queue, transcription)
    assert [job.status for job in steps].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_on_the_gpu_the_transcription_does_not_limit_the_cpu(qapp, tmp_path):
    queue = idle_queue(has_gpu=lambda: True)
    transcription = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    steps = [enqueue_stage(queue, tmp_path / str(number), "analyze") for number in range(DEFAULT_MANUAL_CPU_JOBS)]
    assert not transcription.is_cpu_transcription
    assert [job.status for job in steps].count(JobStatus.RUNNING) == DEFAULT_MANUAL_CPU_JOBS


def test_cpu_only_holds_even_with_a_gpu(qapp):
    queue = JobQueue(has_gpu=lambda: True)
    transcription = Job(1, "Transcribe", ["transcribe-piano-stem"], stage="transcribe-piano-stem")
    assert queue._is_cpu_transcription(transcription, "cpu")
    assert not queue._is_cpu_transcription(transcription, "auto")
    assert not queue._is_cpu_transcription(Job(2, "Analyze", ["analyze"], stage="analyze"), "cpu")


def test_the_gpu_probe_runs_once(qapp, tmp_path):
    probes = []
    queue = idle_queue(has_gpu=lambda: probes.append(1) or True)
    for number in range(3):
        enqueue_stage(queue, tmp_path / str(number), "transcribe-piano-stem")
    assert probes == [1]


def test_the_device_event_stays_in_the_step_and_is_shown(qapp):
    from zapada.app.tasks.job_widgets import group_detail, step_detail
    from zapada.app.tasks.step_groups import job_groups

    job = Job(1, "Transcribe", ["transcribe-piano-stem"], status=JobStatus.RUNNING)
    apply_event(job, event(event="plan", steps=[{"id": "load-model", "group": "transcribe-piano-stem"},
                                                 {"id": "transcribe", "group": "transcribe-piano-stem"}]), 0.0)
    apply_event(job, event(event="device", step="transcribe", device="cpu", fallback=True), 1.0)
    apply_event(job, event(event="start", step="transcribe"), 2.0)
    apply_event(job, event(event="progress", step="transcribe", done=3, total=10, unit="segments", rate=None,
                           remaining=None), 3.0)
    assert job.step("transcribe").device == "cpu"
    assert job.step("transcribe").status == StepStatus.RUNNING
    assert "on CPU (slower)" in step_detail(job.step("transcribe"), 3.0)
    assert "on CPU (slower)" in group_detail(job_groups(job)[0], 3.0)


# --- Transcription of one track on demand
# ---------------------------------------------------------------------

def test_transcribing_a_track_is_queued_with_its_arguments_and_found_by_track(queue_without_processes, tmp_path):
    queue = queue_without_processes
    bass = queue.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    assert bass.arguments == ["transcribe-track", str(tmp_path), "--track", "bass", "--instrument", "bass-4-string",
                              "--instrument-choice", "user"]
    assert bass.stage == "transcribe-track" and bass.label == "Transcribe the part: Bass"
    assert bass.before_start is not None
    assert queue.active_track_job(tmp_path, "bass") is bass
    assert queue.active_track_job(tmp_path, "guitar") is None
    end_job(queue, bass)
    assert queue.active_track_job(tmp_path, "bass") is None


def test_the_tracks_of_a_work_are_transcribed_one_at_a_time_and_on_the_cpu(queue_without_processes, tmp_path):
    queue = queue_without_processes
    separation = enqueue_stage(queue, tmp_path / "other", "separate-stems")
    bass = queue.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    vocals = queue.enqueue_track_transcription(tmp_path, "lead_vocals", "tenor", "Vocals")
    assert statuses(separation, bass, vocals) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.QUEUED]
    end_job(queue, bass)
    assert vocals.status == JobStatus.RUNNING


def test_transcribing_a_track_waits_for_the_separation_of_its_work(queue_without_processes, tmp_path):
    queue = queue_without_processes
    # No note reading starts until the whole separation ends, the curation of Others included.
    drums_separation = enqueue_stage(queue, tmp_path, "separate-drums")
    others = enqueue_stage(queue, tmp_path, "separate-others")
    drums = queue.enqueue_track_transcription(tmp_path, "drums", "drum-kit", "Drums")
    assert drums.status == JobStatus.QUEUED
    end_job(queue, drums_separation)
    assert drums.status == JobStatus.QUEUED
    end_job(queue, others)
    assert drums.status == JobStatus.RUNNING


def test_before_transcribing_again_the_notes_of_the_track_are_backed_up(queue_that_starts_nothing, tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("track-bass").write_text("{}", encoding="utf-8")
    job = queue_that_starts_nothing.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass")
    job.before_start(job)
    copies = list((paths.transcription_dir / "backups").glob("*-transcribe-track-bass/Transcription/midi/*"))
    assert [copy.name for copy in copies] == ["track-bass.notes.json"]


def test_another_engine_is_queued_with_its_argument_and_backs_up_its_candidates(queue_that_starts_nothing, tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    for name in ("track-bass.notes.json", "track-bass.basic-pitch.candidates.json",
                 "track-bass.swift-f0.candidates.json"):
        (paths.midi_dir / name).write_text("{}", encoding="utf-8")
    job = queue_that_starts_nothing.enqueue_track_transcription(tmp_path, "bass", "bass-4-string", "Bass",
                                                                engine="basic-pitch")
    assert job.arguments == ["transcribe-track", str(tmp_path), "--track", "bass", "--instrument", "bass-4-string",
                             "--instrument-choice", "user", "--engine", "basic-pitch"]
    job.before_start(job)
    copies = list((paths.transcription_dir / "backups").glob("*-transcribe-track-bass/Transcription/midi/*"))
    # Only the candidates of the engine that is redone: the other engine's do not change.
    assert sorted(copy.name for copy in copies) == ["track-bass.basic-pitch.candidates.json", "track-bass.notes.json"]


def test_transkun_requested_for_a_track_waits_for_the_gpu(queue_without_processes, tmp_path):
    queue = queue_without_processes
    piano = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    bass = queue.enqueue_track_transcription(tmp_path / "b", "bass", "bass-4-string", "Bass", engine="transkun")
    assert statuses(piano, bass) == [JobStatus.RUNNING, JobStatus.QUEUED]


def test_progress_by_tracks_reads_as_track_of_total(qapp):
    from zapada.app.tasks.step_labels import format_progress_detail, step_label

    assert format_progress_detail(2, 6, "tracks", None, True) == "Track 2 of 6"
    assert step_label("detect-hits") == "Detect the drum hits"


def test_guitar_and_bass_go_on_the_cpu_without_waiting_for_the_gpu(queue_without_processes, tmp_path):
    queue = queue_without_processes
    piano = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    guitar = queue.enqueue_track_transcription(tmp_path / "b", "guitar", "guitar", "Guitar")
    bass = queue.enqueue_track_transcription(tmp_path / "c", "bass", "bass-4-string", "Bass")
    assert statuses(piano, guitar, bass) == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.RUNNING]


def test_the_subject_of_a_step_stays_in_the_model_without_changing_its_status():
    job = Job(1, "Separate", ["separate-others"], status=JobStatus.RUNNING)
    plan(job, ("separate-others", 1))
    apply_event(job, event(event="subject", step="separate-others", kind="heads", items=["organ"],
                           **{"pass": 1, "passes": 7}), 1.0)
    step = job.step("separate-others")
    assert step.subject == {"kind": "heads", "items": ["organ"], "pass": 1, "passes": 7}
    assert step.status == StepStatus.PENDING


def test_a_new_subject_keeps_the_ones_the_step_finished_in_order():
    job = Job(1, "Separate", ["separate-others"], status=JobStatus.RUNNING)
    plan(job, ("separate-others", 1))
    for number, head in enumerate(("organ", "violin", "violin", "saxophone"), start=1):
        apply_event(job, event(event="subject", step="separate-others", kind="heads", items=[head]), float(number))
    step = job.step("separate-others")
    assert [subject["items"] for subject in step.finished_subjects] == [["organ"], ["violin"]]
    assert step.subject["items"] == ["saxophone"]


YAML_TRACEBACK = """Traceback (most recent call last):
  File "separate.py", line 553, in run_others
    head_names = read_head_names(config_path)
                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
yaml.constructor.ConstructorError: could not determine a constructor for the tag 'tag:yaml.org,2002:python/tuple'
  in "<unicode string>", line 19, column 20:
      freqs_per_bands: !!python/tuple
                       ^
"""


def test_a_coded_error_reported_outside_any_step_is_the_job_error(queue_without_processes, tmp_path):
    job = enqueue_stage(queue_without_processes, tmp_path, "lyrics")
    error = ErrorInfo("lyrics-lead-vocals-silent", {"path": "lead_vocals.flac"})
    process = job_process(queue_without_processes, job)
    process.print_text(f"Error: {error}\n" + PREFIX + json.dumps({"event": "error", "error": error.to_payload()})
                       + "\n")
    end_job(queue_without_processes, job, 1)
    assert job.status == JobStatus.FAILED
    assert job.error == error


def test_a_process_that_dies_with_a_traceback_fails_with_an_unexpected_error_and_its_exception_line(
        queue_without_processes, tmp_path, caplog):
    job = enqueue_stage(queue_without_processes, tmp_path, "separate-others")
    job_process(queue_without_processes, job).print_text("Loading the model\n" + YAML_TRACEBACK)
    end_job(queue_without_processes, job, 1)
    assert job.error == ErrorInfo(UNEXPECTED_ERROR, detail="yaml.constructor.ConstructorError: could not determine a "
                                                           "constructor for the tag 'tag:yaml.org,2002:python/tuple'")
    assert "freqs_per_bands: !!python/tuple" in caplog.text


def test_the_useful_line_of_a_log_without_a_traceback_skips_caret_lines():
    assert last_log_line("Reading the file\nffmpeg: Invalid data found\n   ^\n") == "ffmpeg: Invalid data found"
    assert last_traceback("no traceback here") == ""


def test_a_work_reached_through_a_link_sees_the_jobs_of_its_real_folder(queue_that_starts_nothing, tmp_path):
    queue = queue_that_starts_nothing
    real = tmp_path / "music" / "Work"
    real.mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "music")
    linked = tmp_path / "link" / "Work"
    job = enqueue_stage(queue, real, "export-work")

    assert queue.has_active_jobs(linked)
    assert queue.active_job(linked, "export-work") is job
    assert queue.last_job(linked, "export-work") is job
    assert queue.active_stages(linked) == {"export-work"}
    later = enqueue_stage(queue, linked, "export-work")
    assert later.work_root == job.work_root == real
