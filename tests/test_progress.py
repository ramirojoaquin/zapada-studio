"""Protocolo de progreso: emisor, parser y CLI de bash."""
import io
import json

import pytest

from zapada import progress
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


def test_step_context_emits_fail_and_reraises():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    with pytest.raises(RuntimeError):
        with reporter.step("proxy"):
            raise RuntimeError("ffmpeg murió")
    assert read_events(stream)[-1] == {"event": "fail", "step": "proxy",
                                         "error": {"code": "", "params": {}, "detail": "ffmpeg murió"}}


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
    assert parse_line("Listo: /tmp/obra") is None
    for payload in ("{no es json", json.dumps({"event": "nope"}), json.dumps({"event": "start"}),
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
    assert parse_line(capsys.readouterr().out.strip()) == {"event": "fail", "step": "write-midi",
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
