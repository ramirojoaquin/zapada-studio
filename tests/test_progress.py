"""Progress protocol: emitter, parser and bash CLI."""
import io
import itertools
import json
import signal
import threading

import pytest

from zapada import progress
from zapada.errors import UNEXPECTED_ERROR, CodedError, ErrorInfo
from zapada.progress import PREFIX, PlannedStep, ProgressReporter, ProtocolError, parse_line


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def read_events(stream: io.StringIO) -> list[dict]:
    return [parse_line(line) for line in stream.getvalue().splitlines()]


def test_reporter_emits_plan_and_step_lifecycle():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.plan([PlannedStep("download", 3), PlannedStep("write")])
    with reporter.step("download"):
        pass
    reporter.skip("write")
    events = read_events(stream)
    assert events[0] == {"event": "plan", "steps": [{"id": "download", "weight": 3}, {"id": "write", "weight": 1.0}]}
    assert [(event["event"], event["step"]) for event in events[1:]] == [
        ("start", "download"), ("done", "download"), ("skip", "write")]
    assert all(line.startswith(PREFIX) for line in stream.getvalue().splitlines())


def test_up_to_date_is_a_skip_marked_with_the_seconds_of_the_earlier_run():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.up_to_date("bass:transcribe", 12.34)
    reporter.up_to_date("bass:write")
    reporter.skip("lyrics")
    assert read_events(stream) == [
        {"event": "skip", "step": "bass:transcribe", "up_to_date": True, "seconds": 12.3},
        {"event": "skip", "step": "bass:write", "up_to_date": True},
        {"event": "skip", "step": "lyrics"}]


def test_step_context_emits_fail_and_reraises():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    with pytest.raises(RuntimeError), reporter.step("proxy"):
        raise RuntimeError("ffmpeg died")
    assert read_events(stream)[-1] == {"event": "fail", "step": "proxy", "error": {
        "code": UNEXPECTED_ERROR, "params": {}, "detail": "RuntimeError: ffmpeg died"}}


def test_a_step_failing_with_a_coded_error_keeps_its_code():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    with pytest.raises(CodedError), reporter.step("lyrics"):
        raise CodedError("lyrics-lead-vocals-silent", path="lead_vocals.flac")
    assert read_events(stream)[-1]["error"] == {"code": "lyrics-lead-vocals-silent",
                                                "params": {"path": "lead_vocals.flac"}, "detail": ""}


def test_the_error_event_carries_an_error_outside_any_step():
    stream = io.StringIO()
    ProgressReporter(stream).error(ErrorInfo("separation-failed", detail="raw"))
    line = stream.getvalue().strip()
    assert parse_line(line) == {"event": "error",
                                "error": {"code": "separation-failed", "params": {}, "detail": "raw"}}
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + '{"event": "error"}')


def test_update_throttles_and_measures_rate_from_the_first_point():
    stream = io.StringIO()
    clock = FakeClock()
    reporter = ProgressReporter(stream, clock=clock)
    reporter.start("download")
    reporter.update("download", 0, 1000, "bytes")
    clock.now += 5.0
    reporter.update("download", 100, 1000, "bytes")
    clock.now += 0.05
    reporter.update("download", 110, 1000, "bytes")
    clock.now += 0.95
    reporter.update("download", 200, 1000, "bytes")
    clock.now += 1.0
    reporter.update("download", 200, 1000, "bytes")
    clock.now += 1.0
    reporter.update("download", 300, 1000, "bytes")
    updates = [event for event in read_events(stream) if event["event"] == "progress"]
    assert [event["done"] for event in updates] == [0, 100, 200, 300]
    assert all(event["rate"] is None and event["remaining"] is None for event in updates[:2])
    assert updates[2]["rate"] == 100 and updates[2]["remaining"] == 8.0
    assert updates[3]["rate"] == 85 and updates[3]["remaining"] == pytest.approx(8.2, abs=0.05)


def test_first_and_final_updates_are_never_throttled_and_unknown_total_has_no_remaining():
    stream = io.StringIO()
    clock = FakeClock()
    reporter = ProgressReporter(stream, clock=clock)
    reporter.start("scan")
    reporter.update("scan", 5, None, "frames")
    reporter.start("merge")
    reporter.update("merge", 10, 10, "seconds")
    reporter.update("merge", 10, 10, "seconds")
    updates = [event for event in read_events(stream) if event["event"] == "progress"]
    assert [event["step"] for event in updates] == ["scan", "merge"]
    clock.now += 0.5
    reporter.update("scan", 9, None, "frames")
    clock.now += 0.5
    reporter.update("scan", 14, None, "frames")
    last = read_events(stream)[-1]
    assert last["total"] is None and last["remaining"] is None and last["rate"] == pytest.approx(8.6)


