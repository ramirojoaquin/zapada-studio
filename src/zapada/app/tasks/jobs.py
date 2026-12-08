"""Cola de trabajos en segundo plano: cada paso del pipeline corre como subproceso del CLI (`python -m zapada <paso>`, QProcess).

El progreso llega por el protocolo de zapada.progress (docs/formats.md): el plan de pasos del trabajo y, por
paso, inicio, avance medido, fin, salto o falla. Acá vive el modelo (Job, StepProgress, JobGroup), puro y
probable sin procesos, y la cola que lo alimenta. Las líneas del protocolo no van al log: el log es la salida
propia del programa.
"""
from __future__ import annotations

import itertools
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from functools import partial
from pathlib import Path

import soundfile
from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, Signal

from zapada.errors import EXIT_GPU_MEMORY, GPU_OUT_OF_MEMORY, NO_ERROR, ErrorInfo
from zapada.progress import ProtocolError, parse_line
from zapada.runtime import device, engines, observed_costs, resource_budget
from zapada.transcription.track_notes import (
    CHOICE_USER,
    backup_track_outputs,
    requested_engine,
    track_argument,
    transcription_resource,
)
from zapada.transcription.track_notes import STAGE_ID as TRACK_TRANSCRIPTION_STAGE
from zapada.transcription.track_notes import build_arguments as track_arguments
from zapada.works.pipeline import (
    AUDIO_MILESTONE,
    STAGES_BY_ID,
    TRACKS_TRANSCRIPTION_STAGE,
    Resource,
    find_stage,
    prerequisite_stages,
)
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# La orden que corre un paso: el CLI de este mismo Python (`zapada-studio <paso>`); los argumentos del trabajo la siguen.
RUN_COMMAND = list(engines.CLI_PROGRAM)
LOG_LIMIT_CHARACTERS = 200_000
THROUGHPUT_WINDOW_SECONDS = 30.0
MIN_THROUGHPUT_SPAN_SECONDS = 3.0
# Recursos (zapada.runtime.resource_budget): en automático la cola arranca pasos mientras entren en la VRAM, la RAM y los núcleos
# libres de la máquina; en manual, a lo sumo MANUAL_GPU_JOBS de IA y MANUAL_CPU_JOBS de CPU (por omisión 1 y 3). Si un
# paso de IA corre en CPU (sin GPU o con "solo CPU") ocupa el cupo de IA igual y usa varios hilos de la máquina:
# mientras corre, en manual el resto de los pasos de CPU baja a este tope para no dejar sin aire a la interfaz (en
# automático lo resuelve la cuenta de núcleos).
MAX_CPU_JOBS_BESIDE_CPU_TRANSCRIPTION = 1
# Cada cuánto se mide lo que usa cada paso de IA en marcha (para aprender su pico real en esta máquina).
USAGE_SAMPLE_MILLISECONDS = 1500


class JobStatus(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


ACTIVE_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)
FINISHED_STEP_STATUSES = (StepStatus.DONE, StepStatus.SKIPPED)


@dataclass
class StepProgress:
    """Un paso del plan de un trabajo con su último avance informado (tiempos en segundos monótonos)."""

    id: str
    weight: float = 1.0
    group: str = ""
    status: StepStatus = StepStatus.PENDING
    done: float | None = None
    total: float | None = None
    unit: str = ""
    rate: float | None = None
    remaining: float | None = None
    reported_at: float | None = None
    error: ErrorInfo = NO_ERROR
    started_at: float | None = None
    finished_at: float | None = None
    device: str = ""
    # Último evento `subject` del paso sin `event` ni `step`: qué instrumentos o cabezas saca, o qué instrumento lee.
    subject: dict = field(default_factory=dict)

    @property
    def fraction(self) -> float | None:
        """0 a 1 si el paso sabe su total; None si es indeterminado (nunca se inventa una fracción)."""
        if self.status in FINISHED_STEP_STATUSES:
            return 1.0
        if self.done is None or not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    def duration(self, now: float) -> float | None:
        if self.started_at is None:
            return None
        return (self.finished_at if self.finished_at is not None else now) - self.started_at

    def remaining_at(self, now: float) -> float | None:
        """Lo que informó el CLI, descontado el tiempo que pasó desde ese informe."""
        if self.remaining is None or self.reported_at is None:
            return None
        return max(0.0, self.remaining - (now - self.reported_at))


