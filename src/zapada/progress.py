"""Protocolo de progreso de los trabajos: líneas JSON con un prefijo fijo en stdout. Contrato en docs/formats.md.

Solo usa la biblioteca estándar para que lo importen todos los entornos (la raíz, engines/transkun y engines/omr
ponen src/ en el PYTHONPATH). Desde bash se emite con `python -m zapada.progress <evento> <paso> [error]`.

Cada trabajo anuncia primero su plan (ids de paso estables, un peso relativo para la barra general y, si
corresponde, el grupo de pasos que la interfaz muestra como una sola fila) y después, por paso: start, progress
(hecho y total en una unidad, con ritmo y tiempo restante medidos), done, skip o fail. Un trabajo puede además
avisar un hito (`ready`): algo que otros trabajos esperaban de él ya está disponible aunque él siga corriendo
(fetch avisa que el audio ya está), y qué procesador usa un paso (`device`: gpu o cpu). La interfaz traduce los ids a
textos: el CLI nunca manda la etiqueta visible.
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
EVENTS = ("plan", "start", "progress", "done", "skip", "fail", "ready", "device", "subject")
DEVICES = ("gpu", "cpu")
# Qué nombra un evento `subject`: pistas (ids de stems.json), cabezas de la curación (ids de mega_model) o el
# instrumento que se transcribe (id de track_notes), junto al motor que lo lee.
SUBJECT_KINDS = ("tracks", "heads", "instrument")
UNITS = ("bytes", "seconds", "frames", "segments", "blocks", "tiles", "sheets", "tracks")
MIN_INTERVAL_SECONDS = 0.2
RATE_SMOOTHING = 0.3


class ProtocolError(ValueError):
    """Una línea con el prefijo del protocolo que no es un evento válido."""


@dataclass(frozen=True)
class PlannedStep:
    """`group` es el id del grupo de pasos que la interfaz junta en una fila; vacío, el paso es su propio grupo."""

    id: str
    weight: float = 1.0
    group: str = ""


@dataclass
class _Throughput:
    """Último punto informado y ritmo suavizado de un paso; sin punto todavía, last_done es None."""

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
    raise JobCancelled()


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
        reporter.fail(current_step(), ErrorInfo.from_exception(error))
        return 1
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


class ProgressReporter:
    """Emite el protocolo; seguro entre hilos (fetch baja video y audio a la vez).

    `update` se limita a una línea cada MIN_INTERVAL_SECONDS por paso, salvo la primera (pasa la barra a
    determinada) y la que llega al total, y omite las que repiten el último valor. El ritmo se mide desde el primer
    punto con avance mayor que cero: lo que tarda una herramienta en arrancar (yt-dlp resolviendo el formato, los
    procesos de lectura levantando) no es ritmo de trabajo y daría un restante absurdo.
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
            raise ProtocolError(f"Unidad desconocida: {unit}")
        now = self.clock()
        with self._lock:
            state = self._throughput.get(step)
            if state is None:
                raise ProtocolError(f"Progreso de un paso que no empezó: {step}")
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

    def skip(self, step: str) -> None:
        self._forget(step)
        self._write({"event": "skip", "step": step})

    def fail(self, step: str, error: ErrorInfo | str) -> None:
        """`error` es la carga estructurada (código, parámetros, detalle); un texto suelto viaja como detalle."""
        info = ErrorInfo(detail=error) if isinstance(error, str) else error
        self._forget(step)
        self._write({"event": "fail", "step": step, "error": info.to_payload()})

    def ready(self, milestone: str) -> None:
        """Hito del trabajo: lo que otros pasos esperaban (por ejemplo, "audio") ya está en disco."""
        self._write({"event": "ready", "milestone": milestone})

    def device(self, step: str, device: str) -> None:
        """Procesador con el que corre el paso (`gpu` o `cpu`): la interfaz lo muestra junto al avance."""
        if device not in DEVICES:
            raise ProtocolError(f"Procesador desconocido: {device}")
        self._write({"event": "device", "step": step, "device": device})

    def subject(self, step: str, kind: str, items: Sequence[str], pass_number: int | None = None,
                passes: int | None = None, engine: str = "") -> None:
        """Qué saca o lee el paso (los instrumentos que separa, las cabezas de una pasada, el instrumento que
        transcribe y con qué motor): la interfaz lo muestra en la fila del paso."""
        if kind not in SUBJECT_KINDS:
            raise ProtocolError(f"Tipo de sujeto desconocido: {kind}")
        event = {"event": "subject", "step": step, "kind": kind, "items": list(items)}
        if pass_number is not None and passes is not None:
            event.update({"pass": pass_number, "passes": passes})
        if engine:
            event["engine"] = engine
        self._write(event)

    def forward(self, event: dict) -> None:
        """Reenvía tal cual un evento que emitió otro proceso (por ejemplo el motor OMR): fetch lo anuncia en su
        plan."""
        self._write(event)

    @contextmanager
    def step(self, step: str) -> Iterator[None]:
        """start al entrar, done al salir bien; ante una excepción emite fail con su error estructurado y la deja
        pasar."""
        self.start(step)
        try:
            yield
        except StepStopped:
            raise
        except BaseException as error:
            self.fail(step, ErrorInfo.from_exception(error))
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
    """Línea legible para una terminal (cuando stdout no es la app)."""
    kind = event["event"]
    if kind == "plan":
        return "plan: " + ", ".join(step["id"] for step in event["steps"])
    if kind == "ready":
        return f"ready: {event['milestone']}"
    if kind == "device":
        return f"[{event['step']}] device: {event['device']}"
    if kind == "subject":
        passes = f" ({event['pass']}/{event['passes']})" if "pass" in event else ""
        engine = f" [{event['engine']}]" if event.get("engine") else ""
        return f"[{event['step']}] {event['kind']}: {', '.join(event['items'])}{passes}{engine}"
    if kind != "progress":
        suffix = f": {ErrorInfo.from_payload(event.get('error'))}" if kind == "fail" else ""
        return f"[{event['step']}] {kind}{suffix}"
    total = event["total"]
    amount = f"{event['done']:.0f}" + ("" if total is None else f"/{total:.0f}") + f" {event['unit']}"
    percent = "" if not total else f" {event['done'] / total:.0%}"
    remaining = "" if event["remaining"] is None else f" ({event['remaining']:.0f} s)"
    return f"[{event['step']}]{percent} {amount}{remaining}"


