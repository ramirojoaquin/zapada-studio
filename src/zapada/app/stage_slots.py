"""Los lugares del escenario (VIS-03, VIS-04, VIS-05, VIS-07): qué visor y qué parte muestra cada uno, los menús
Visor y Parte, dividir, cerrar, "Volver a mi parte" y la transcripción a pedido de una parte.

Esta clase decide; el escenario (`stage.Stage`) muestra y la vista de obra pone las notas en cada visor (escucha
`slots_changed`) y guarda la vista por obra.
"""
from __future__ import annotations

import inspect
import logging
import weakref
from collections.abc import Callable
from typing import TypeVar
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtWidgets import QWidget

from zapada.app.error_messages import exception_text
from zapada.app.jobs import Job, JobQueue, JobStatus
from zapada.app.lane_transcription import LaneNotes, LaneTranscription, read_lane_transcription
from zapada.app.live_text import on_language_change
from zapada.app.notes_button import NotesStatus, TrackTranscription
from zapada.app.stage import PIANO_PARTS, Stage
from zapada.app.view_state import MAX_STAGE_SLOTS, StageSlot
from zapada.app.viewer_catalog import (
    PIANO_VIEWER, is_main_part, native_viewer, resolve_part, split_viewer, user_track, viewer_block_reason,
    viewer_choices,
)
from zapada.app.viewer_menus import (
    PartMenu, PartRowState, StagePartChoice, ViewerMenu, part_icon, part_name, viewer_icon, viewer_label,
)
from zapada.errors import CodedError, ErrorInfo
from zapada.parts import Part, available_parts, mix_part
from zapada.pipeline import TRACK_TRANSCRIPTION_STAGE, TRACKS_TRANSCRIPTION_STAGE
from zapada.work import WorkPaths

T = TypeVar("T")

logger = logging.getLogger(__name__)


def weak_callable(function: Callable[[], T], default: T) -> Callable[[], T]:
    """Llama a `function` sin retener a su dueño si es un método ligado; con el dueño ya liberado devuelve `default`."""
    if not inspect.ismethod(function):
        return function
    reference = weakref.WeakMethod(function)

    def call() -> T:
        method = reference()
        return default if method is None else method()

    return call


