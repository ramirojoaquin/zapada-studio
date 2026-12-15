"""Long-lived note engine workers: one process per engine script takes the parts of a run in turn."""
from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.runtime.engine_serving import SERVED_LINE, serve_requests
from zapada.transcription import engine_workers
from zapada.transcription.engine_workers import EngineWorkers
from zapada.transcription.track_transcription import EngineRequest

# A note engine that counts its model loads: it writes its pid and how many requests it served. An audio named
# "fail" ends it with an error, as a real engine dies; "wait" blocks until its file "release" exists.
FAKE_ENGINE = '''
import json, os, sys, time
from pathlib import Path
from zapada.progress import ProgressReporter
from zapada.runtime.engine_serving import SERVE_OPTION, serve_requests

served = []

def run(arguments):
    audio, output = Path(arguments[0]), Path(arguments[1])
    reporter = ProgressReporter()
    with reporter.step("transcribe"):
        if audio.name == "fail":
            print("the model broke")
            sys.exit(3)
        if audio.name == "wait":
            while not (audio.parent / "release").exists():
                time.sleep(0.01)
        served.append(audio.name)
        output.write_text(json.dumps({"pid": os.getpid(), "served": len(served)}))

if sys.argv[1:] == [SERVE_OPTION]:
    sys.exit(serve_requests(run))
run(sys.argv[1:])
'''


@pytest.fixture
def fake_engine(tmp_path, monkeypatch):
    script = tmp_path / "fake_engine.py"
    script.write_text(FAKE_ENGINE, encoding="utf-8")

    def build_command(request):
        return tmp_path, [sys.executable, str(script), str(request.audio), str(request.output)]

    monkeypatch.setattr(engine_workers, "engine_command", build_command)
    return tmp_path


def request(folder: Path, audio: str, output: str) -> EngineRequest:
    return EngineRequest("basic-pitch", folder / audio, folder / output, None, None, False)


def events(stream: io.StringIO) -> list[dict]:
    return [event for event in map(parse_line, stream.getvalue().splitlines()) if event is not None]


def test_the_parts_of_a_run_share_one_worker_that_loads_once(fake_engine):
    stream = io.StringIO()
    with EngineWorkers() as workers:
        first = workers.run(request(fake_engine, "bass", "bass.json"), ProgressReporter(stream))
        second = workers.run(request(fake_engine, "guitar", "guitar.json"), ProgressReporter(stream))
        assert workers.count() == 1
        process = workers._all[0].process
    assert first["pid"] == second["pid"]
    assert (first["served"], second["served"]) == (1, 2)
    assert [event["event"] for event in events(stream)] == ["start", "done", "start", "done"]
    assert process.poll() == 0


def test_parts_at_the_same_time_take_a_worker_each_and_reuse_them(fake_engine):
    results = {}
    with EngineWorkers() as workers:
        waiting = threading.Thread(target=lambda: results.update(
            wait=workers.run(request(fake_engine, "wait", "wait.json"), ProgressReporter(io.StringIO()))))
        waiting.start()
        results["bass"] = workers.run(request(fake_engine, "bass", "bass.json"), ProgressReporter(io.StringIO()))
        (fake_engine / "release").touch()
        waiting.join(timeout=30)
        results["piano"] = workers.run(request(fake_engine, "piano", "piano.json"), ProgressReporter(io.StringIO()))
        assert workers.count() == 2
    assert results["wait"]["pid"] != results["bass"]["pid"]
    assert results["piano"]["pid"] in {results["wait"]["pid"], results["bass"]["pid"]}


def test_a_worker_that_dies_fails_its_part_and_the_next_part_starts_a_new_one(fake_engine):
    stream = io.StringIO()
    with EngineWorkers() as workers:
        first = workers.run(request(fake_engine, "bass", "bass.json"), ProgressReporter(io.StringIO()))
        with pytest.raises(CodedError) as failure:
            workers.run(request(fake_engine, "fail", "fail.json"), ProgressReporter(stream))
        assert failure.value.info.code == "pitch-engine-failed"
        assert workers.count() == 0
        after = workers.run(request(fake_engine, "guitar", "guitar.json"), ProgressReporter(io.StringIO()))
    failed = [event for event in events(stream) if event["event"] == "fail"]
    assert [event["step"] for event in failed] == ["transcribe"]
    assert after["pid"] != first["pid"] and after["served"] == 1


def test_a_missing_interpreter_is_reported_before_starting_a_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_workers, "engine_command",
                        lambda _request: (tmp_path, [str(tmp_path / "python"), "script.py", "a", "b"]))
    with EngineWorkers() as workers, pytest.raises(CodedError) as failure:
        workers.run(request(tmp_path, "bass", "bass.json"), ProgressReporter(io.StringIO()))
    assert failure.value.info.code == "command-not-run"
    assert workers.count() == 0


def test_serve_requests_runs_each_line_and_marks_its_end():
    runs = []
    output = io.StringIO()
    assert serve_requests(runs.append, io.StringIO('["a.flac", "a.json"]\n\n["b.flac", "b.json", "--curve"]\n'),
                          output) == 0
    assert runs == [["a.flac", "a.json"], ["b.flac", "b.json", "--curve"]]
    assert output.getvalue().splitlines() == [SERVED_LINE, SERVED_LINE]


def test_the_served_line_is_not_a_progress_event():
    assert parse_line(SERVED_LINE) is None
    assert json.dumps(SERVED_LINE)
