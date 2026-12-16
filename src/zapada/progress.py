"""Jobs' progress protocol: JSON lines with a fixed prefix on stdout. Contract in docs/formats.md.

It only uses the standard library so every environment can import it (the root, engines/transkun and engines/omr put
src/ on the PYTHONPATH). From bash it is emitted with `python -m zapada.progress <event> <step> [error]`.

Each job first announces its plan (stable step ids, a relative weight for the overall bar and, if applicable, the group
of steps the interface shows as a single row) and then, per step: start, progress (done and total in a unit, with
measured rate and remaining time), done, skip or fail. A job can also announce a milestone (`ready`): something other
jobs were waiting for from it is already available even though it keeps running (fetch announces that the audio is
already there), what a step is doing while it may go quiet (`phase`), and which processor a step uses (`device`: gpu
or cpu). The interface translates the ids into texts: the CLI never sends the visible label.
"""
from __future__ import annotations

import json
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TextIO

from zapada.errors import CodedError, ErrorInfo

logger = logging.getLogger(__name__)

PREFIX = "@@zapada-progress "
EVENTS = ("plan", "start", "progress", "done", "skip", "fail", "error", "ready", "device", "subject", "phase")
GPU_DEVICE, CPU_DEVICE = "gpu", "cpu"
DEVICES = (GPU_DEVICE, CPU_DEVICE)
# What a `subject` event names: tracks (stems.json ids), heads of the curation (mega_model ids) or the instrument being
# transcribed (track_notes id), along with the engine that reads it, or the files a download step has in flight
# (`downloads`: wheel file names or `kind:name` of the first start items). `found` is not what the step works on but
# what it found so far (the Mega's heads that passed the curation's first filter, growing pass by pass, and at the
# end the heads the curation kept): it is kept apart from the other subjects. `modules` is the module the engine check
# is importing now and `packages` the ones an engine update is installing (distribution names).
SUBJECT_KINDS = ("tracks", "heads", "instrument", "downloads", "found", "modules", "packages")
FOUND_SUBJECT = "found"
# What a `phase` event says a step is doing during a stretch that may send nothing: the concrete reason the app gives
# when the step goes quiet. `detail` carries what it names (model, size_mb, device, needed_mb, free_mb).
PHASE_DOWNLOADING_MODEL, PHASE_LOADING_MODEL, PHASE_WAITING_FOR_MEMORY = (
    "downloading-model", "loading-model", "waiting-for-memory")
# The stretches of an AI engine update and its check (`detail`: count and names of the packages, the device).
PHASE_REMOVING_PACKAGES, PHASE_COMPILING_PACKAGES, PHASE_SWAPPING_ENGINE = (
    "removing-packages", "compiling-packages", "swapping-engine")
PHASE_LOADING_TORCH, PHASE_TESTING_DEVICE = "loading-torch", "testing-device"
PHASES = (PHASE_DOWNLOADING_MODEL, PHASE_LOADING_MODEL, PHASE_WAITING_FOR_MEMORY, PHASE_REMOVING_PACKAGES,
          PHASE_COMPILING_PACKAGES, PHASE_SWAPPING_ENGINE, PHASE_LOADING_TORCH,
          PHASE_TESTING_DEVICE)
UNITS = ("bytes", "seconds", "frames", "segments", "blocks", "tiles", "sheets", "tracks", "sounds", "files",
         "packages", "modules")
MIN_INTERVAL_SECONDS = 0.2
RATE_SMOOTHING = 0.3


class ProtocolError(ValueError):
    """A line with the protocol's prefix that is not a valid event."""


@dataclass(frozen=True)
class PlannedStep:
    """`group` is the id of the group of steps the interface gathers in one row; empty, the step is its own group."""

    id: str
    weight: float = 1.0
    group: str = ""


@dataclass
class _Throughput:
    """Last reported point and smoothed rate of a step; with no point yet, last_done is None."""

    last_time: float
    last_done: float | None = None
    rate: float | None = None
    has_reported: bool = False


class StepStopped(Exception):
    """A step stopped without failing on its own: another step of the same run failed, or the queue cancelled the job.
    It reports no failure: the failure the app shows is the one that caused it, and the app marks the stopped step as
    cancelled."""


class JobCancelled(StepStopped):
    """The queue cancelled the job (SIGTERM; SIGBREAK on Windows). Raised in the main thread, so every writer on the
    way out removes what it left half written."""


def _raise_cancelled(_number: int, _frame: object) -> None:
    """Raises once: a cancel arrives through stdin and as a signal, and a second exception in the middle of the
    cleanup would cut it short."""
    if _CancelState.is_raised:
        return
    _CancelState.is_raised = True
    raise JobCancelled()