class ThroughputWindow:
    """Fracción general medida en los últimos THROUGHPUT_WINDOW_SECONDS: de su pendiente sale el tiempo restante."""

    def __init__(self) -> None:
        self.samples: deque[tuple[float, float]] = deque()

    def add(self, now: float, fraction: float | None) -> None:
        if fraction is None:
            return
        self.samples.append((now, fraction))
        while self.samples and now - self.samples[0][0] > THROUGHPUT_WINDOW_SECONDS:
            self.samples.popleft()

    def remaining(self, now: float) -> float | None:
        if len(self.samples) < 2:
            return None
        (first_time, first_fraction), (last_time, last_fraction) = self.samples[0], self.samples[-1]
        span = last_time - first_time
        if span < MIN_THROUGHPUT_SPAN_SECONDS or last_fraction <= first_fraction:
            return None
        slope = (last_fraction - first_fraction) / span
        return max(0.0, (1.0 - last_fraction) / slope - (now - last_time))


@dataclass
class Job:
    id: int
    label: str
    arguments: list[str]
    work_root: Path | None = None
    stage: str = ""
    group_id: int | None = None
    before_start: Callable[[Job], None] | None = field(default=None, repr=False)
    work_title: str = ""
    status: JobStatus = JobStatus.QUEUED
    steps: list[StepProgress] = field(default_factory=list)
    log: str = ""
    error: ErrorInfo = NO_ERROR
    exit_code: int | None = None
    started_at: float | None = None
    finished_at: float | None = None
    finished_wall: datetime | None = None
    throughput: ThroughputWindow = field(default_factory=ThroughputWindow, repr=False)
    milestones: list[str] = field(default_factory=list)
    is_cpu_transcription: bool = False
    # Cabezas por pasada con las que corre el Mega (su costo en la cola depende de ellas).
    mega_pass_size: int = resource_budget.MEGA_BASE_PASS_SIZE
    # Otro paso de IA estuvo en la GPU mientras este corría: si se queda sin memoria, vale reintentarlo a solas.
    has_gpu_neighbors: bool = False
    # Reintento a solas tras quedarse sin memoria de la GPU: es el único paso de IA en marcha mientras corre.
    is_exclusive: bool = False
    # Pico propio de VRAM y de RAM (MB) muestreado mientras corría.
    peak_vram_mb: int = 0
    peak_ram_mb: int = 0

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def step(self, step_id: str) -> StepProgress | None:
        return next((step for step in self.steps if step.id == step_id), None)

    @property
    def current_step(self) -> StepProgress | None:
        """El paso en curso; con dos a la vez (fetch baja video y audio juntos), el último que empezó."""
        running = [step for step in self.steps if step.status == StepStatus.RUNNING]
        return max(running, key=lambda step: step.started_at or 0.0) if running else None

    @property
    def failed_step(self) -> StepProgress | None:
        return next((step for step in self.steps if step.status == StepStatus.FAILED), None)

    def overall_fraction(self) -> float | None:
        """Promedio pesado por el plan: hechos y saltados cuentan entero, el que corre su fracción, y uno
        indeterminado cero. Sin plan no hay fracción, salvo un trabajo terminado bien."""
        if self.status == JobStatus.DONE:
            return 1.0
        total_weight = sum(step.weight for step in self.steps)
        if total_weight <= 0:
            return None
        done_weight = sum(step.weight * (step.fraction or 0.0) for step in self.steps)
        return done_weight / total_weight

    def elapsed(self, now: float) -> float | None:
        if self.started_at is None:
            return None
        return (self.finished_at if self.finished_at is not None else now) - self.started_at

    def remaining(self, now: float) -> float | None:
        """Medido, nunca estimado de antemano: con solo el último paso por delante vale el restante que informa el
        CLI; si quedan más, la pendiente de la barra general en la ventana de THROUGHPUT_WINDOW_SECONDS."""
        if self.status != JobStatus.RUNNING:
            return None
        has_pending = any(step.status == StepStatus.PENDING for step in self.steps)
        current = self.current_step
        if not has_pending and current is not None:
            return current.remaining_at(now)
        return self.throughput.remaining(now)


def elapsed_of(jobs: list[Job], is_active: bool, now: float) -> float | None:
    """Del primer arranque al último fin de `jobs` (hasta `now` mientras siga activo); None si ninguno arrancó."""
    starts = [job.started_at for job in jobs if job.started_at is not None]
    if not starts:
        return None
    ends = [job.finished_at for job in jobs if job.finished_at is not None]
    end = now if is_active or not ends else max(ends)
    return end - min(starts)