class StageSlots(QObject):
    """Qué muestra cada lugar del escenario y lo que la persona pide desde el encabezado y las barras."""

    slots_changed = Signal()
    bars_refreshed = Signal()
    split_moved = Signal()
    stage_task_requested = Signal(str)
    message_posted = Signal(str)
    part_toggle_requested = Signal(str)

    def __init__(self, stage: Stage, queue: JobQueue, play_along_track: Callable[[], str | None],
                 work_title: Callable[[], str], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.stage = stage
        self.queue = queue
        # Métodos de la vista dueña: con referencia débil, para no cerrar un ciclo con ella (la vista cerrada se libera
        # en el acto, sin esperar al recolector de basura).
        self.play_along_track = weak_callable(play_along_track, None)
        self.work_title = weak_callable(work_title, "")
        self.work_root: Path | None = None
        self.parts: list[Part] = []
        # La parte abierta desde la multipista (MTK-05): el visor de arriba lleva la ruta "Todas las partes › Parte".
        self.open_part_track = ""
        self.part_menu = PartMenu(stage)
        self.viewer_menu = ViewerMenu(stage)
        self._menu_viewer: str | None = None
        self.part_menu.part_chosen.connect(lambda track: self.choose_part(self._menu_viewer, track))
        self.part_menu.transcribe_requested.connect(self.transcribe)
        self.viewer_menu.viewer_chosen.connect(lambda viewer: self.choose_viewer(viewer, self._menu_viewer))
        self.viewer_menu.part_toggled.connect(self.part_toggle_requested)
        stage.viewer_restore_requested.connect(lambda: self.show_viewer_menu(anchor=stage.viewer_restore_button))
        stage.part_menu_requested.connect(self.show_part_menu)
        stage.viewer_menu_requested.connect(self.show_viewer_menu)
        stage.back_to_my_part_requested.connect(self.back_to_my_part)
        stage.split_requested.connect(self.toggle_split)
        stage.viewer_close_requested.connect(self.close_viewer)
        stage.split_moved.connect(self.split_moved)
        queue.job_added.connect(self._on_queue_changed)
        queue.job_finished.connect(self._on_queue_changed)
        on_language_change(stage, self.refresh_bars)

    @property
    def slots(self) -> tuple[StageSlot, ...]:
        return self.stage.slots

    def open_work(self, root: Path, slots: tuple[StageSlot, ...]) -> None:
        self.work_root = Path(root)
        self.refresh_parts()
        self.stage.set_slots(slots)
        self.refresh_bars()

    def refresh_parts(self) -> None:
        """Vuelve a leer las partes de la obra (al abrirla y cuando termina un trabajo que les cambia las notas)."""
        if self.work_root is None:
            self.parts = []
            return
        try:
            self.parts = available_parts(self.work_root)
        except CodedError as error:
            logger.error("No se pudieron leer las partes de %s: %s", self.work_root, error)
            self.message_posted.emit(self.tr("Could not read the parts of this work: {error}").format(
                error=exception_text(error)))
            self.parts = [mix_part(WorkPaths(self.work_root))]

    def refresh_parts_with_new_notes(self) -> bool:
        """Vuelve a leer las partes si alguna sin notas ya tiene su archivo (transcribe-tracks termina parte por parte,
        antes de que acabe el trabajo entero). True si hubo cambio."""
        if self.work_root is None:
            return False
        paths = WorkPaths(self.work_root)
        if not any(not part.has_notes and paths.notes_file(part.notes_source).is_file() for part in self.parts):
            return False
        self.refresh_parts()
        return True

    def part_of(self, viewer: str) -> Part | None:
        """La parte que muestra el visor `viewer` (la del usuario si el visor no está en el escenario)."""
        slot = next((slot for slot in self.slots if slot.viewer == viewer), StageSlot(viewer))
        return resolve_part(self.parts, slot, self.play_along_track())

    def is_main(self, viewer: str) -> bool:
        return is_main_part(self.part_of(viewer))

    def my_track(self) -> str:
        return user_track(self.parts, self.play_along_track())

    # Cambios de lugar.

    def set_slots(self, slots: tuple[StageSlot, ...] | list[StageSlot]) -> None:
        slots = tuple(slots)[:MAX_STAGE_SLOTS]
        if slots == self.slots:
            return
        self.stage.set_slots(slots)
        self.refresh_bars()
        self.slots_changed.emit()

    def _position_of(self, viewer: str | None) -> int:
        viewers = [slot.viewer for slot in self.slots]
        return viewers.index(viewer) if viewer in viewers else 0

    def choose_viewer(self, viewer: str, current: str | None = None) -> None:
        """El visor elegido en el menú Visor reemplaza al del lugar donde se abrió el menú (el de arriba desde el
        encabezado); sin visores en el escenario, ocupa el primero."""
        slots = list(self.slots)
        if not slots:
            self.set_slots([StageSlot(viewer)])
            return
        position = self._position_of(current)
        slots[position] = StageSlot(viewer, slots[position].part)
        self.set_slots(slots)

    def choose_part(self, viewer: str | None, track: str) -> None:
        """La parte elegida en el menú Parte; si el visor no sirve para ella (la batería en el piano), pasa a su
        visor nativo. Elegir la parte propia la deja como "mi parte" (sigue a Yo toco)."""
        part = next((part for part in self.parts if part.track == track), None)
        if part is None:
            return
        stored = "" if track == self.my_track() else track
        slots = list(self.slots) or [StageSlot(native_viewer(part.instrument))]
        position = self._position_of(viewer)
        target = slots[position].viewer
        if viewer_block_reason(target, part.instrument):
            native = native_viewer(part.instrument)
            if native not in [slot.viewer for index, slot in enumerate(slots) if index != position]:
                target = native
        slots[position] = StageSlot(target, stored)
        self.set_slots(slots)

    def back_to_my_part(self, viewer: str | None = None) -> None:
        slots = list(self.slots)
        if not slots:
            return
        position = self._position_of(viewer)
        slots[position] = StageSlot(slots[position].viewer)
        self.set_slots(slots)

    def toggle_split(self) -> None:
        """Dividir suma un segundo visor con la misma parte que el primero; con 2, cierra el de abajo."""
        slots = list(self.slots)
        if len(slots) >= MAX_STAGE_SLOTS:
            self.set_slots(slots[:1])
        elif slots:
            part = self.part_of(slots[0].viewer)
            instrument = part.instrument if part is not None else "piano"
            self.set_slots(slots + [StageSlot(split_viewer(self.slots, instrument), slots[0].part)])
        else:
            self.set_slots([StageSlot(split_viewer(()))])

    def close_viewer(self, viewer: str) -> None:
        self.set_slots([slot for slot in self.slots if slot.viewer != viewer])

    def show_viewer(self, viewer: str, part: str = "") -> None:
        """Pone un visor en el escenario: si ya está, no cambia nada; si hay lugar, lo suma abajo; si no, reemplaza
        al de abajo."""
        if viewer in self.stage.shown_viewers():
            return
        slots = list(self.slots)
        if len(slots) < MAX_STAGE_SLOTS:
            slots.append(StageSlot(viewer, part))
        else:
            slots[-1] = StageSlot(viewer, part)
        self.set_slots(slots)

    def toggle_viewer(self, viewer: str) -> None:
        if viewer in self.stage.shown_viewers():
            self.close_viewer(viewer)
        else:
            self.show_viewer(viewer)

    def open_part(self, track: str) -> bool:
        """Abre una parte de la multipista: arriba en su visor nativo y, si el escenario estaba dividido, abajo en el
        visor que suma Dividir, las 2 con esa parte, guardada siempre con su pista (no sigue a Yo toco). False si la obra no tiene esa parte."""
        part = next((part for part in self.parts if part.track == track), None)
        if part is None:
            return False
        slots = [StageSlot(native_viewer(part.instrument), track)]
        if len(self.slots) > 1:
            slots.append(StageSlot(split_viewer(tuple(slots), part.instrument), track))
        self.open_part_track = track
        self.set_slots(slots)
        self.refresh_bars()
        return True

    def close_part(self) -> None:
        self.open_part_track = ""
        self.refresh_bars()

    def show_part_in_its_viewer(self, track: str) -> bool:
        """"Abrir mis notas en su visor" (Yo toco, TRK-09): la parte arriba, en su visor nativo. False si la obra no
        tiene esa parte."""
        part = next((part for part in self.parts if part.track == track), None)
        if part is None:
            return False
        viewer = native_viewer(part.instrument)
        stored = "" if track == self.my_track() else track
        others = [slot for slot in self.slots if slot.viewer != viewer]
        self.set_slots([StageSlot(viewer, stored), *others][:MAX_STAGE_SLOTS])
        return True

    # Menús.

    def _anchor_point(self, anchor: QWidget | None, viewer: str | None) -> QPoint:
        if anchor is None and viewer in self.stage.panes and self.stage.panes[viewer].isVisible():
            anchor = self.stage.panes[viewer].bar.viewer_button
        if anchor is None:
            return self.stage.mapToGlobal(QPoint(self.stage.width() // 2, 0))
        return anchor.mapToGlobal(QPoint(0, anchor.height()))

    def show_viewer_menu(self, viewer: str | None = None, anchor: QWidget | None = None) -> None:
        """El menú Visor del lugar de `viewer` (el de arriba si es None)."""
        self._menu_viewer = viewer if viewer is not None else (self.slots[0].viewer if self.slots else None)
        part = self.part_of(self._menu_viewer) if self._menu_viewer else resolve_part(
            self.parts, StageSlot(""), self.play_along_track())
        others = tuple(slot.viewer for slot in self.slots if slot.viewer != self._menu_viewer)
        self.viewer_menu.set_choices(viewer_choices(part.instrument if part else "piano", others), self._menu_viewer,
                                    self._stage_part_choices())
        self.viewer_menu.popup(self._anchor_point(anchor, self._menu_viewer))

    def _stage_part_choices(self) -> tuple[StagePartChoice, ...]:
        """Las partes del escenario que el menú Visor deja mostrar u ocultar: el video y, si el visor de piano es el del
        menú, su teclado y sus notas."""
        parts = ["video", *(PIANO_PARTS if self._menu_viewer == PIANO_VIEWER else ())]
        return tuple(StagePartChoice(part, self.stage.visible_parts[part]) for part in parts)

    def part_rows(self, viewer: str | None) -> list[PartRowState]:
        current = self.part_of(viewer) if viewer else None
        return [PartRowState(part, current is not None and part.track == current.track,
                             self._is_transcribing(part)) for part in self.parts]

    def show_part_menu(self, viewer: str | None = None, anchor: QWidget | None = None) -> None:
        self._menu_viewer = viewer if viewer is not None else (self.slots[0].viewer if self.slots else None)
        self.part_menu.set_rows(self.part_rows(self._menu_viewer))
        if anchor is None and self._menu_viewer in self.stage.panes:
            anchor = self.stage.panes[self._menu_viewer].bar.part_button
            anchor = anchor if anchor.isVisible() else None
        self.part_menu.popup(self._anchor_point(anchor, self._menu_viewer))

    def _is_transcribing(self, part: Part) -> bool:
        if self.work_root is None:
            return False
        if part.stage == TRACK_TRANSCRIPTION_STAGE:
            is_own_job_active = self.queue.active_track_job(self.work_root, part.track) is not None
        else:
            is_own_job_active = self.queue.active_job(self.work_root, part.stage) is not None
        return is_own_job_active or self.lane_transcription(part).state in (LaneNotes.QUEUED, LaneNotes.RUNNING)

    def lane_transcription(self, part: Part) -> LaneTranscription:
        """El estado de las notas de la parte según su trabajo propio y el transcribe-tracks de la obra."""
        tracks_job = None if self.work_root is None else self.queue.last_job(self.work_root,
                                                                             TRACKS_TRANSCRIPTION_STAGE)
        return read_lane_transcription(part, self.last_job(part), tracks_job)

    def transcriptions(self) -> dict[str, TrackTranscription]:
        """El estado del botón de notas de cada parte en el panel Pistas (TRN-06): con notas, transcribiendo con su
        avance, el error del último intento, transcribible, o por qué no."""
        states = {}
        for part in self.parts:
            job = self.last_job(part)
            if job is not None and job.is_active:
                states[part.track] = TrackTranscription(NotesStatus.TRANSCRIBING, job.overall_fraction()
                                                        if job.status == JobStatus.RUNNING else None)
            elif part.has_notes:
                states[part.track] = TrackTranscription(NotesStatus.HAS_NOTES)
            elif not part.can_transcribe:
                states[part.track] = TrackTranscription(NotesStatus.BLOCKED, error=ErrorInfo(
                    part.reason, {"track": part_name(part)}))
            elif job is not None and job.status == JobStatus.FAILED:
                states[part.track] = TrackTranscription(NotesStatus.FAILED, error=job.error)
            else:
                states[part.track] = TrackTranscription(NotesStatus.CAN_TRANSCRIBE)
        return states

    def last_job(self, part: Part) -> Job | None:
        if self.work_root is None:
            return None
        if part.stage == TRACK_TRANSCRIPTION_STAGE:
            return self.queue.last_track_job(self.work_root, part.track)
        return self.queue.last_job(self.work_root, part.stage)

    def _on_queue_changed(self, job) -> None:
        if self.work_root is not None and job.work_root == self.work_root and self.part_menu.isVisible():
            self.part_menu.set_rows(self.part_rows(self._menu_viewer))

    def transcribe(self, track: str) -> None:
        """"Transcribe" del menú Parte: la pista separada encola transcribe-track con su instrumento (se ve en el
        panel de trabajos con su avance, su log y Cancelar); el piano y la mezcla corren su paso del pipeline."""
        part = next((part for part in self.parts if part.track == track), None)
        if part is None or self.work_root is None or not part.can_transcribe:
            return
        if self._is_transcribing(part):
            self.message_posted.emit(self.tr("{part} is already being transcribed: follow it in the Jobs panel").format(
                part=part_name(part)))
            return
        if part.stage == TRACK_TRANSCRIPTION_STAGE:
            self.queue.enqueue_track_transcription(self.work_root, track, part.instrument, part_name(part),
                                                   self.work_title(), instrument_choice=part.instrument_choice)
        else:
            self.stage_task_requested.emit(part.stage)
        self.message_posted.emit(self.tr("Transcribing {part}: follow it in the Jobs panel").format(
            part=part_name(part)))

    # Barras.

    def refresh_bars(self) -> None:
        """Parte, visor y "Volver a mi parte" en la barra de cada visor; después avisa (`bars_refreshed`) para que la
        vista rearme lo que depende de la parte de cada visor (Sensibilidad y Motor)."""
        for index, slot in enumerate(self.slots):
            bar = self.stage.panes[slot.viewer].bar
            part = resolve_part(self.parts, slot, self.play_along_track())
            if part is not None:
                bar.set_part(part_name(part), part_icon(part))
            bar.set_viewer(viewer_label(slot.viewer), viewer_icon(slot.viewer))
            is_crumbs = bool(self.open_part_track) and index == 0
            bar.set_crumbs(is_crumbs)
            bar.set_back_visible(bool(slot.part) and slot.part != self.my_track())
        self.bars_refreshed.emit()
