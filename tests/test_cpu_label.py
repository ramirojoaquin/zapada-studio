"""When a step says "on CPU (slower)": only a step that would use the graphics card and runs on the processor instead
(no usable GPU, "CPU only" chosen, the retry after running out of GPU memory). A step that works on the processor by
design says "on CPU"."""
import io

import pytest
from fake_torch import FakeTorch

from zapada.app.tasks.jobs import Job, JobStatus, StepProgress, apply_event
from zapada.app.tasks.step_labels import format_device, format_first_device
from zapada.progress import CPU_DEVICE, GPU_DEVICE, ProgressReporter, ProtocolError, parse_line
from zapada.runtime import device

pytestmark = pytest.mark.usefixtures("english")


def reported(step_action) -> dict:
    stream = io.StringIO()
    step_action(ProgressReporter(stream))
    return parse_line(stream.getvalue().splitlines()[0])


def engine_event(monkeypatch, backend: str, preference: str | None) -> dict:
    """The device event of a step that can use the card, run by an engine on a machine with `backend` and the
    preference the app passed (None: nothing set)."""
    if preference is None:
        monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    else:
        monkeypatch.setenv(device.DEVICE_ENV, preference)
    torch_device = device.select_device(FakeTorch(backend))
    return reported(lambda reporter: device.report_device(reporter, "transcribe", torch_device))


def test_a_step_on_the_graphics_card_says_on_gpu(monkeypatch):
    event = engine_event(monkeypatch, "cuda", None)
    assert event["device"] == GPU_DEVICE and "fallback" not in event
    assert format_device(event["device"], event.get("fallback", False)) == "on GPU"


def test_a_step_that_could_use_the_card_says_slower_without_a_usable_gpu(monkeypatch):
    event = engine_event(monkeypatch, "cpu", None)
    assert (event["device"], event["fallback"]) == (CPU_DEVICE, True)
    assert format_device(event["device"], event["fallback"]) == "on CPU (slower)"


def test_a_step_forced_to_the_processor_on_a_machine_with_a_gpu_says_slower(monkeypatch):
    event = engine_event(monkeypatch, "cuda", device.CPU)
    assert (event["device"], event["fallback"]) == (CPU_DEVICE, True)
    assert format_device(event["device"], event["fallback"]) == "on CPU (slower)"


def test_the_retry_after_running_out_of_gpu_memory_runs_with_the_processor_preference_and_says_slower(monkeypatch):
    # The queue retries it with ZAPADA_DEVICE=cpu (JobQueue._start_process, Job.is_forced_cpu): same engine path.
    event = engine_event(monkeypatch, "rocm", device.CPU)
    assert event["fallback"] is True


def test_a_step_that_works_on_the_processor_by_design_never_says_slower_even_with_a_gpu():
    event = reported(lambda reporter: reporter.device("transcribe", CPU_DEVICE))
    assert "fallback" not in event
    assert format_device(event["device"], event.get("fallback", False)) == "on CPU"


def test_whisper_on_an_amd_or_intel_card_is_the_processor_by_design_and_only_without_a_gpu_a_fallback(monkeypatch):
    from test_engine_devices import load_engine_module

    lyrics = load_engine_module(monkeypatch, "lyrics/transcribe_lyrics.py", "lyrics_label_under_test")
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    labels = {}
    for backend in ("rocm", "cpu"):
        align_device, transcribe_device, _compute = lyrics.plan_devices(FakeTorch(backend))
        event = reported(lambda reporter: device.report_device(
            reporter, "load-models", transcribe_device, is_fallback=align_device == device.CPU))
        labels[backend] = format_device(event["device"], event.get("fallback", False))
    assert labels == {"rocm": "on CPU", "cpu": "on CPU (slower)"}


def test_only_a_step_on_the_processor_can_be_a_fallback():
    with pytest.raises(ProtocolError):
        ProgressReporter(io.StringIO()).device("transcribe", GPU_DEVICE, is_fallback=True)
    with pytest.raises(ProtocolError):
        parse_line('@@zapada-progress {"event": "device", "step": "transcribe", "device": "cpu", "fallback": "yes"}')


def test_the_job_keeps_the_fallback_of_each_step_and_the_row_reads_the_first_step_that_reported():
    job = Job(1, "Import", ["fetch"], status=JobStatus.RUNNING)
    apply_event(job, {"event": "device", "step": "a", "device": "cpu", "fallback": True}, 1.0)
    apply_event(job, {"event": "device", "step": "b", "device": "cpu"}, 2.0)
    assert [step.is_fallback for step in job.steps] == [True, False]
    assert format_first_device(job.steps) == "on CPU (slower)"
    assert format_first_device(job.steps[1:]) == "on CPU"
    assert format_first_device([StepProgress("silent")]) == ""
