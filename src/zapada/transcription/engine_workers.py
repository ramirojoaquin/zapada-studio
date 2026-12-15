"""Long-lived note engine workers for a transcribe-tracks run (development rule 13: each model loads once per run).

Before, every part started its own engine process, which imported its libraries and loaded its model again (about
1 s of imports for a Basic Pitch part that takes 1.5 s). Now the run keeps one worker per engine script and hands it
the parts in turn (`zapada.runtime.engine_serving`); the parts that run at the same time on the CPU each take an idle
worker or start one, so there are never more workers per script than parts at once. A worker that fails reports it
as a one-shot run does and is dropped; the next part starts a new one. `close` ends them all when the run ends.
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.runtime.engine_serving import SERVE_OPTION, SERVED_LINE
from zapada.runtime.processes import hidden_window_options
from zapada.transcription.track_transcription import (
    ENGINE_DETAIL_LINES,
    EngineRequest,
    engine_command,
    engine_process_environment,
)

logger = logging.getLogger(__name__)

# Seconds a worker has to end on its own once its input closes, before it is killed.
CLOSE_SECONDS = 10.0


class EngineWorker:
    """One engine process started with `--serve`, running one request at a time."""

    def __init__(self, directory: Path, command: list[str]) -> None:
        self.directory = directory
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, env=engine_process_environment(),
                                        **hidden_window_options())

    def run(self, arguments: list[str], output: Path, reporter: ProgressReporter) -> dict:
        """Sends the request, forwards its progress and returns what the engine wrote; CodedError if the worker died
        (reported on the step in progress unless the engine already reported it)."""
        current_step, has_failed = "load-model", False
        last_lines: deque[str] = deque(maxlen=ENGINE_DETAIL_LINES)
        try:
            self.process.stdin.write(json.dumps(arguments) + "\n")
            self.process.stdin.flush()
        except OSError as error:
            last_lines.append(str(error))
        for line in self.process.stdout:
            if line.rstrip("\n") == SERVED_LINE:
                return json.loads(output.read_text(encoding="utf-8"))
            event = parse_line(line)
            if event is None:
                sys.stdout.write(line)
                last_lines.append(line.rstrip())
                continue
            reporter.forward(event)
            if event.get("event") == "start":
                current_step = event["step"]
            has_failed = has_failed or event.get("event") == "fail"
        exit_code = self.process.wait()
        if not has_failed:
            reporter.fail(current_step, CodedError("pitch-engine-failed", "\n".join(last_lines),
                                                   exit_code=exit_code).info)
        raise CodedError("pitch-engine-failed", exit_code=exit_code)

    def close(self) -> None:
        """Closes its input so it ends on its own; kills it if it does not in CLOSE_SECONDS."""
        try:
            self.process.stdin.close()
        except OSError as error:
            logger.warning("The input of the engine worker %s was already closed: %s", self.process.pid, error)
        try:
            self.process.wait(timeout=CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        if self.process.stdout is not None:
            self.process.stdout.close()


class EngineWorkers:
    """The workers of a run, by engine script. Usable as a `NoteEngine` (`run`) from several threads at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle: dict[str, list[EngineWorker]] = {}
        self._all: list[EngineWorker] = []

    def __enter__(self) -> EngineWorkers:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()

    def run(self, request: EngineRequest, reporter: ProgressReporter) -> dict:
        directory, command = engine_command(request)
        if not Path(command[0]).is_file():
            raise CodedError("command-not-run", command[0], tool=f"engines/{directory.name}")
        script = command[1]
        worker = self._take(script, directory, [*command[:2], SERVE_OPTION])
        try:
            result = worker.run(command[2:], request.output, reporter)
        except CodedError:
            self._drop(worker)
            raise
        with self._lock:
            self._idle[script].append(worker)
        return result

    def close(self) -> None:
        with self._lock:
            workers, self._all, self._idle = self._all, [], {}
        for worker in workers:
            worker.close()

    def count(self) -> int:
        with self._lock:
            return len(self._all)

    def _drop(self, worker: EngineWorker) -> None:
        with self._lock:
            self._all.remove(worker)
        worker.close()

    def _take(self, script: str, directory: Path, command: list[str]) -> EngineWorker:
        """An idle worker of the script, or a new one; a worker that died is dropped from the run here."""
        with self._lock:
            idle = self._idle.setdefault(script, [])
            while idle:
                worker = idle.pop()
                if worker.process.poll() is None:
                    return worker
                self._all.remove(worker)
        worker = EngineWorker(directory, command)
        with self._lock:
            self._all.append(worker)
        return worker