@dataclass
class JobGroup:
    """Varios pasos de una misma obra encolados juntos ("correr lo que falta"): una barra general entre todos."""

    id: int
    label: str
    work_root: Path
    jobs: list[Job] = field(default_factory=list)
    throughput: ThroughputWindow = field(default_factory=ThroughputWindow, repr=False)

    @property
    def status(self) -> JobStatus:
        statuses = {job.status for job in self.jobs}
        if JobStatus.RUNNING in statuses:
            return JobStatus.RUNNING
        if JobStatus.QUEUED in statuses:
            return JobStatus.QUEUED
        for status in (JobStatus.FAILED, JobStatus.CANCELLED):
            if status in statuses:
                return status
        return JobStatus.DONE

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def overall_fraction(self) -> float:
        weights = [STAGES_BY_ID[job.stage].weight if job.stage in STAGES_BY_ID else 1.0 for job in self.jobs]
        total = sum(weights) or 1.0
        return sum(weight * (job.overall_fraction() or 0.0) for weight, job in zip(weights, self.jobs, strict=False)) / total

    def elapsed(self, now: float) -> float | None:
        return elapsed_of(self.jobs, self.is_active, now)

    def remaining(self, now: float) -> float | None:
        if self.status != JobStatus.RUNNING:
            return None
        unfinished = [job for job in self.jobs if job.is_active]
        if len(unfinished) == 1:
            return unfinished[0].remaining(now)
        return self.throughput.remaining(now)


def apply_event(job: Job, event: dict, now: float) -> None:
    """Aplica un evento del protocolo al modelo del trabajo. Un paso que no estaba en el plan se agrega al final."""
    kind = event["event"]
    if kind == "plan":
        job.steps = [StepProgress(str(step["id"]), float(step.get("weight", 1.0)), str(step.get("group", "")))
                     for step in event["steps"]]
        return
    if kind == "ready":
        if event["milestone"] not in job.milestones:
            job.milestones.append(event["milestone"])
        return
    step = job.step(event["step"])
    if step is None:
        step = StepProgress(event["step"])
        job.steps.append(step)
    if kind == "device":
        step.device = str(event["device"])
        return
    if kind == "subject":
        step.subject = {key: value for key, value in event.items() if key not in ("event", "step")}
        return
    if kind == "start":
        step.status, step.started_at, step.finished_at = StepStatus.RUNNING, now, None
        step.done = step.total = step.rate = step.remaining = None
        step.error = NO_ERROR
    elif kind == "progress":
        if step.status == StepStatus.PENDING:
            step.status, step.started_at = StepStatus.RUNNING, now
        step.done, step.total, step.unit = float(event["done"]), event.get("total"), str(event["unit"])
        step.rate, step.remaining, step.reported_at = event.get("rate"), event.get("remaining"), now
    elif kind in ("done", "skip"):
        step.status = StepStatus.DONE if kind == "done" else StepStatus.SKIPPED
        step.finished_at = now
        if step.started_at is None:
            step.started_at = now
        if kind == "done" and step.total is not None:
            step.done = step.total
    elif kind == "fail":
        step.status, step.finished_at = StepStatus.FAILED, now
        step.error = ErrorInfo.from_payload(event.get("error"))
        if step.started_at is None:
            step.started_at = now
    job.throughput.add(now, job.overall_fraction())


def settle_steps(job: Job, now: float) -> None:
    """Al terminar el proceso, los pasos que quedaron corriendo. Si el trabajo salió bien, terminaron; si se canceló,
    se cancelan. Si falló, un paso que ya avisó su propia falla es la causa y los que corrían a su lado quedan
    cancelados (sin error propio, no se pueden mostrar en rojo); si ninguno avisó (el proceso murió), el primero que
    corría falla con el error del trabajo y el resto se cancela."""
    has_reported_failure = job.failed_step is not None
    for step in job.steps:
        if step.status != StepStatus.RUNNING:
            continue
        if job.status == JobStatus.DONE:
            step.status = StepStatus.DONE
        elif job.status == JobStatus.FAILED and not has_reported_failure:
            step.status, step.error = StepStatus.FAILED, job.error
            has_reported_failure = True
        else:
            step.status = StepStatus.CANCELLED
        step.finished_at = now