def parse_line(line: str) -> dict | None:
    """Evento de una línea del protocolo; None si la línea es salida común del programa.

    Lanza ProtocolError si la línea tiene el prefijo pero no es un evento válido.
    """
    if not line.startswith(PREFIX):
        return None
    try:
        event = json.loads(line[len(PREFIX):])
    except json.JSONDecodeError as error:
        raise ProtocolError(f"JSON inválido en la línea de progreso: {error}") from error
    if not isinstance(event, dict) or event.get("event") not in EVENTS:
        raise ProtocolError(f"Evento desconocido: {line[len(PREFIX):][:80]}")
    if event["event"] == "plan":
        steps = event.get("steps")
        if not isinstance(steps, list) or not all(isinstance(step, dict) and isinstance(step.get("id"), str)
                                                  for step in steps):
            raise ProtocolError("El plan necesita una lista de pasos con id")
        return event
    if event["event"] == "ready":
        if not isinstance(event.get("milestone"), str):
            raise ProtocolError("El evento ready necesita el hito")
        return event
    if not isinstance(event.get("step"), str):
        raise ProtocolError(f"El evento {event['event']} necesita el id del paso")
    if event["event"] == "subject":
        items = event.get("items")
        if event.get("kind") not in SUBJECT_KINDS or not isinstance(items, list) or not all(
                isinstance(item, str) for item in items):
            raise ProtocolError(f"Sujeto inválido: {line[len(PREFIX):][:80]}")
        return event
    if event["event"] == "device" and event.get("device") not in DEVICES:
        raise ProtocolError(f"Procesador inválido: {line[len(PREFIX):][:80]}")
    if event["event"] == "progress" and (
            event.get("unit") not in UNITS or not isinstance(event.get("done"), (int, float))):
        raise ProtocolError(f"Progreso inválido: {line[len(PREFIX):][:80]}")
    return event


def main(arguments: list[str]) -> int:
    """Emisor para scripts de bash: start, done, skip o fail de un paso ya anunciado en el plan."""
    if len(arguments) < 2 or arguments[0] not in ("start", "done", "skip", "fail"):
        print("Uso: python -m zapada.progress start|done|skip|fail <paso> [código-de-error [detalle]]",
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