def test_update_rejects_unknown_unit_and_unstarted_step():
    reporter = ProgressReporter(io.StringIO())
    with pytest.raises(ProtocolError):
        reporter.update("x", 1, 2, "parsecs")
    with pytest.raises(ProtocolError):
        reporter.update("x", 1, 2, "bytes")


def test_parse_line_ignores_plain_output_and_rejects_malformed_events():
    assert parse_line("Done: /tmp/work") is None
    for payload in ("{not json", json.dumps({"event": "nope"}), json.dumps({"event": "start"}),
                    json.dumps({"event": "plan", "steps": [{"weight": 1}]}),
                    json.dumps({"event": "progress", "step": "a", "done": 1, "unit": "litros"})):
        with pytest.raises(ProtocolError):
            parse_line(PREFIX + payload)


def test_terminal_gets_readable_lines():
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    stream = Terminal()
    clock = FakeClock()
    reporter = ProgressReporter(stream, clock=clock)
    reporter.start("proxy")
    clock.now += 1
    reporter.update("proxy", 10, 120, "seconds")
    clock.now += 1
    reporter.update("proxy", 40, 120, "seconds")
    assert stream.getvalue().splitlines() == [
        "[proxy] start", "[proxy] 8% 10/120 seconds", "[proxy] 33% 40/120 seconds (3 s)"]


def test_bash_emitter_cli(capsys):
    assert progress.main(["fail", "write-midi", "write-midi-failed", "no", "pudo"]) == 0
    assert parse_line(capsys.readouterr().out.strip()) == {
        "event": "fail", "step": "write-midi",
        "error": {"code": "write-midi-failed", "params": {}, "detail": "no pudo"}}
    assert progress.main(["progress", "x"]) == 2


def test_subject_names_what_a_step_separates_or_reads():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.subject("separate-others", "heads", ["organ", "violin"], 2, 7)
    reporter.subject("bass:check-track", "instrument", ["bass-4-string"], engine="swift-f0")
    events = read_events(stream)
    assert events[0] == {"event": "subject", "step": "separate-others", "kind": "heads", "items": ["organ", "violin"],
                         "pass": 2, "passes": 7}
    assert events[1]["engine"] == "swift-f0" and "pass" not in events[1]
    with pytest.raises(ProtocolError):
        reporter.subject("x", "colors", ["red"])
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + json.dumps({"event": "subject", "step": "x", "kind": "tracks", "items": "bass"}))
    assert progress.describe_event(events[0]) == "[separate-others] heads: organ, violin (2/7)"


def fail_events(stream: io.StringIO) -> list[dict]:
    events = [parse_line(line) for line in stream.getvalue().splitlines()]
    return [event for event in events if event and event["event"] == "fail"]


def test_a_cancellable_job_reports_its_coded_failure_on_the_current_step():
    from zapada.errors import CodedError

    stream = io.StringIO()

    def job() -> None:
        raise CodedError("export-no-audio")

    assert progress.run_cancellable_job(job, ProgressReporter(stream), lambda: "write", "a test") == 1
    assert [(event["step"], event["error"]["code"]) for event in fail_events(stream)] == [("write", "export-no-audio")]


def test_a_cancellable_job_turns_a_disk_error_into_its_own_code():
    from zapada.errors import ErrorInfo

    stream = io.StringIO()

    def job() -> None:
        raise OSError(28, "No space left on device")

    code = progress.run_cancellable_job(job, ProgressReporter(stream), lambda: "write", "a test",
                                        lambda error: ErrorInfo("export-unwritable", {"path": "x"}, str(error)))
    assert code == 1 and fail_events(stream)[0]["error"]["code"] == "export-unwritable"


def test_a_cancelled_job_ends_its_steps_without_reporting_a_failure():
    """SIGTERM from the queue: the step in progress is left without a failure of its own and the writers' cleanup
    runs; the handler of the signal is given back afterwards."""
    import signal
    import time

    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    cleaned = []

    def job() -> None:
        with reporter.step("write"):
            try:
                signal.raise_signal(signal.SIGTERM)
                time.sleep(5)
            finally:
                cleaned.append(True)

    previous = signal.getsignal(signal.SIGTERM)
    assert progress.run_cancellable_job(job, reporter, lambda: "write", "a test") == 1
    assert cleaned == [True] and fail_events(stream) == []
    assert signal.getsignal(signal.SIGTERM) is previous


