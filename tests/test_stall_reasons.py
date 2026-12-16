"""The reason a quiet step gives: the phase it announced, or what the step is. Without a screen."""
from pathlib import Path

import pytest

from zapada.app.tasks.jobs import Job, JobStatus, StepProgress, apply_event
from zapada.app.tasks.pipeline_view import describe_stall
from zapada.app.tasks.stall_reasons import bare_step_id, describe_phase, describe_reason

START, QUIET = 100.0, 100.0 + 200


def job_with(stage: str, *steps: StepProgress, is_forced_cpu: bool = False) -> Job:
    job = Job(1, stage, [stage, "/work"], Path("/work"), stage, status=JobStatus.RUNNING)
    job.started_at = job.last_news_at = START
    job.steps = list(steps)
    job.is_forced_cpu = is_forced_cpu
    for step in steps:
        apply_event(job, {"event": "start", "step": step.id}, START)
    return job


def test_a_phase_event_is_kept_until_the_step_reports_anything_else():
    job = job_with("separate-stems", StepProgress("separate-mix"))
    apply_event(job, {"event": "phase", "step": "separate-mix", "phase": "loading-model",
                      "detail": {"model": "model:bs-roformer-sw", "size_mb": 680, "device": "gpu"}}, START)
    assert job.step("separate-mix").phase == {"phase": "loading-model", "detail": {
        "model": "model:bs-roformer-sw", "size_mb": 680, "device": "gpu"}}
    assert job.step("separate-mix").status.value == "running"
    apply_event(job, {"event": "progress", "step": "separate-mix", "done": 1, "total": 9, "unit": "blocks"}, START)
    assert job.step("separate-mix").phase == {}


def test_loading_a_model_names_it_with_its_size_and_where_it_goes():
    gpu = describe_phase({"phase": "loading-model", "detail": {"model": "model:bs-roformer-sw", "size_mb": 2100,
                                                              "device": "gpu"}})
    assert gpu.startswith("Loading BS-Roformer-SW (2.1 GB) into the graphics card.")
    cpu = describe_phase({"phase": "loading-model", "detail": {"model": "whisper:large-v3", "device": "cpu"}})
    assert cpu.startswith("Loading Whisper large-v3 into memory.")
    engine = describe_phase({"phase": "loading-model", "detail": {"model": "engine:transkun", "device": "gpu"}})
    assert "the Transkun model into the graphics card" in engine


def test_waiting_for_memory_says_how_much_is_needed_and_how_much_is_free():
    text = describe_phase({"phase": "waiting-for-memory", "detail": {"needed_mb": 3000, "free_mb": 1200}})
    assert text.startswith("Waiting for 3.0 GB of free graphics memory (1.2 GB free now); another app is using it")


def test_starting_a_download_names_the_model_and_its_size():
    text = describe_phase({"phase": "downloading-model", "detail": {"model": "model:bs-roformer-sw", "size_mb": 680}})
    assert text.startswith("Starting the download of ") and "(680.0 MB)" in text


def test_an_unknown_phase_gives_no_reason():
    assert describe_phase({"phase": "from-the-future"}) == ""
    assert describe_phase({}) == ""


@pytest.mark.parametrize(("stage", "step_id", "device", "expected"), [
    ("separate-stems", "separate-mix", "cpu", "Separating on the processor is slow"),
    ("separate-stems", "separate-mix", "gpu", "Separating on the graphics card"),
    ("fetch", "download-video", "", "Downloading: the server or the connection stopped answering"),
    ("fetch", "metadata", "", "Waiting for the website or the file to answer"),
    ("fetch", "merge", "", "Encoding the audio and video"),
    ("analyze", "cqt", "cpu", "Drawing the spectrogram on the processor"),
    ("chords", "chroma", "cpu", "Analyzing the whole song on the processor"),
    ("beats", "track-beats", "gpu", "Analyzing the whole song on the processor"),
    ("lyrics", "align-words", "gpu", "Working on the whole song for the lyrics"),
    ("import-score", "audiveris", "", "Reading the score pages"),
    ("score", "quantize", "", "Building the score from the notes"),
    ("separate-stems", "write-stems", "", "Saving the files to the disk"),
    ("separate-stems", "check-memory", "", "Checking the free graphics memory"),
    ("curate-stems", "measure-stems", "cpu", "Listening to the tracks on the processor"),
    ("transcribe-piano-stem", "load-model", "gpu", "Loading the model into memory"),
    ("install-engines", "install-engine", "", "Installing the AI engine"),
])
def test_a_step_without_a_phase_says_what_it_is_doing(stage, step_id, device, expected):
    job = job_with(stage, StepProgress(step_id, device=device))
    assert expected in describe_stall(job, QUIET)


def test_a_part_names_its_instrument_and_where_it_runs():
    first = StepProgress("bass:check-track", group="track:bass", subject={"kind": "instrument",
                                                                         "items": ["bass-4-string"],
                                                                         "engine": "swift-f0"})
    cpu = job_with("transcribe-tracks", first, StepProgress("bass:transcribe", group="track:bass", device="cpu"))
    apply_event(cpu, {"event": "done", "step": "bass:check-track"}, START)
    assert "Transcribing the 4-string bass on the processor." in describe_reason(cpu)
    gpu = job_with("transcribe-tracks", first, StepProgress("bass:transcribe", group="track:bass", device="gpu"))
    apply_event(gpu, {"event": "done", "step": "bass:check-track"}, START)
    assert "Transcribing the 4-string bass on the graphics card." in describe_reason(gpu)
    assert bare_step_id("bass:transcribe") == "transcribe"
    assert bare_step_id("other/saxophone:transcribe") == "transcribe"


def test_the_phase_wins_over_what_the_step_is():
    job = job_with("separate-stems", StepProgress("separate-mix", device="gpu"))
    apply_event(job, {"event": "phase", "step": "separate-mix", "phase": "loading-model",
                      "detail": {"model": "model:bs-roformer-sw", "size_mb": 2100, "device": "gpu"}}, START)
    assert describe_stall(job, QUIET) == (
        "Still working, no news for 3:20. Loading BS-Roformer-SW (2.1 GB) into the graphics card. "
        "This can take a minute the first time.")


def test_an_unknown_step_keeps_the_generic_advice():
    job = job_with("fetch", StepProgress("something-new"))
    assert describe_stall(job, QUIET).endswith("Some steps go quiet for minutes, wait or report it")


@pytest.mark.parametrize(("engine", "name"), [("basic-pitch", "Basic Pitch"), ("swift-f0", "SwiftF0"),
                                              ("audiveris", "Audiveris"), ("yourmt3", "YourMT3")])
def test_every_engine_that_loads_on_the_processor_is_named_in_its_reason(engine, name):
    text = describe_phase({"phase": "loading-model", "detail": {"model": f"engine:{engine}", "device": "cpu"}})
    assert text == f"Loading the {name} model into memory. This can take a minute the first time."


def test_the_engine_update_phases_say_what_the_update_is_doing():
    removing = describe_phase({"phase": "removing-packages", "detail": {"count": 2, "names": "ncls, sox"}})
    assert removing == "Removing the packages the new version replaces, such as ncls, sox."
    assert "every later start is quick" in describe_phase({"phase": "compiling-packages"})
    assert "new engine in place" in describe_phase({"phase": "swapping-engine"})
    assert "PyTorch" in describe_phase({"phase": "loading-torch"})
    assert "graphics card" in describe_phase({"phase": "testing-device", "detail": {"device": "gpu"}})
    assert "processor" in describe_phase({"phase": "testing-device", "detail": {"device": "cpu"}})
