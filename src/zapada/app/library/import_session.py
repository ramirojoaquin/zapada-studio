"""Una importación de principio a fin: bajar o leer el video (fetch) y el pipeline que corre solo a continuación.

Es una TaskSession (task_session.py) con el fetch y los pasos que se encolan cuando este avisa que el audio está
listo o termina. Mientras los pasos no están encolados figuran pendientes en el diálogo.

Al terminar la detección de modo (IMP-04) la importación espera: si la detección es segura sigue sola a los
AUTO_CONTINUE_SECONDS con el modo detectado, salvo que el usuario pida seguir ya o cambiar el modo (la cuenta se
frena y espera su elección); si es dudosa pregunta y, mientras tanto, encola lo que sirve a los modos posibles
(pipeline.shared_steps). Desde el arranque la lista muestra los pasos que vienen después (`expected_stages`).
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.task_session import TaskSession
from zapada.errors import NO_ERROR, CodedError, ErrorInfo
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import CHOSEN_BY_USER, MODE_DETECT, ModeChoice, candidate_modes, read_mode
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

FETCH_STAGE = "fetch"
# Pasos cuyo resultado decide qué se encola a continuación (la detección elige el modo, la separación habilita al piano).
FOLLOW_UP_STAGES = ("detect-mode", "separate-stems")
# Con una detección segura la importación sigue sola pasado este tiempo, si nadie pidió otra cosa (IMP-04).
AUTO_CONTINUE_SECONDS = 10.0
# Cada cuánto se mira el reloj durante la cuenta: más fino que un segundo para que el número no salte de a dos.
COUNTDOWN_TICK_MILLISECONDS = 200


class ModeQuestion(Enum):
    """Qué espera la importación después de la detección: nada, el fin de la cuenta (segura), la respuesta a la
    pregunta (dudosa) o la elección del usuario que pidió cambiar el modo durante la cuenta."""

    NONE = "none"
    COUNTDOWN = "countdown"
    DOUBTFUL = "doubtful"
    CHOOSING = "choosing"


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool
    kind: MediaKind = MediaKind.VIDEO
    mode: str = MODE_DETECT
    is_video_wanted: bool = True
    is_lyrics_wanted: bool = True


class ImportSession(TaskSession):
    """`mode_question_raised` se emite cuando la detección termina y el usuario tiene que decidir (dudosa): el diálogo
    se muestra aunque estuviera cerrado. La cuenta usa el reloj de la cola (`queue.clock`), así las pruebas no esperan
    10 s reales."""

    mode_question_raised = Signal()

    def __init__(self, queue: JobQueue, runner: PipelineRunner, request: NewWorkRequest, title: str, root: Path,
                 fetch_job: Job, parent: QObject | None = None) -> None:
        super().__init__(queue, runner, lambda: translate("TaskProgress", "Importing work"), title, root,
                         [fetch_job], parent)
        self.request = request
        self.fetch_job = fetch_job
        self.pending_stages = pipeline.import_steps(request.kind, request.mode)
        self.awaiting_stages: set[str] = set()
        self.is_promotion_pending = False
        self.final_label = lambda: translate("TaskProgress", "Open work")
        self.expected_stages = self._announce_missing(pipeline.announced_steps(request.mode, request.is_lyrics_wanted)
                                                      if request.kind not in (MediaKind.MIDI, MediaKind.SCORE)
                                                      else [])
        self.detected_mode: ModeChoice | None = None
        self.mode_question = ModeQuestion.NONE
        self.continue_deadline = 0.0
        self._shown_seconds = 0
        self._highest_fraction = 0.0
        self._countdown = QTimer(self)
        self._countdown.setInterval(COUNTDOWN_TICK_MILLISECONDS)
        self._countdown.timeout.connect(self._on_countdown_tick)

    def update_work(self, root: Path, title: str) -> None:
        """Una importación sin nombre pasa a proyecto al terminar el fetch: la carpeta y el título cambian."""
        self.root, self.title = root, title
        self.changed.emit()

    def start_early_pipeline(self) -> None:
        """El fetch avisó que el audio está listo: los pasos que solo necesitan audio.wav se encolan ya, mientras
        el video sigue bajando (la detección de modo y la separación incluidas). El resto se encola al terminar el
        fetch (`start_pipeline`). Un modo elegido a mano se anota ya: lo guarda como pendiente hasta que exista obra.json."""
        self._record_requested_mode()
        self._enqueue_stages([stage for stage in self.pending_stages
                              if pipeline.STAGES_BY_ID[stage].needs_only_audio])

    def start_pipeline(self, root: Path | None = None) -> None:
        """Encola lo que falta del pipeline como un grupo, igual que "Correr lo que falta"."""
        if root is not None:
            self.root = root
        self._record_requested_mode()
        self._enqueue_stages(list(self.pending_stages))

    def _record_requested_mode(self) -> None:
        """Un modo elegido a mano se anota en obra.json antes de encolar; con "detectar" lo anota la detección."""
        if self.request.mode == MODE_DETECT or self.request.kind in (MediaKind.MIDI, MediaKind.SCORE):
            return
        try:
            pipeline.record_mode(WorkPaths(self.root), ModeChoice(self.request.mode, CHOSEN_BY_USER))
        except (OSError, CodedError) as error:
            logger.error("No se pudo guardar el modo de %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()

    def continue_after(self, job: Job) -> None:
        """Un trabajo de este import terminó: si fue la detección o la separación, encola lo que sigue según lo que
        salió (modo detectado, piano separado con sonido)."""
        if job.stage not in self.awaiting_stages or job.is_active:
            return
        self.awaiting_stages.discard(job.stage)
        if job.status != JobStatus.DONE:
            return
        paths = WorkPaths(self.root)
        if job.stage == "detect-mode":
            self._wait_for_mode(paths)
            return
        self.expected_stages = []
        self._enqueue_follow_up(pipeline.steps_after_separation(paths, self.request.is_lyrics_wanted))

    def _enqueue_follow_up(self, follow_up: list[str]) -> None:
        self.pending_stages.extend(stage for stage in follow_up if stage not in self.pending_stages)
        self._enqueue_stages(follow_up)

    def _wait_for_mode(self, paths: WorkPaths) -> None:
        """La detección terminó: espera la decisión del usuario; con un resultado dudoso encola ya lo que sirve a los
        modos posibles. Sin modo guardado (la detección lo escribe antes de terminar, así que no debería
        pasar) sigue el pipeline de una obra sin modo."""
        choice = read_mode(pipeline.read_stored_mode_document(paths))
        if choice is None:
            logger.error("La detección de %s terminó sin dejar el modo en obra.json", self.root)
            self._enqueue_follow_up(pipeline.steps_after_detection(""))
            return
        self.detected_mode = choice
        if choice.doubtful:
            self.mode_question = ModeQuestion.DOUBTFUL
            self._enqueue_stages([stage for stage in pipeline.shared_steps(candidate_modes(choice))
                                  if not self._has_stage(stage)])
            self.changed.emit()
            self.mode_question_raised.emit()
            return
        self.mode_question = ModeQuestion.COUNTDOWN
        self.continue_deadline = self.queue.clock() + AUTO_CONTINUE_SECONDS
        self._shown_seconds = self.seconds_until_continue
        self._countdown.start()
        self.changed.emit()

    def _has_stage(self, stage: str) -> bool:
        return stage in self.pending_stages or any(job.stage == stage for job in self.jobs)

    @property
    def seconds_until_continue(self) -> int:
        """Segundos enteros que faltan para seguir solo (redondeados hacia arriba: la cuenta muestra 10, 9... 1)."""
        return max(0, math.ceil(self.continue_deadline - self.queue.clock()))

    def _on_countdown_tick(self) -> None:
        if self.mode_question != ModeQuestion.COUNTDOWN or self.detected_mode is None:
            self._countdown.stop()
            return
        seconds = self.seconds_until_continue
        if seconds == 0:
            self._continue_with_mode(self.detected_mode.value)
        elif seconds != self._shown_seconds:
            self._shown_seconds = seconds
            self.changed.emit()

    def cancel(self) -> None:
        """Cancela la importación entera: los trabajos activos, lo que faltaba encolar y la espera del modo."""
        for job in [job for job in self.jobs if job.is_active]:
            self.queue.cancel(job)
        self._countdown.stop()
        self.mode_question = ModeQuestion.NONE
        self.pending_stages = []
        self.expected_stages = []
        self.awaiting_stages.clear()
        self.changed.emit()

    def request_mode_change(self) -> None:
        """"Cambiar el modo" durante la cuenta: la cuenta se frena y la importación espera la elección."""
        if self.mode_question != ModeQuestion.COUNTDOWN:
            return
        self._countdown.stop()
        self.mode_question = ModeQuestion.CHOOSING
        self.changed.emit()

    def accept_detected_mode(self) -> None:
        """"Seguir ya" (durante la cuenta) o "Seguir con el modo detectado": si era seguro sigue con la elección de la
        detección; si era dudoso, el modo provisorio pasa a ser una elección del usuario."""
        if self.detected_mode is None or not self.is_awaiting_mode:
            return
        if self.detected_mode.doubtful or self.mode_question == ModeQuestion.CHOOSING:
            self.choose_mode(self.detected_mode.value)
        else:
            self._continue_with_mode(self.detected_mode.value)

    def choose_mode(self, mode: str) -> None:
        """El usuario eligió el modo (cambio del modo detectado o respuesta a la duda): se guarda como suyo y la
        importación sigue con ese modo. Si no se puede guardar, sigue esperando y muestra el error."""
        if not self.is_awaiting_mode:
            return
        try:
            pipeline.record_mode(WorkPaths(self.root), ModeChoice(mode, CHOSEN_BY_USER))
        except (OSError, CodedError) as error:
            logger.error("No se pudo guardar el modo elegido de %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self._continue_with_mode(mode)

    def _continue_with_mode(self, mode: str) -> None:
        self._countdown.stop()
        self.mode_question = ModeQuestion.NONE
        self.error = NO_ERROR
        self.expected_stages = self._announce_missing(pipeline.announced_steps(mode, self.request.is_lyrics_wanted))
        follow_up = [stage for stage in pipeline.steps_after_detection(mode) if not self._has_stage(stage)]
        self._enqueue_follow_up(follow_up)
        self.changed.emit()

    def _announce_missing(self, stages: list[str]) -> list[str]:
        """Los pasos anunciados que todavía no están encolados ni pendientes."""
        return [stage for stage in stages if not self._has_stage(stage)]

    @property
    def is_awaiting_mode(self) -> bool:
        return self.mode_question != ModeQuestion.NONE

    @property
    def needs_user_decision(self) -> bool:
        """El usuario tiene que decidir el modo (dudosa) o ya pidió cambiarlo: la cuenta no sigue sola."""
        return self.mode_question in (ModeQuestion.DOUBTFUL, ModeQuestion.CHOOSING)

    def overall_fraction(self) -> float:
        """La barra global no retrocede: al decidir el modo los pasos anunciados se reemplazan por los reales y el
        total cambia."""
        self._highest_fraction = max(self._highest_fraction, super().overall_fraction())
        return self._highest_fraction

    @property
    def has_follow_up(self) -> bool:
        return bool(self.awaiting_stages) or self.is_awaiting_mode

    @property
    def is_active(self) -> bool:
        """Mientras espera la decisión del modo, la importación sigue en curso aunque no corra ningún trabajo."""
        return super().is_active or self.is_awaiting_mode

    def _enqueue_stages(self, stages: list[str]) -> None:
        if not stages:
            return
        try:
            group = self.runner.run_full_pipeline(self.root, stages, self.title)
        except (OSError, ValueError, CodedError) as error:
            logger.error("No se pudo encolar el pipeline de %s: %s", self.root, error)
            self.error = ErrorInfo.from_exception(error)
            self.changed.emit()
            return
        self.error = NO_ERROR
        self.jobs.extend(group.jobs)
        self.awaiting_stages.update(stage for stage in stages if stage in FOLLOW_UP_STAGES)
        self.pending_stages = [stage for stage in self.pending_stages if stage not in stages]
        self.expected_stages = [stage for stage in self.expected_stages if stage not in stages]
        self.changed.emit()

    def _replace(self, stale: list[Job], fresh: list[Job]) -> None:
        """Un reintento de la detección o de la separación vuelve a esperar su resultado para encolar lo que sigue."""
        super()._replace(stale, fresh)
        self.awaiting_stages.update(job.stage for job in fresh if job.stage in FOLLOW_UP_STAGES)

    def retry(self, job: Job | None) -> None:
        """Reintenta el fetch, o el paso que falló del pipeline junto con lo que dependía de él y no corrió."""
        if job is None:
            if self.pending_stages:
                self.start_pipeline(self.root)
            return
        if job.stage == FETCH_STAGE:
            fresh = self.queue.enqueue(job.label, job.arguments, job.work_root, FETCH_STAGE,
                                       work_title=job.work_title)
            self.fetch_job = fresh
            self._replace([job], [fresh])
            return
        super().retry(job)

    @property
    def is_fetch_done(self) -> bool:
        return self.fetch_job.status == JobStatus.DONE

    @property
    def is_blocked(self) -> bool:
        """El fetch falló o se canceló: el pipeline no va a encolarse."""
        return self.fetch_job.status in (JobStatus.FAILED, JobStatus.CANCELLED)

    @property
    def can_finish(self) -> bool:
        """Mientras la obra espera pasar a proyecto (su carpeta todavía se va a mover) no se puede abrir."""
        return self.is_fetch_done and not self.is_promotion_pending