class _CancelState:
    is_raised = False


def _cancel_signals() -> list[int]:
    return [getattr(signal, name) for name in ("SIGTERM", "SIGBREAK") if hasattr(signal, name)]


@contextmanager
def cancellation_checkpoints() -> Iterator[Callable[[], None]]:
    """Inside a cancellable job, defers the cancel to explicit checkpoints while the block runs: the signal only
    records the request, and the function this yields raises JobCancelled when called after it. On leaving the block
    the raising handler is back, and a request not checked yet is raised there.

    For code that takes locks on the main thread at a high rate (multiprocessing queues and their threads). The
    handler raises between any 2 bytecodes, also right after a lock's `__enter__` returned and before the `with`
    block protects it: the lock stays taken, and the cleanup that needs it (closing the queue, again at interpreter
    exit) waits on it forever, with the children of the job still alive."""
    requested = threading.Event()

    def record(_number: int, _frame: object) -> None:
        requested.set()

    def raise_if_cancelled() -> None:
        if requested.is_set():
            raise JobCancelled()

    previous = {number: signal.signal(number, record) for number in _cancel_signals()}
    try:
        yield raise_if_cancelled
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    raise_if_cancelled()


def run_cancellable_job(job: Callable[[], object], reporter: ProgressReporter, current_step: Callable[[], str],
                        subject: str, write_error: Callable[[OSError], ErrorInfo] = ErrorInfo.from_exception) -> int:
    """Runs the job of an export or render CLI and returns its exit code: 0 when it ends; 1 when it is cancelled
    (nothing is reported: the app asked for it) or fails, reported on `current_step()` with its code. `write_error`
    turns a disk error into the code of that CLI; any other unexpected error keeps its text."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _CancelState.is_raised = False
    previous = {number: signal.signal(number, _raise_cancelled) for number in _cancel_signals()}
    try:
        job()
    except JobCancelled:
        logger.info("Cancelled: %s", subject)
        return 1
    except CodedError as error:
        logger.error("Failed: %s: %s", subject, error.info)
        reporter.fail(current_step(), error.info)
        return 1
    except OSError as error:
        logger.error("Could not write %s: %s", subject, error)
        reporter.fail(current_step(), write_error(error))
        return 1
    except (RuntimeError, ValueError) as error:
        logger.exception("Failed: %s", subject)
        reporter.fail(current_step(), ErrorInfo.from_process_exception(error))
        return 1
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


class ProgressReporter:
    """Emits the protocol; thread-safe (fetch downloads video and audio at once).

    `update` is limited to one line every MIN_INTERVAL_SECONDS per step, except the first (it turns the bar
    determinate) and the one that reaches the total, and it omits those that repeat the last value. The rate is
    measured from the first point with progress greater than zero: how long a tool takes to start (yt-dlp resolving
    the format, the reading processes coming up) is not work rate and would give an absurd remainder.
    """

    def __init__(self, stream: TextIO | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.stream = stream or sys.stdout
        self.clock = clock
        self._lock = threading.Lock()
        self._throughput: dict[str, _Throughput] = {}

    def plan(self, steps: Sequence[PlannedStep]) -> None:
        self._write({"event": "plan", "steps": [
            {"id": step.id, "weight": step.weight, **({"group": step.group} if step.group else {})}
            for step in steps]})

    def start(self, step: str) -> None:
        now = self.clock()
        with self._lock:
            self._throughput[step] = _Throughput(last_time=now)
        self._write({"event": "start", "step": step})

    def update(self, step: str, done: float, total: float | None, unit: str) -> None:
        if unit not in UNITS:
            raise ProtocolError(f"Unknown unit: {unit}")
        now = self.clock()
        with self._lock:
            state = self._throughput.get(step)
            if state is None:
                raise ProtocolError(f"Progress of a step that did not start: {step}")
            is_final = total is not None and done >= total
            elapsed = now - state.last_time
            is_throttled = state.has_reported and elapsed < MIN_INTERVAL_SECONDS and not is_final
            if done == state.last_done or is_throttled:
                return
            state.has_reported = True
            if state.last_done is not None and elapsed > 0 and done > state.last_done:
                instant = (done - state.last_done) / elapsed
                state.rate = instant if state.rate is None else (
                    RATE_SMOOTHING * instant + (1 - RATE_SMOOTHING) * state.rate)
            if done > 0 or state.last_done is not None:
                state.last_time, state.last_done = now, done
            rate = state.rate
        remaining = None
        if total is not None and rate and rate > 0:
            remaining = max(0.0, (total - done) / rate)
        self._write({
            "event": "progress", "step": step, "done": done, "total": total, "unit": unit,
            "rate": None if rate is None else round(rate, 3),
            "remaining": None if remaining is None else round(remaining, 1),
        })

    def done(self, step: str) -> None:
        self._forget(step)
        self._write({"event": "done", "step": step})

    def skip(self, step: str, reason: ErrorInfo | None = None) -> None:
        """The step has nothing to do. With a `reason` it is optional work that could not run (its error payload says
        why); without one it was already done."""
        self._forget(step)
        event = {"event": "skip", "step": step}
        if reason is not None:
            event["error"] = reason.to_payload()
        self._write(event)

    def up_to_date(self, step: str, seconds: float | None = None) -> None:
        """The step has nothing to redo because what it makes is already current (a `skip` event marked `up_to_date`):
        the interface shows it as done, with the `seconds` the earlier run took if they are known. A step that does not
        apply is a plain `skip`, with its reason if it is optional work."""
        self._forget(step)
        event = {"event": "skip", "step": step, "up_to_date": True}
        if seconds is not None:
            event["seconds"] = round(seconds, 1)
        self._write(event)

    def fail(self, step: str, error: ErrorInfo | str) -> None:
        """`error` is the structured payload (code, parameters, detail); a loose text travels as the detail."""
        info = ErrorInfo(detail=error) if isinstance(error, str) else error
        self._forget(step)
        self._write({"event": "fail", "step": step, "error": info.to_payload()})

    def error(self, info: ErrorInfo) -> None:
        """The process ends with this error outside any step (zapada.errors.run_cli sends it)."""
        self._write({"event": "error", "error": info.to_payload()})

    def ready(self, milestone: str) -> None:
        """Job milestone: what other steps were waiting for (for example, "audio") is already on disk."""
        self._write({"event": "ready", "milestone": milestone})

    def device(self, step: str, device: str, is_fallback: bool = False) -> None:
        """Processor the step runs on (`gpu` or `cpu`): the interface shows it next to the progress. `is_fallback`
        says that the step would run on the graphics card and runs on the processor instead (no usable GPU, "CPU only"
        chosen, or the retry after running out of GPU memory); the interface then adds that it is slower. A step that
        runs on the processor by design does not set it."""
        if device not in DEVICES:
            raise ProtocolError(f"Unknown processor: {device}")
        if is_fallback and device != CPU_DEVICE:
            raise ProtocolError("Only a step on the processor can be a fallback")
        event = {"event": "device", "step": step, "device": device}
        if is_fallback:
            event["fallback"] = True
        self._write(event)

    def subject(self, step: str, kind: str, items: Sequence[str], pass_number: int | None = None,
                passes: int | None = None, engine: str = "", unit: dict[str, str] | None = None) -> None:
        """What the step takes out or reads (the instruments it separates, the heads of one pass, the instrument it
        transcribes and with which engine): the interface shows it in the step's row. `unit` ({"head", "name"}) names
        the curated track an `instrument` subject reads, for the units that have no catalog instrument yet."""
        if kind not in SUBJECT_KINDS:
            raise ProtocolError(f"Unknown subject kind: {kind}")
        event = {"event": "subject", "step": step, "kind": kind, "items": list(items)}
        if pass_number is not None and passes is not None:
            event.update({"pass": pass_number, "passes": passes})
        if engine:
            event["engine"] = engine
        if unit:
            event["unit"] = unit
        self._write(event)

    def phase(self, step: str, phase: str, **detail: str | int | float) -> None:
        """What the step is doing during a stretch that can send nothing (loading the model, waiting for graphics
        memory): the app shows it as the reason if the step goes quiet. The next progress, or the end of the step,
        replaces it."""
        if phase not in PHASES:
            raise ProtocolError(f"Unknown phase: {phase}")
        self._write({"event": "phase", "step": step, "phase": phase, "detail": detail})

    def forward(self, event: dict) -> None:
        """Forwards as is an event another process emitted (for example the OMR engine): fetch announces it in its
        plan."""
        self._write(event)

    @contextmanager
    def step(self, step: str) -> Iterator[None]:
        """start on entering, done on a clean exit; on an exception it emits fail with its structured error and lets
        it through."""
        self.start(step)
        try:
            yield
        except StepStopped:
            raise
        except BaseException as error:
            self.fail(step, ErrorInfo.from_process_exception(error))
            raise
        self.done(step)

    def _forget(self, step: str) -> None:
        with self._lock:
            self._throughput.pop(step, None)

    def _write(self, event: dict) -> None:
        line = describe_event(event) if self.stream.isatty() else PREFIX + json.dumps(event, ensure_ascii=False)
        with self._lock:
            self.stream.write(line + "\n")
            self.stream.flush()


def describe_event(event: dict) -> str:
    """Human-readable line for a terminal (when stdout is not the app)."""
    kind = event["event"]
    if kind == "plan":
        return "plan: " + ", ".join(step["id"] for step in event["steps"])
    if kind == "ready":
        return f"ready: {event['milestone']}"
    if kind == "error":
        return f"error: {ErrorInfo.from_payload(event.get('error'))}"
    if kind == "device":
        return f"[{event['step']}] device: {event['device']}"
    if kind == "subject":
        passes = f" ({event['pass']}/{event['passes']})" if "pass" in event else ""
        engine = f" [{event['engine']}]" if event.get("engine") else ""
        return f"[{event['step']}] {event['kind']}: {', '.join(event['items'])}{passes}{engine}"
    if kind == "phase":
        detail = ", ".join(f"{key}={value}" for key, value in event.get("detail", {}).items())
        return f"[{event['step']}] {event['phase']}" + (f" ({detail})" if detail else "")
    if kind != "progress":
        suffix = f": {ErrorInfo.from_payload(event.get('error'))}" if event.get("error") else ""
        return f"[{event['step']}] {kind}{suffix}"
    total = event["total"]
    amount = f"{event['done']:.0f}" + ("" if total is None else f"/{total:.0f}") + f" {event['unit']}"
    percent = "" if not total else f" {event['done'] / total:.0%}"
    remaining = "" if event["remaining"] is None else f" ({event['remaining']:.0f} s)"
    return f"[{event['step']}]{percent} {amount}{remaining}"


def parse_line(line: str) -> dict | None:
    """Event of a protocol line; None if the line is ordinary program output.

    Raises ProtocolError if the line has the prefix but is not a valid event.
    """
    if not line.startswith(PREFIX):
        return None
    try:
        event = json.loads(line[len(PREFIX):])
    except json.JSONDecodeError as error:
        raise ProtocolError(f"Invalid JSON in the progress line: {error}") from error
    if not isinstance(event, dict) or event.get("event") not in EVENTS:
        raise ProtocolError(f"Unknown event: {line[len(PREFIX):][:80]}")
    if event["event"] == "plan":
        steps = event.get("steps")
        if not isinstance(steps, list) or not all(isinstance(step, dict) and isinstance(step.get("id"), str)
                                                  for step in steps):
            raise ProtocolError("The plan needs a list of steps with an id")
        return event
    if event["event"] == "ready":
        if not isinstance(event.get("milestone"), str):
            raise ProtocolError("The ready event needs the milestone")
        return event
    if event["event"] == "error":
        if not isinstance(event.get("error"), dict):
            raise ProtocolError("The error event needs its error object")
        return event
    if not isinstance(event.get("step"), str):
        raise ProtocolError(f"The event {event['event']} needs the id of the step")
    if event["event"] == "subject":
        items = event.get("items")
        if event.get("kind") not in SUBJECT_KINDS or not isinstance(items, list) or not all(
                isinstance(item, str) for item in items):
            raise ProtocolError(f"Invalid subject: {line[len(PREFIX):][:80]}")
        unit = event.get("unit")
        if unit is not None and not (isinstance(unit, dict) and all(
                isinstance(unit.get(field), str) for field in ("head", "name"))):
            raise ProtocolError(f"Invalid subject unit: {line[len(PREFIX):][:80]}")
        return event
    if event["event"] == "phase" and (
            event.get("phase") not in PHASES or not isinstance(event.get("detail", {}), dict)):
        raise ProtocolError(f"Invalid phase: {line[len(PREFIX):][:80]}")
    if event["event"] == "device" and (
            event.get("device") not in DEVICES or not isinstance(event.get("fallback", False), bool)):
        raise ProtocolError(f"Invalid processor: {line[len(PREFIX):][:80]}")
    if event["event"] == "progress" and (
            event.get("unit") not in UNITS or not isinstance(event.get("done"), (int, float))):
        raise ProtocolError(f"Invalid progress: {line[len(PREFIX):][:80]}")
    return event


def main(arguments: list[str]) -> int:
    """Emitter for bash scripts: start, done, skip or fail of a step already announced in the plan."""
    if len(arguments) < 2 or arguments[0] not in ("start", "done", "skip", "fail"):
        print("Usage: python -m zapada.progress start|done|skip|fail <step> [error-code [detail]]",
              file=sys.stderr)
        return 2
    event, step = arguments[0], arguments[1]
    reporter = ProgressReporter()
    if event == "fail":
        reporter.fail(step, ErrorInfo(arguments[2] if len(arguments) > 2 else "", detail=" ".join(arguments[3:])))
    else:
        getattr(reporter, event)(step)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
