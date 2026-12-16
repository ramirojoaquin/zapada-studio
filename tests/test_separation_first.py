"""Separation first: on the AI resource, the lyrics and the notes of a work wait for every separation step of that
work; CPU steps and other works are not held. And the steps that read a later piece of their input (`runs_after`)
wait for it in the queue."""
from job_queue_double import end_job, enqueue_stage, idle_queue

from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.runtime import resource_budget as budget
from zapada.works.stages import Resource

AUTOMATIC = budget.ParallelSetting(budget.AUTOMATIC)
ROOMY_MACHINE = budget.Machine(free_vram_mb=24000, free_ram_mb=64000, physical_cores=32)


def one_gpu_slot_queue(**options) -> JobQueue:
    """The default manual rule: 1 AI step and 3 CPU steps at once, no machine reading."""
    return idle_queue(parallel_setting=lambda: budget.ParallelSetting(budget.MANUAL, 1, 3), **options)


def roomy_queue(**options) -> JobQueue:
    """Automatic mode on a machine with room for every step at once: only the rules hold a step back."""
    return idle_queue(parallel_setting=lambda: AUTOMATIC, read_machine=lambda: ROOMY_MACHINE, **options)


def wait_for_the_reading(qtbot, queue: JobQueue) -> None:
    qtbot.waitUntil(lambda: not queue.is_reading_machine, timeout=5000)


def test_the_lyrics_wait_for_the_mega_even_when_they_are_ahead_of_it(qtbot, tmp_path):
    """The import queues the lyrics right after the vocals and before "other": when the vocals end, "other" takes
    the GPU, not the lyrics."""
    queue = one_gpu_slot_queue()
    vocals = enqueue_stage(queue, tmp_path, "separate-vocals")
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    others = enqueue_stage(queue, tmp_path, "separate-others")
    assert [vocals.status, lyrics.status, others.status] == [JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED]
    end_job(queue, vocals)
    assert [lyrics.status, others.status] == [JobStatus.QUEUED, JobStatus.RUNNING]
    end_job(queue, others)
    assert lyrics.status == JobStatus.RUNNING


def test_a_transcription_does_not_share_the_gpu_with_a_running_separation_of_its_work(qtbot, tmp_path):
    queue = roomy_queue()
    others = enqueue_stage(queue, tmp_path, "separate-others")
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    piano = enqueue_stage(queue, tmp_path, "transcribe-piano-stem")
    wait_for_the_reading(qtbot, queue)
    assert others.status == JobStatus.RUNNING
    assert [lyrics.status, piano.status] == [JobStatus.QUEUED, JobStatus.QUEUED]
    end_job(queue, others)
    qtbot.waitUntil(lambda: lyrics.status == piano.status == JobStatus.RUNNING, timeout=5000)


def test_the_notes_with_a_gpu_part_wait_and_those_only_on_the_cpu_start(qtbot, tmp_path):
    resources = {tmp_path / "gpu": Resource.GPU, tmp_path / "cpu": Resource.CPU}
    queue = roomy_queue(read_parts_resource=lambda root, _is_redo: resources[root])
    gpu_separation = enqueue_stage(queue, tmp_path / "gpu", "separate-drums")
    gpu_notes = enqueue_stage(queue, tmp_path / "gpu", "transcribe-tracks")
    cpu_separation = enqueue_stage(queue, tmp_path / "cpu", "separate-drums")
    cpu_notes = enqueue_stage(queue, tmp_path / "cpu", "transcribe-tracks")
    wait_for_the_reading(qtbot, queue)
    qtbot.waitUntil(lambda: cpu_notes.status == JobStatus.RUNNING, timeout=5000)
    assert gpu_separation.status == cpu_separation.status == JobStatus.RUNNING
    assert gpu_notes.status == JobStatus.QUEUED