class SignalledCondition(threading.Condition):
    """A condition that receives SIGTERM the moment its lock is taken, before the `with` block protects it: the
    worst moment for a cancel (multiprocessing.Queue.put enters one, over a plain Lock, on every put)."""

    def __enter__(self):
        entered = super().__enter__()
        signal.raise_signal(signal.SIGTERM)
        return entered


def test_a_cancel_inside_checkpoints_never_leaves_a_lock_taken():
    """The raising handler would leave the condition's lock taken by the main thread and the cleanup below would
    wait forever: the hung video export of a cancelled job, with ffmpeg and its drawing processes alive."""
    stream = io.StringIO()
    condition = SignalledCondition(threading.Lock())
    is_lock_free = []

    def job() -> None:
        try:
            with progress.cancellation_checkpoints() as raise_if_cancelled:
                with condition:
                    pass
                raise_if_cancelled()
        finally:
            is_lock_free.append(condition.acquire(timeout=1))

    previous = signal.getsignal(signal.SIGTERM)
    assert progress.run_cancellable_job(job, ProgressReporter(stream), lambda: "write", "a test") == 1
    assert is_lock_free == [True] and fail_events(stream) == []
    assert signal.getsignal(signal.SIGTERM) is previous


def test_a_cancel_not_checked_inside_checkpoints_is_raised_when_they_end():
    reached = []

    def job() -> None:
        with progress.cancellation_checkpoints():
            signal.raise_signal(signal.SIGTERM)
            reached.append("after the signal")
        reached.append("after the block")

    assert progress.run_cancellable_job(job, ProgressReporter(io.StringIO()), lambda: "write", "a test") == 1
    assert reached == ["after the signal"]


def test_phase_says_what_a_step_does_while_it_may_go_quiet():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.phase("separate-mix", "loading-model", model="model:bs-roformer-sw", size_mb=680, device="gpu")
    reporter.phase("check-memory", "waiting-for-memory", needed_mb=3000, free_mb=1200)
    events = read_events(stream)
    assert events[0] == {"event": "phase", "step": "separate-mix", "phase": "loading-model",
                         "detail": {"model": "model:bs-roformer-sw", "size_mb": 680, "device": "gpu"}}
    assert events[1]["detail"] == {"needed_mb": 3000, "free_mb": 1200}


def test_phase_rejects_an_unknown_phase_in_the_emitter_and_the_parser():
    with pytest.raises(ProtocolError):
        ProgressReporter(io.StringIO()).phase("x", "daydreaming")
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + json.dumps({"event": "phase", "step": "x", "phase": "daydreaming"}))
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + json.dumps({"event": "phase", "step": "x", "phase": "loading-model", "detail": [1]}))


def test_a_terminal_shows_the_phase_as_a_line():
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    stream = Terminal()
    ProgressReporter(stream).phase("load-model", "loading-model", model="engine:transkun")
    assert stream.getvalue() == "[load-model] loading-model (model=engine:transkun)\n"


def test_the_engine_update_units_phases_and_subjects_travel_through_the_protocol():
    stream = io.StringIO()
    ticks = itertools.count()
    reporter = ProgressReporter(stream, clock=lambda: float(next(ticks)))
    reporter.start("prepare-engine")
    reporter.update("prepare-engine", 10, 100, "files")
    reporter.phase("prepare-engine", "removing-packages", count=2, names="ncls, sox")
    reporter.subject("install-engine", "packages", ["torch", "numpy"])
    reporter.update("prepare-engine", 20, 100, "packages")
    reporter.phase("install-engine", "compiling-packages")
    reporter.phase("check-engine", "loading-torch")
    reporter.phase("check-engine", "testing-device", device="gpu")
    reporter.subject("check-engine", "modules", ["pytorch_lightning"])
    reporter.update("prepare-engine", 3, 11, "modules")
    events = read_events(stream)
    assert [event["phase"] for event in events if event["event"] == "phase"] == [
        "removing-packages", "compiling-packages", "loading-torch", "testing-device"]
    assert {event["unit"] for event in events if event["event"] == "progress"} == {"files", "packages", "modules"}
    for event in events:
        assert parse_line(PREFIX + json.dumps(event)) == event


def test_a_terminal_shows_the_files_and_the_module_of_the_engine_update():
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    stream = Terminal()
    reporter = ProgressReporter(stream)
    reporter.start("prepare-engine")
    reporter.update("prepare-engine", 50, 100, "files")
    reporter.subject("check-engine", "modules", ["torch"])
    assert stream.getvalue().splitlines()[1:] == ["[prepare-engine] 50% 50/100 files", "[check-engine] modules: torch"]
