"""Sensibilidad y Motor de las notas de una parte, en la barra de cada visor que muestra una parte
transcripta por pista.

`NoteChoiceOptions` es la fila de controles (deslizador, combo de motor y, en una obra de antes, el aviso con su
botón); `NoteChoiceController` decide qué muestra cada fila y hace lo que pide la persona: el deslizador mueve las
notas en vivo mientras se arrastra (sin tocar el disco) y al soltarlo reescribe las notas activas de la pista; un
motor ya transcripto se activa en el acto y uno nuevo se transcribe por la cola de trabajos (docs/app.md,
"Sensibilidad y motor de una parte")."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QWidget

from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import JobQueue
from zapada.app.tasks.step_labels import ENGINE_NAMES
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, FittedComboBox
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.viewer_catalog import find_instrument, is_main_part
from zapada.app.viewers.viewer_menus import part_name
from zapada.errors import CodedError
from zapada.transcription.note_choices import (
    DEFAULT_SENSITIVITY,
    MAX_LEVEL,
    MIN_LEVEL,
    NoteCandidates,
    apply_note_choice,
    choose_notes,
    clamp_sensitivity,
    has_candidates,
    read_track_candidates,
)
from zapada.transcription.track_notes import (
    available_engines,
    candidates_file,
    read_tracks_manifest,
    transcription_engine,
)
from zapada.works.parts import Part
from zapada.works.pipeline import TRACK_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# El visor sigue al deslizador a lo sumo cada tanto mientras se arrastra: los valores intermedios se juntan.
PREVIEW_INTERVAL_MS = 30


@dataclass(frozen=True)
class EngineOption:
    engine: str
    is_transcribed: bool
    is_recommended: bool


@dataclass(frozen=True)
class NoteChoiceState:
    """Lo que muestran los controles para una parte: sus motores, el activo, la sensibilidad y si se puede ajustar
    (las obras de antes de la sensibilidad y el motor por pista no guardaron candidatos)."""

    track: str
    notes_source: str
    engines: tuple[EngineOption, ...]
    engine: str
    sensitivity: int
    is_adjustable: bool
    is_transcribing: bool


def read_note_choice_state(paths: WorkPaths, part: Part | None, is_transcribing: bool) -> NoteChoiceState | None:
    """El estado de los controles para la parte de un visor; None si no llevan controles (el piano o la mezcla, la
    batería, una parte sin notas o sin motores)."""
    if part is None or is_main_part(part) or not part.has_notes or part.stage != TRACK_TRANSCRIPTION_STAGE:
        return None
    instrument = find_instrument(part.instrument)
    engines = available_engines(instrument) if instrument is not None else []
    if not engines:
        return None
    entry = read_tracks_manifest(paths)["tracks"].get(part.track)
    if not isinstance(entry, dict):
        return None
    is_same_instrument = entry.get("instrument") == part.instrument
    is_adjustable = has_candidates(entry) and is_same_instrument and entry.get("engine") in entry["candidates"]
    transcribed = set(entry["candidates"]) if is_adjustable else set()
    recommended = entry.get("recommended_engine") if is_same_instrument else None
    recommended = recommended or transcription_engine(instrument)
    options = tuple(EngineOption(engine, engine in transcribed, engine == recommended) for engine in engines)
    active = str(entry.get("engine", recommended))
    return NoteChoiceState(part.track, part.notes_source, options, active,
                           clamp_sensitivity(entry.get("sensitivity", DEFAULT_SENSITIVITY)), is_adjustable,
                           is_transcribing)


def engine_label(option: EngineOption) -> str:
    name = ENGINE_NAMES.get(option.engine, option.engine)
    if option.is_recommended:
        return translate("NoteChoiceOptions", "{engine} (recommended)").format(engine=name)
    if not option.is_transcribed:
        return translate("NoteChoiceOptions", "{engine} (transcribe)").format(engine=name)
    return name


def sensitivity_text(value: int) -> str:
    return f"{value:+d}" if value else "0"


class NoteChoiceOptions(QWidget):
    """Sensibilidad (deslizador de -10 a 10, 0 es el corte medido), Motor y, en una obra de antes, "Transcribe again
    to adjust" con su botón. Cada control va suelto en la fila para que la barra lo pueda pasar al menú Más; sin
    estado, todos quedan ocultos."""

    sensitivity_previewed = Signal(int)
    sensitivity_committed = Signal(int)
    engine_chosen = Signal(str)
    retranscribe_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state: NoteChoiceState | None = None
        self.sensitivity_group = QWidget()
        self.sensitivity_caption = QLabel()
        self.sensitivity_caption.setObjectName("Caption")
        bind_text(self.sensitivity_caption, lambda: self.tr("Sensitivity"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(MIN_LEVEL, MAX_LEVEL)
        self.slider.setPageStep(1)
        self.slider.setFixedWidth(110)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.value_label = QLabel(sensitivity_text(DEFAULT_SENSITIVITY))
        self.value_label.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL))
        self.value_label.setMinimumWidth(24)
        for widget in (self.sensitivity_caption, self.slider, self.value_label):
            bind_tooltip(widget, lambda: self.tr(
                "Right shows more notes, left hides the doubtful ones (ghost notes); 0 is the measured cut"))
        group_layout = QHBoxLayout(self.sensitivity_group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(theme.SPACE_1)
        group_layout.addWidget(self.sensitivity_caption)
        group_layout.addWidget(self.slider)
        group_layout.addWidget(self.value_label)
        self.slider.valueChanged.connect(self._on_value_changed)
        self.slider.sliderReleased.connect(lambda: self.sensitivity_committed.emit(self.slider.value()))
        enable_reset_on_right_click(self.sensitivity_group, lambda: self.sensitivity_committed.emit(
            DEFAULT_SENSITIVITY), sensitivity_text(DEFAULT_SENSITIVITY))
        self.engine_group = QWidget()
        self.engine_caption = QLabel()
        self.engine_caption.setObjectName("Caption")
        bind_text(self.engine_caption, lambda: self.tr("Engine"))
        self.engine_combo = FittedComboBox()
        for widget in (self.engine_caption, self.engine_combo):
            bind_tooltip(widget, lambda: self.tr(
                "The engine that transcribed the notes; one marked (transcribe) is transcribed in the Jobs panel"))
        engine_layout = QHBoxLayout(self.engine_group)
        engine_layout.setContentsMargins(0, 0, 0, 0)
        engine_layout.setSpacing(theme.SPACE_1)
        engine_layout.addWidget(self.engine_caption)
        engine_layout.addWidget(self.engine_combo)
        self.engine_combo.activated.connect(
            lambda index: self.engine_chosen.emit(self.engine_combo.itemData(index)))
        enable_reset_on_right_click(self.engine_group, self._choose_recommended,
                                    lambda: translate("NoteChoiceOptions", "the recommended engine"))
        self.old_notice = QLabel()
        self.old_notice.setObjectName("Caption")
        bind_text(self.old_notice, lambda: self.tr("Transcribe the part again to adjust it"))
        self.retranscribe_button = ChipButton(lambda: self.tr("Transcribe again"), "ph.arrow-clockwise",
                                              lambda: self.tr("Transcribe this part again to adjust its notes"))
        self.retranscribe_button.clicked.connect(self.retranscribe_requested)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        for widget in self.controls():
            layout.addWidget(widget)
            widget.hide()
        on_language_change(self, self._relabel_engines)

    def controls(self) -> tuple[QWidget, ...]:
        return (self.sensitivity_group, self.engine_group, self.old_notice, self.retranscribe_button)

    def is_dragging(self) -> bool:
        return self.slider.isSliderDown()

    def set_state(self, state: NoteChoiceState | None) -> None:
        """Muestra los controles de la parte (u oculta todos); no emite señales."""
        self.state = state
        for widget in self.controls():
            widget.setVisible(state is not None)
        if state is None:
            return
        self.old_notice.setVisible(not state.is_adjustable)
        self.retranscribe_button.setVisible(not state.is_adjustable)
        self.retranscribe_button.setEnabled(not state.is_transcribing)
        self.slider.setEnabled(state.is_adjustable and not state.is_transcribing)
        self.engine_combo.setEnabled(state.is_adjustable and not state.is_transcribing)
        self.show_sensitivity(state.sensitivity)
        self._relabel_engines()

    def show_sensitivity(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self.value_label.setText(sensitivity_text(value))

    def _relabel_engines(self) -> None:
        self.engine_combo.blockSignals(True)
        self.engine_combo.clear()
        if self.state is not None:
            for option in self.state.engines:
                self.engine_combo.addItem(engine_label(option), option.engine)
            self.engine_combo.setCurrentIndex(max(0, self.engine_combo.findData(self.state.engine)))
        self.engine_combo.blockSignals(False)

    def _on_value_changed(self, value: int) -> None:
        self.value_label.setText(sensitivity_text(value))
        if self.slider.isSliderDown():
            self.sensitivity_previewed.emit(value)
        else:
            self.sensitivity_committed.emit(value)

    def _choose_recommended(self) -> None:
        if self.state is not None and self.engine_combo.isEnabled():
            recommended = next((option.engine for option in self.state.engines if option.is_recommended), "")
            if recommended:
                self.engine_chosen.emit(recommended)


class NoteChoiceController(QObject):
    """Los controles de Sensibilidad y Motor de cada visor: qué muestran y qué hacen.

    Lo que toca a la vista va por señales, no por llamadas guardadas: así el controlador no retiene la vista y
    esta se libera en el acto al cerrarse (tests/test_main_thread_gc.py). `preview_requested(notes_source, notes)`
    pone en el visor unas notas sin escribirlas; `notes_applied` avisa que las notas activas de una pista cambiaron
    en disco (la vista relee como cuando termina una transcripción); `engine_transcription_requested(track,
    instrument, part_name, engine, instrument_choice)` pide transcribir una pista con otro motor por la cola de trabajos."""

    message_posted = Signal(str)
    preview_requested = Signal(str, object)
    notes_applied = Signal()
    bar_refresh_requested = Signal(str)
    engine_transcription_requested = Signal(str, str, str, str, str)

    def __init__(self, options: dict[str, NoteChoiceOptions], part_of: Callable[[str], Part | None],
                 shown_viewers: Callable[[], list[str]], queue: JobQueue, transcribe: Callable[[str], None],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.options = options
        self.part_of = part_of
        self.shown_viewers = shown_viewers
        self.queue = queue
        self.transcribe = transcribe
        self.paths: WorkPaths | None = None
        self._candidates: dict[tuple[str, str], tuple[int, NoteCandidates]] = {}
        self._pending: tuple[str, int] | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_INTERVAL_MS)
        self._preview_timer.timeout.connect(self._run_preview)
        for viewer, widget in options.items():
            widget.sensitivity_previewed.connect(lambda value, name=viewer: self._queue_preview(name, value))
            widget.sensitivity_committed.connect(lambda value, name=viewer: self.commit_sensitivity(name, value))
            widget.engine_chosen.connect(lambda engine, name=viewer: self.choose_engine(name, engine))
            widget.retranscribe_requested.connect(lambda name=viewer: self.retranscribe(name))
        queue.job_added.connect(self._on_job)
        queue.job_finished.connect(self._on_job)

    def open_work(self, root: Path | None) -> None:
        """La obra de los controles (None al cerrarla); se arman con el próximo `refresh`."""
        self.paths = None if root is None else WorkPaths(root)
        self._candidates.clear()
        self._pending = None
        self._preview_timer.stop()

    def _on_job(self, _job: object) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Vuelve a armar los controles de los visores del escenario (los que se arrastran no se tocan)."""
        shown = set(self.shown_viewers())
        for viewer, widget in self.options.items():
            if widget.is_dragging():
                continue
            state = self._state_for(viewer) if viewer in shown else None
            if state != widget.state:
                widget.set_state(state)
                self.bar_refresh_requested.emit(viewer)

    def _state_for(self, viewer: str) -> NoteChoiceState | None:
        if self.paths is None:
            return None
        part = self.part_of(viewer)
        is_transcribing = part is not None and self.queue.active_track_job(self.paths.root, part.track) is not None
        try:
            return read_note_choice_state(self.paths, part, is_transcribing)
        except CodedError as error:
            logger.error("No se pudo leer tracks.json de %s: %s", self.paths.root, error)
            return None

    def _candidates_of(self, track: str, engine: str) -> NoteCandidates:
        """Los candidatos de un motor, leídos una vez mientras su archivo no cambie (el arrastre los usa a cada paso)."""
        path = candidates_file(self.paths, track, engine)
        modified_ns = path.stat().st_mtime_ns
        cached = self._candidates.get((track, engine))
        if cached is None or cached[0] != modified_ns:
            cached = (modified_ns, read_track_candidates(self.paths, track, engine))
            self._candidates[(track, engine)] = cached
        return cached[1]

    def _mirror(self, viewer: str, value: int) -> None:
        """Otro visor con la misma parte muestra el mismo valor."""
        state = self.options[viewer].state
        for other, widget in self.options.items():
            if other != viewer and widget.state is not None and state is not None and \
                    widget.state.track == state.track:
                widget.show_sensitivity(value)

    def _queue_preview(self, viewer: str, value: int) -> None:
        self._pending = (viewer, value)
        self._mirror(viewer, value)
        if not self._preview_timer.isActive():
            self._preview_timer.start()

    def _run_preview(self) -> None:
        if self._pending is None:
            return
        viewer, value = self._pending
        self._pending = None
        state = self.options[viewer].state
        if self.paths is not None and state is not None and state.is_adjustable:
            self._show_preview(state, value)

    def _show_preview(self, state: NoteChoiceState, value: int) -> None:
        try:
            candidates = self._candidates_of(state.track, state.engine)
        except (CodedError, OSError) as error:
            self._report(error)
            return
        self.preview_requested.emit(state.notes_source, choose_notes(candidates, value).notes)

    def commit_sensitivity(self, viewer: str, value: int) -> None:
        """Al soltar el deslizador (o con el teclado, la paleta o el clic derecho): escribe las notas activas."""
        self._preview_timer.stop()
        self._pending = None
        widget = self.options[viewer]
        state = widget.state
        if self.paths is None or state is None or not state.is_adjustable or state.is_transcribing:
            return
        value = clamp_sensitivity(value)
        widget.show_sensitivity(value)
        self._mirror(viewer, value)
        if value == state.sensitivity:
            # El arrastre terminó en el valor guardado: el visor vuelve a lo que hay en disco.
            self._show_preview(state, value)
            return
        self._apply(state.track, state.engine, value)

    def choose_engine(self, viewer: str, engine: str) -> None:
        """Un motor ya transcripto queda activo en el acto; uno nuevo se transcribe por la cola de trabajos."""
        widget = self.options[viewer]
        state = widget.state
        if self.paths is None or state is None or state.is_transcribing or engine == state.engine:
            widget.set_state(state)
            return
        option = next((option for option in state.engines if option.engine == engine), None)
        if option is None:
            return
        if option.is_transcribed:
            self._apply(state.track, engine, state.sensitivity)
            return
        part = self.part_of(viewer)
        self.engine_transcription_requested.emit(state.track, part.instrument, part_name(part), engine,
                                                 part.instrument_choice)
        self.message_posted.emit(self.tr("Transcribing {part} with {engine}: follow it in the Jobs panel").format(
            part=part_name(part), engine=ENGINE_NAMES.get(engine, engine)))
        self.refresh()

    def retranscribe(self, viewer: str) -> None:
        state = self.options[viewer].state
        if state is not None:
            self.transcribe(state.track)
            self.refresh()

    def _apply(self, track: str, engine: str, sensitivity: int) -> None:
        try:
            apply_note_choice(self.paths, track, engine, sensitivity)
        except CodedError as error:
            self._report(error)
            self.refresh()
            return
        self.notes_applied.emit()
        self.refresh()

    def _report(self, error: Exception) -> None:
        logger.error("No se pudieron elegir las notas en %s: %s", self.paths.root if self.paths else "", error)
        self.message_posted.emit(self.tr("Could not change the notes of the part: {error}").format(
            error=exception_text(error)))

    # Acciones de la paleta: valen para el primer visor del escenario que tiene los controles.

    def first_viewer(self) -> str | None:
        return next((viewer for viewer in self.shown_viewers() if viewer in self.options
                     and self.options[viewer].state is not None), None)

    def step_sensitivity(self, delta: int) -> None:
        viewer = self.first_viewer()
        if viewer is None:
            self._explain_unavailable()
            return
        self.commit_sensitivity(viewer, self.options[viewer].state.sensitivity + delta)

    def reset_sensitivity(self) -> None:
        viewer = self.first_viewer()
        if viewer is None:
            self._explain_unavailable()
            return
        self.commit_sensitivity(viewer, DEFAULT_SENSITIVITY)

    def show_engines(self) -> None:
        viewer = self.first_viewer()
        if viewer is None:
            self._explain_unavailable()
            return
        combo = self.options[viewer].engine_combo
        if combo.isEnabled() and combo.isVisible():
            combo.showPopup()

    def _explain_unavailable(self) -> None:
        self.message_posted.emit(self.tr("Open a part transcribed by itself in a viewer to adjust its notes"))