def test_cpu_steps_of_the_work_keep_running_beside_the_separation(qtbot, tmp_path):
    queue = one_gpu_slot_queue()
    others = enqueue_stage(queue, tmp_path, "separate-others")
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    spectrograms = enqueue_stage(queue, tmp_path, "analyze-tracks")
    assert others.status == JobStatus.RUNNING
    assert lyrics.status == JobStatus.QUEUED
    assert spectrograms.status == JobStatus.RUNNING


def test_another_work_is_not_held_and_the_open_work_still_goes_first(qtbot, tmp_path):
    queue = one_gpu_slot_queue()
    running = enqueue_stage(queue, tmp_path / "a", "separate-stems")
    waiting_separation = enqueue_stage(queue, tmp_path / "a", "separate-drums")
    open_lyrics = enqueue_stage(queue, tmp_path / "b", "lyrics")
    queue.set_priority_root(tmp_path / "b")
    end_job(queue, running)
    assert open_lyrics.status == JobStatus.RUNNING
    assert waiting_separation.status == JobStatus.QUEUED


def test_a_redo_of_the_input_queued_after_the_transcription_does_not_lock_the_queue(qtbot, tmp_path):
    """The redo of the vocals waits for the lyrics that read them (jobs_conflict): the lyrics must not wait for it."""
    queue = one_gpu_slot_queue()
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    vocals = enqueue_stage(queue, tmp_path, "separate-vocals")
    assert [lyrics.status, vocals.status] == [JobStatus.RUNNING, JobStatus.QUEUED]
    end_job(queue, lyrics)
    assert vocals.status == JobStatus.RUNNING


def test_a_separation_blocked_by_a_redo_behind_the_transcription_does_not_lock_the_queue(qtbot, tmp_path):
    """lyrics, then a redo of the curation (it waits for the lyrics, which read what it rewrites) and "other" (it waits
    for the curation): nothing would ever start if "other" held the lyrics."""
    queue = one_gpu_slot_queue()
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    curation = enqueue_stage(queue, tmp_path, "curate-stems")
    others = enqueue_stage(queue, tmp_path, "separate-others")
    assert [lyrics.status, curation.status, others.status] == [JobStatus.RUNNING, JobStatus.QUEUED,
                                                                JobStatus.QUEUED]
    end_job(queue, lyrics)
    assert curation.status == JobStatus.RUNNING
    end_job(queue, curation)
    assert others.status == JobStatus.RUNNING


def test_the_chords_wait_for_other_and_the_sections_for_the_lyrics(qtbot, tmp_path):
    queue = one_gpu_slot_queue()
    others = enqueue_stage(queue, tmp_path, "separate-others")
    lyrics = enqueue_stage(queue, tmp_path, "lyrics")
    chords = enqueue_stage(queue, tmp_path, "chords")
    sections = enqueue_stage(queue, tmp_path, "structure")
    assert others.status == JobStatus.RUNNING
    assert [lyrics.status, chords.status, sections.status] == [JobStatus.QUEUED] * 3
    end_job(queue, others)
    assert [lyrics.status, chords.status, sections.status] == [JobStatus.RUNNING, JobStatus.RUNNING,
                                                               JobStatus.QUEUED]
    end_job(queue, chords)
    assert sections.status == JobStatus.QUEUED
    end_job(queue, lyrics)
    assert sections.status == JobStatus.RUNNING


def test_without_other_or_lyrics_in_the_queue_the_chords_and_sections_do_not_wait(qtbot, tmp_path):
    queue = one_gpu_slot_queue()
    chords = enqueue_stage(queue, tmp_path, "chords")
    sections = enqueue_stage(queue, tmp_path, "structure")
    assert chords.status == JobStatus.RUNNING
    end_job(queue, chords)
    assert sections.status == JobStatus.RUNNING


def test_jobs_without_a_work_are_not_held(qtbot):
    queue = one_gpu_slot_queue()
    job = queue.enqueue("lyrics", ["lyrics"], None, "lyrics")
    assert job.status == JobStatus.RUNNING