def dependent_stages(stage: str) -> set[str]:
    """Pasos que necesitan (directa o indirectamente, por `requires` o `requires_any`) a `stage`: si `stage` falla,
    la partitura no tiene de dónde sacar las notas y no debe correr."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {other.id for other in STAGES_BY_ID.values()
                    if {*other.requires, *other.requires_any} & frontier and other.id not in found}
        found |= frontier
    return found


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


@dataclass(frozen=True)
class JobRequest:
    label: str
    arguments: list[str]
    stage: str = ""
    before_start: Callable[[Job], None] | None = None
    work_title: str = ""


def jobs_conflict(earlier: Job, later: Job) -> bool:
    """Si `later` debe esperar a `earlier` (misma obra, `earlier` activo y antes en la cola): mismo paso, o uno
    necesita al otro. Excepción: lo que solo necesita el audio no espera al fetch una vez que este avisó que el
    audio está listo (hito "audio"), porque corre sobre audio.wav y no necesita nada del resto de la importación."""
    if earlier.stage == later.stage:
        return True
    later_stage = find_stage(later.stage)
    if later_stage is not None and earlier.stage in prerequisite_stages(later.stage):
        is_audio_only = later_stage.needs_only_audio and earlier.stage == "fetch"
        return not (is_audio_only and AUDIO_MILESTONE in earlier.milestones)
    return later.stage in prerequisite_stages(earlier.stage)


class JobQueue(QObject):
    """Ejecuta los trabajos en orden de llegada, varios a la vez según el recurso que usa cada paso.

    Reglas (docs/app.md): arranca los pasos que entran en el presupuesto de recursos (zapada.runtime.resource_budget; en
    manual, cupos fijos de IA y de CPU); un paso espera a los activos de su misma obra que son el mismo paso o sus prerrequisitos (ver `jobs_conflict`). Los
    trabajos sin obra corren de a uno. `job_changed` se emite a lo sumo una vez por lectura del proceso aunque
    lleguen varios eventos juntos; `job_milestone` avisa un hito del protocolo (el audio listo de un fetch).
    """

    job_added = Signal(object)
    job_changed = Signal(object)
    job_finished = Signal(object)
    job_milestone = Signal(object, str)
    jobs_removed = Signal(list)
    log_appended = Signal(object, str)

    def __init__(self, parent: QObject | None = None, clock: Callable[[], float] = time.monotonic,
                 device_preference: Callable[[], str] = lambda: device.AUTO,
                 has_gpu: Callable[[], bool] = device.has_gpu_driver,
                 parallel_setting: Callable[[], resource_budget.ParallelSetting] = lambda: resource_budget.MANUAL_DEFAULT,
                 read_machine: Callable[[], resource_budget.Machine] = resource_budget.read_machine,
                 read_step_usage: Callable[[int], tuple[int, int]] = resource_budget.read_step_usage,
                 record_peak: Callable[..., None] = observed_costs.record_observed_peak) -> None:
        super().__init__(parent)
        self.read_step_usage = read_step_usage
        self.record_peak = record_peak
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(USAGE_SAMPLE_MILLISECONDS)
        self._usage_timer.timeout.connect(self._sample_usage)
        self.clock = clock
        self.parallel_setting = parallel_setting
        self.read_machine = read_machine
        self.device_preference = lambda: device.merge_preference(device_preference())
        self.has_gpu = has_gpu
        self.jobs: list[Job] = []
        self.groups: dict[int, JobGroup] = {}
        self._job_ids = itertools.count(1)
        self._group_ids = itertools.count(1)
        self._processes: dict[int, QProcess] = {}
        self._pending_text: dict[int, str] = {}
        self._is_scheduling = False
        # La obra abierta pasa primero entre lo que espera en la cola (COMP-22); lo que ya corre no se interrumpe.
        self.priority_root: Path | None = None

    def set_priority_root(self, root: Path | None) -> None:
        if root != self.priority_root:
            self.priority_root = root
            self._schedule()

    def enqueue(self, label: str, arguments: list[str], work_root: Path | None = None, stage: str = "",
                before_start: Callable[[Job], None] | None = None, work_title: str = "") -> Job:
        job = self._add(JobRequest(label, arguments, stage, before_start, work_title), work_root, None)
        self.job_added.emit(job)
        self._schedule()
        return job

    def enqueue_group(self, label: str, work_root: Path, requests: list[JobRequest]) -> JobGroup:
        """job_added sale recién con el grupo completo, así quien lo escucha ya ve todos sus trabajos."""
        group = JobGroup(next(self._group_ids), label, work_root)
        self.groups[group.id] = group
        group.jobs = [self._add(request, work_root, group.id) for request in requests]
        for job in group.jobs:
            self.job_added.emit(job)
        self._schedule()
        return group

    def _add(self, request: JobRequest, work_root: Path | None, group_id: int | None) -> Job:
        job = Job(next(self._job_ids), request.label, list(request.arguments), work_root, request.stage or
                  (request.arguments[0] if request.arguments else ""), group_id, request.before_start,
                  request.work_title)
        self.jobs.append(job)
        return job

    def group_of(self, job: Job) -> JobGroup | None:
        return None if job.group_id is None else self.groups.get(job.group_id)

    def has_active_jobs(self, work_root: Path | None = None) -> bool:
        return any(job.is_active and (work_root is None or job.work_root == work_root) for job in self.jobs)

    def active_job(self, work_root: Path, stage: str) -> Job | None:
        return next((job for job in self.jobs if job.is_active and job.work_root == work_root
                     and job.stage == stage), None)

    def last_job(self, work_root: Path, stage: str) -> Job | None:
        return next((job for job in reversed(self.jobs) if job.work_root == work_root and job.stage == stage), None)

    def enqueue_track_transcription(self, work_root: Path, track: str, instrument_id: str, part_name: str,
                                    work_title: str = "", engine: str | None = None,
                                    instrument_choice: str = CHOICE_USER) -> Job:
        """Encola la transcripción de una pista (TRN-06, menú Parte) con la ficha elegida y, si se pide, otro motor
        que el recomendado (el Motor del visor); antes de arrancar copia a backups/ las notas que va a reemplazar.
        `part_name` es el nombre de la parte que ve el usuario."""
        label = translate("Jobs", "Transcribe the part: {part}").format(part=part_name)
        arguments = track_arguments(work_root, track, instrument_id, engine, instrument_choice)
        replaced = requested_engine(arguments)
        return self.enqueue(label, arguments, work_root, TRACK_TRANSCRIPTION_STAGE,
                            lambda _job: backup_track_outputs(WorkPaths(work_root), track, engine=replaced),
                            work_title)

    def active_track_job(self, work_root: Path, track: str) -> Job | None:
        """El trabajo en cola o corriendo que transcribe esa pista de la obra, si hay."""
        return next((job for job in self.jobs if job.is_active and job.work_root == work_root
                     and job.stage == TRACK_TRANSCRIPTION_STAGE and track_argument(job.arguments) == track), None)

    def last_track_job(self, work_root: Path, track: str) -> Job | None:
        """El último trabajo de la sesión que transcribió (o transcribe) esa pista de la obra, termine como termine."""
        return next((job for job in reversed(self.jobs) if job.work_root == work_root
                     and job.stage == TRACK_TRANSCRIPTION_STAGE and track_argument(job.arguments) == track), None)

    def active_stages(self, work_root: Path) -> set[str]:
        return {job.stage for job in self.jobs if job.is_active and job.work_root == work_root}

    def running_jobs(self) -> list[Job]:
        return [job for job in self.jobs if job.status == JobStatus.RUNNING]

    def cancel(self, job: Job) -> None:
        if job.status == JobStatus.QUEUED:
            job.status = JobStatus.CANCELLED
            job.finished_at, job.finished_wall = self.clock(), datetime.now()
            self.job_changed.emit(job)
            self.job_finished.emit(job)
        elif job.status == JobStatus.RUNNING and job.id in self._processes:
            job.status = JobStatus.CANCELLED
            self._processes[job.id].terminate()

    def cancel_all(self) -> None:
        for job in list(self.jobs):
            self.cancel(job)

    def _resource_of(self, job: Job) -> Resource:
        """El recurso del paso; en transcribe-track depende del motor de la ficha (track_notes.ENGINE_RESOURCES)."""
        if job.stage == TRACK_TRANSCRIPTION_STAGE:
            return transcription_resource(job.arguments)
        stage = STAGES_BY_ID.get(job.stage)
        return stage.resource if stage is not None else Resource.CPU

    def _is_cpu_transcription(self, job: Job, preference: str) -> bool:
        """Un paso de IA (el del recurso GPU) que va a correr en CPU: sin GPU o con "solo CPU"."""
        return self._resource_of(job) == Resource.GPU and device.resolves_to_cpu(preference, self.has_gpu())

    def _cost_of(self, job: Job) -> tuple[resource_budget.StepCost, bool]:
        """Lo que pide el paso a la máquina y si es de IA (el recurso GPU de la cola)."""
        is_gpu_resource = self._resource_of(job) == Resource.GPU
        is_on_cpu = self._is_cpu_transcription(job, self.device_preference())
        return resource_budget.step_cost(job.stage, is_gpu_resource, is_on_cpu, job.mega_pass_size), is_gpu_resource

    def _is_gpu_job(self, job: Job) -> bool:
        return self._resource_of(job) == Resource.GPU

    def _is_held_for_exclusive(self, job: Job, running: list[Job]) -> bool:
        """Un reintento a solas espera a que no quede otro paso de IA en marcha, y mientras corre nadie más de IA
        arranca; los pasos de IA que vienen después en la cola esperan a que él termine, así nunca se queda sin turno."""
        if not self._is_gpu_job(job):
            return False
        gpu_running = [other for other in running if self._is_gpu_job(other)]
        if job.is_exclusive:
            return bool(gpu_running)
        position = self.jobs.index(job)
        return any(other.is_exclusive for other in gpu_running) or any(
            other.is_exclusive and other.status == JobStatus.QUEUED for other in self.jobs[:position])

    def _has_free_slot(self, job: Job, running: list[Job]) -> bool:
        if self._is_held_for_exclusive(job, running):
            return False
        cost, is_gpu_resource = self._cost_of(job)
        now = self.clock()
        steps = [resource_budget.RunningStep(*self._cost_of(other), now - (other.started_at or now))
                 for other in running]
        return resource_budget.has_room(cost, is_gpu_resource, steps, self.read_machine, self.parallel_setting(),
                                        any(other.is_cpu_transcription for other in running))

    def _track_parts(self) -> int:
        """Partes de CPU de transcribe-tracks a la vez según los núcleos y la RAM libres ahora."""
        base_ram_mb = resource_budget.step_cost(TRACKS_TRANSCRIPTION_STAGE, True, False).ram_mb
        return resource_budget.pick_track_parts(self.read_machine(), base_ram_mb)

    def reschedule(self) -> None:
        """Vuelve a mirar la cola (cambió el ajuste de trabajos en paralelo)."""
        self._schedule()

    def _is_blocked(self, job: Job) -> bool:
        """Espera a un trabajo activo anterior: los de una misma obra según `jobs_conflict`; los sin obra, siempre."""
        for earlier in self.jobs[:self.jobs.index(job)]:
            if not earlier.is_active:
                continue
            if job.work_root is None or earlier.work_root is None:
                return True
            if earlier.work_root == job.work_root and jobs_conflict(earlier, job):
                return True
        return False

    def _queue_order(self) -> list[Job]:
        """Orden de llegada, con los trabajos de la obra abierta primero (el orden entre los demás no cambia)."""
        if self.priority_root is None:
            return self.jobs
        return sorted(self.jobs, key=lambda job: job.work_root != self.priority_root)

    def _schedule(self) -> None:
        """Arranca, en orden de cola, todo lo que tenga lugar en su recurso y no espere a otro. Reentrante: un
        trabajo que falla al arrancar vuelve a llamar acá y el ciclo de afuera sigue."""
        if self._is_scheduling:
            return
        self._is_scheduling = True
        try:
            while True:
                running = self.running_jobs()
                job = next((queued for queued in self._queue_order() if queued.status == JobStatus.QUEUED
                            and self._has_free_slot(queued, running) and not self._is_blocked(queued)), None)
                if job is None:
                    return
                self._start(job)
        finally:
            self._is_scheduling = False

    def _start(self, job: Job) -> None:
        job.status = JobStatus.RUNNING
        job.started_at = self.clock()
        if job.before_start is not None:
            try:
                job.before_start(job)
            except OSError as error:
                logger.error("Trabajo %s: no se pudo preparar (%s): %s", job.id, job.label, error)
                job.error = ErrorInfo("backup-failed", detail=str(error))
                job.log += f"{job.error}\n"
                self._finish(job, JobStatus.FAILED, exit_code=None)
                return
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        preference = self.device_preference()
        environment.insert(device.DEVICE_ENV, preference)
        others = [other for other in self.running_jobs() if other is not job]
        if self._is_gpu_job(job):
            for other in others:
                if self._is_gpu_job(other):
                    job.has_gpu_neighbors = other.has_gpu_neighbors = True
        if not self.parallel_setting().is_automatic:
            environment.insert(resource_budget.MEGA_PASS_SIZE_ENV, str(resource_budget.MANUAL_MEGA_PASS_SIZE))
            environment.insert(resource_budget.TRACK_PARTS_ENV, str(resource_budget.MANUAL_TRACK_PARTS))
        elif job.stage == resource_budget.MEGA_STAGE:
            job.mega_pass_size = self._mega_pass_size(job, others)
            environment.insert(resource_budget.MEGA_PASS_SIZE_ENV, str(job.mega_pass_size))
        elif job.stage == TRACKS_TRANSCRIPTION_STAGE:
            environment.insert(resource_budget.TRACK_PARTS_ENV, str(self._track_parts()))
        job.is_cpu_transcription = self._is_cpu_transcription(job, preference)
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(partial(self._read_output, job))
        process.finished.connect(lambda exit_code, _status, job=job: self._on_finished(job, exit_code))
        process.errorOccurred.connect(lambda error, job=job: self._on_error(job, error))
        self._processes[job.id] = process
        self._pending_text[job.id] = ""
        self.job_changed.emit(job)
        logger.info("Trabajo %s: %s %s", job.id, RUN_COMMAND, job.arguments)
        process.start(RUN_COMMAND[0], [*RUN_COMMAND[1:], *job.arguments])
        self._usage_timer.start()

    def _mega_pass_size(self, job: Job, others: list[Job]) -> int:
        """Cabezas por pasada del Mega: las que caben en la VRAM que de verdad queda, descontando lo que reservaron
        los pasos recién arrancados. Un reintento tras quedarse sin memoria usa las 8 base, las más chicas."""
        if job.is_exclusive or self._is_cpu_transcription(job, self.device_preference()):
            return resource_budget.MEGA_BASE_PASS_SIZE
        now = self.clock()
        steps = [resource_budget.RunningStep(*self._cost_of(other), now - (other.started_at or now))
                 for other in others]
        return resource_budget.mega_pass_size_for_queue(self.read_machine(), steps)

    def _sample_usage(self) -> None:
        """Anota el mayor pico propio de VRAM y de RAM de cada paso de IA en la GPU mientras corre."""
        if not self.running_jobs():
            self._usage_timer.stop()
        for job in self.running_jobs():
            process = self._processes.get(job.id)
            if not self._is_gpu_job(job) or job.is_cpu_transcription or process is None or process.processId() == 0:
                continue
            vram_mb, ram_mb = self.read_step_usage(process.processId())
            job.peak_vram_mb, job.peak_ram_mb = max(job.peak_vram_mb, vram_mb), max(job.peak_ram_mb, ram_mb)

    def _learn_peak(self, job: Job) -> None:
        """Un paso de IA que terminó bien deja en la caché el pico real que mostró: la cola admite los próximos con el
        mayor entre la tabla y lo observado. El Mega se anota con las 8 cabezas base (las ranuras de más se suman aparte)."""
        if (job.stage not in resource_budget.GPU_STEP_COSTS or job.is_cpu_transcription or job.peak_vram_mb <= 0
                or job.work_root is None):
            return
        vram_mb = job.peak_vram_mb - (resource_budget.mega_extra_vram_mb(job.mega_pass_size)
                                      if job.stage == resource_budget.MEGA_STAGE else 0)
        try:
            self.record_peak(job.stage, vram_mb, job.peak_ram_mb, read_audio_seconds(WorkPaths(job.work_root)))
        except OSError as error:
            logger.warning("Trabajo %s: no se pudo guardar el pico observado de %s: %s", job.id, job.stage, error)

    def _read_output(self, job: Job) -> None:
        process = self._processes.get(job.id)
        if process is None:
            return
        text = bytes(process.readAllStandardOutput().data()).decode("utf-8", errors="replace")
        self._consume(job, text, is_final=False)

    def _consume(self, job: Job, text: str, is_final: bool) -> None:
        """Separa líneas completas (la última puede llegar partida), aplica los eventos y deja el resto en el log."""
        buffered = (self._pending_text.get(job.id, "") + text).replace("\r\n", "\n").replace("\r", "\n")
        lines = buffered.split("\n")
        self._pending_text[job.id] = "" if is_final else lines.pop()
        log_lines: list[str] = []
        now = self.clock()
        has_events = False
        milestones_before = len(job.milestones)
        for line in lines:
            try:
                event = parse_line(line)
            except ProtocolError as error:
                logger.warning("Trabajo %s: línea de progreso inválida (%s): %s", job.id, error, line[:120])
                event = None
            if event is None:
                log_lines.append(line)
                continue
            apply_event(job, event, now)
            has_events = True
        group = self.group_of(job)
        if has_events and group is not None:
            group.throughput.add(now, group.overall_fraction())
        log_text = "".join(line + "\n" for line in log_lines)
        if log_text.strip():
            job.log = (job.log + log_text)[-LOG_LIMIT_CHARACTERS:]
            self.log_appended.emit(job, log_text)
        if has_events or log_text.strip():
            self.job_changed.emit(job)
        for milestone in job.milestones[milestones_before:]:
            self.job_milestone.emit(job, milestone)
        if len(job.milestones) > milestones_before:
            self._schedule()

    def _on_error(self, job: Job, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and job.id in self._processes:
            job.error = ErrorInfo("start-failed", {"script": RUN_COMMAND[0]})
            job.log += f"\n{job.error}\n"
            logger.error("No se pudo iniciar el trabajo %s (%s)", job.id, RUN_COMMAND)
            self._finish(job, JobStatus.FAILED, exit_code=None)

    def _on_finished(self, job: Job, exit_code: int) -> None:
        if job.id not in self._processes:
            return
        self._read_output(job)
        self._consume(job, "", is_final=True)
        if job.status == JobStatus.CANCELLED:
            self._finish(job, JobStatus.CANCELLED, exit_code)
        elif exit_code == 0:
            self._learn_peak(job)
            self._finish(job, JobStatus.DONE, exit_code)
        else:
            logger.error("El trabajo %s (%s) terminó con código %s", job.id, job.label, exit_code)
            failed = job.failed_step
            job.error = failed.error if failed is not None and failed.error else ErrorInfo(detail=last_log_line(job.log))
            if exit_code == EXIT_GPU_MEMORY and not job.error.is_gpu_memory:
                job.error = ErrorInfo(GPU_OUT_OF_MEMORY, detail=job.error.detail)
            if job.error.is_gpu_memory and self._can_retry_alone(job):
                self._requeue_alone(job)
                return
            self._finish(job, JobStatus.FAILED, exit_code)

    def _can_retry_alone(self, job: Job) -> bool:
        """Un paso de IA que se quedó sin memoria de la GPU y compartió la placa con otro paso: la causa es la
        competencia, así que se reintenta una vez a solas. Si ya corrió a solas o nunca compartió, el error es real."""
        return self._is_gpu_job(job) and not job.is_cpu_transcription and job.has_gpu_neighbors and not job.is_exclusive

    def _requeue_alone(self, job: Job) -> None:
        """Vuelve el trabajo a la cola, sin falla a la vista, para correr cuando sea el único paso de IA en marcha."""
        logger.warning("Trabajo %s (%s): sin memoria de la GPU (%s); se reintenta a solas", job.id, job.label,
                       job.error)
        process = self._processes.pop(job.id, None)
        self._pending_text.pop(job.id, None)
        if process is not None:
            process.deleteLater()
        job.log += f"{job.error}\n"
        job.status, job.error, job.exit_code = JobStatus.QUEUED, NO_ERROR, None
        job.steps, job.started_at, job.throughput = [], None, ThroughputWindow()
        job.is_exclusive, job.mega_pass_size = True, resource_budget.MEGA_BASE_PASS_SIZE
        self.job_changed.emit(job)
        self._schedule()

    def _finish(self, job: Job, status: JobStatus, exit_code: int | None) -> None:
        now = self.clock()
        job.status, job.exit_code = status, exit_code
        job.finished_at, job.finished_wall = now, datetime.now()
        settle_steps(job, now)
        process = self._processes.pop(job.id, None)
        self._pending_text.pop(job.id, None)
        if process is not None:
            process.deleteLater()
        self.job_changed.emit(job)
        self.job_finished.emit(job)
        if status == JobStatus.FAILED:
            self._cancel_dependents(job)
        self._schedule()

    def _cancel_dependents(self, failed: Job) -> None:
        """En un grupo, lo que necesitaba el paso que falló no corre: queda cancelado con el motivo. Lo que solo
        necesitaba el audio sigue si el fetch ya había avisado que estaba listo."""
        group = self.group_of(failed)
        if group is None:
            return
        dependents = dependent_stages(failed.stage)
        for job in group.jobs:
            if job.status != JobStatus.QUEUED or job.stage not in dependents:
                continue
            stage = STAGES_BY_ID.get(job.stage)
            if stage is not None and stage.needs_only_audio and AUDIO_MILESTONE in failed.milestones:
                continue
            job.error = ErrorInfo("step-not-run")
            self.cancel(job)


def read_audio_seconds(paths: WorkPaths) -> float:
    """Duración del audio de la obra en segundos; 0 si no se puede leer (el pico se anota igual, sin duración)."""
    try:
        return float(soundfile.info(str(paths.audio_file)).duration)
    except (OSError, RuntimeError) as error:
        logger.warning("No se pudo leer la duración de %s: %s", paths.audio_file, error)
        return 0.0


def last_log_line(log: str) -> str:
    """La última línea con texto del log: suele ser el error del programa."""
    return next((line.strip() for line in reversed(log.splitlines()) if line.strip()), "")
