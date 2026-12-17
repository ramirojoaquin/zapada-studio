"""Sensitivity and Engine of the notes of a part, in the bar of each viewer that shows a part transcribed per track.

`NoteChoiceOptions` is the row of controls (slider, engine combo and, when the part cannot be adjusted, its button);
`NoteChoiceController` decides what each row shows and does what the person asks: the slider moves the notes live
while dragging (without touching the disk) and on release rewrites the active notes of the track; an engine already
transcribed becomes active at once and a new one is transcribed through the job queue. The first item of Engine is
the automatic choice ("Automatic: Basic Pitch", the engine whose notes scored best against the track's audio,
zapada.transcription.engine_choice); an engine picked by name is the person's and stays when transcribing again
(docs/app.md, "Sensitivity and engine of a part").
"""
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
from zapada.app.ui.bar_help import explain
from zapada.app.ui.controls import ChipButton, FittedComboBox
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.track_visuals import track_label
from zapada.app.viewers.viewer_catalog import find_instrument, is_main_part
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
    ENGINE_CHOICE_AUTOMATIC,
    ENGINE_CHOICE_USER,
    available_engines,
    candidates_file,
    engine_choice_of,
    read_current_tracks_manifest,
    transcription_engine,
)
from zapada.works.parts import Part
from zapada.works.pipeline import TRACK_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

# The viewer follows the slider at most every so often while dragging: the intermediate values are merged.
PREVIEW_INTERVAL_MS = 30
# The data of the Engine item that leaves the choice to the app (no engine is called so).
AUTOMATIC_ENGINE = "automatic"


@dataclass(frozen=True)
class EngineOption:
    """An engine of the part: whether it has candidates, whether it is the automatic choice and its score against the
    track's audio (0 to 1, None if it was not scored)."""

    engine: str
    is_transcribed: bool
    is_recommended: bool
    score: float | None = None


@dataclass(frozen=True)
class NoteChoiceState:
    """What the controls show for a part: its engines, the active one, the sensitivity and whether it can be adjusted
    (it has the candidates of its engine and of its instrument)."""

    track: str
    notes_source: str
    engines: tuple[EngineOption, ...]
    engine: str
    sensitivity: int
    is_adjustable: bool
    is_transcribing: bool
    is_automatic: bool = True

    @property
    def recommended(self) -> EngineOption | None:
        return next((option for option in self.engines if option.is_recommended), None)


def read_note_choice_state(paths: WorkPaths, part: Part | None, is_transcribing: bool) -> NoteChoiceState | None:
    """The state of the controls for the part of a viewer; None if they carry no controls (the piano or the mix, the
    drums, a part without notes or without engines)."""
    if part is None or is_main_part(part) or not part.has_notes or part.stage != TRACK_TRANSCRIPTION_STAGE:
        return None
    instrument = find_instrument(part.instrument)
    engines = available_engines(instrument) if instrument is not None else []
    if not engines:
        return None
    entry = read_current_tracks_manifest(paths)["tracks"].get(part.track)
    if not isinstance(entry, dict):
        return None
    is_same_instrument = entry.get("instrument") == part.instrument
    is_adjustable = has_candidates(entry) and is_same_instrument and entry.get("engine") in entry["candidates"]
    transcribed = set(entry["candidates"]) if is_adjustable else set()
    recommended = entry.get("recommended_engine") if is_same_instrument else None
    recommended = recommended or transcription_engine(instrument)
    scores = entry.get("engine_scores") if is_adjustable and isinstance(entry.get("engine_scores"), dict) else {}
    options = tuple(EngineOption(engine, engine in transcribed, engine == recommended, engine_score(scores, engine))
                    for engine in engines)
    active = str(entry.get("engine", recommended))
    return NoteChoiceState(part.track, part.notes_source, options, active,
                           clamp_sensitivity(entry.get("sensitivity", DEFAULT_SENSITIVITY)), is_adjustable,
                           is_transcribing, engine_choice_of(entry) == ENGINE_CHOICE_AUTOMATIC)


def engine_score(scores: dict, engine: str) -> float | None:
    found = scores.get(engine)
    score = found.get("score") if isinstance(found, dict) else None
    return float(score) if isinstance(score, int | float) and not isinstance(score, bool) else None


def engine_label(option: EngineOption) -> str:
    name = ENGINE_NAMES.get(option.engine, option.engine)
    if not option.is_transcribed:
        return translate("NoteChoiceOptions", "{engine} (transcribe)").format(engine=name)
    return name


def automatic_label(option: EngineOption | None) -> str:
    """The first item of Engine: the automatic choice with the engine it is now."""
    name = ENGINE_NAMES.get(option.engine, option.engine) if option is not None else ""
    return translate("NoteChoiceOptions", "Automatic: {engine}").format(engine=name)


def engine_tooltip(option: EngineOption) -> str:
    """An engine item's tooltip: its score against the track's audio, out of 100, when it has one."""
    if option.score is None:
        return ""
    return translate("NoteChoiceOptions", "Scores {score} of 100 against this track's audio").format(
        score=max(0, round(option.score * 100)))


def sensitivity_text(value: int) -> str:
    return f"{value:+d}" if value else "0"


class NoteChoiceOptions(QWidget):
    """Sensitivity (slider from -10 to 10, 0 is the measured cut), Engine and, in a part that cannot be adjusted, the
    "Transcribe again" button. Each control goes loose in the row so the bar can move it to the More menu; without
    state, all stay hidden."""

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
        sensitivity_text_tip = lambda: self.tr(
            "How many notes are kept. Slide right to show more notes, left to hide the doubtful ones (ghost notes). "
            "0 is the cut measured for this part.")
        explain(self.slider, lambda: self.tr("Sensitivity"), sensitivity_text_tip)
        for widget in (self.sensitivity_caption, self.value_label):
            bind_tooltip(widget, sensitivity_text_tip)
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
        engine_tip = lambda: self.tr(
            "The engine that turned the audio into notes. Automatic keeps the one whose notes best match this "
            "track's audio; choose another by name to keep it instead. One marked (transcribe) is transcribed in the "
            "Jobs panel.")
        explain(self.engine_combo, lambda: self.tr("Engine"), engine_tip)
        bind_tooltip(self.engine_caption, engine_tip)
        engine_layout = QHBoxLayout(self.engine_group)
        engine_layout.setContentsMargins(0, 0, 0, 0)
        engine_layout.setSpacing(theme.SPACE_1)
        engine_layout.addWidget(self.engine_caption)
        engine_layout.addWidget(self.engine_combo)
        self.engine_combo.activated.connect(
            lambda index: self.engine_chosen.emit(self.engine_combo.itemData(index)))
        enable_reset_on_right_click(self.engine_group, self._choose_automatic,
                                    lambda: translate("NoteChoiceOptions", "the automatic engine"))
        self.retranscribe_button = ChipButton(lambda: self.tr("Transcribe again"), "ph.arrow-clockwise")
        explain(self.retranscribe_button, lambda: self.tr("Transcribe again"),
                lambda: self.tr("Transcribes this part again so its notes can be adjusted with Sensitivity and "
                                "Engine."))
        self.retranscribe_button.clicked.connect(self.retranscribe_requested)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        for widget in self.controls():
            layout.addWidget(widget)
            widget.hide()
        on_language_change(self, self._relabel_engines)

    def controls(self) -> tuple[QWidget, ...]:
        return (self.sensitivity_group, self.engine_group, self.retranscribe_button)

    def is_dragging(self) -> bool:
        return self.slider.isSliderDown()

    def set_state(self, state: NoteChoiceState | None) -> None:
        """Shows the controls of the part (or hides them all); emits no signals."""
        self.state = state
        for widget in self.controls():
            widget.setVisible(state is not None)
        if state is None:
            return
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
            recommended = self.state.recommended
            self.engine_combo.addItem(automatic_label(recommended), AUTOMATIC_ENGINE)
            self.engine_combo.setItemData(0, translate(
                "NoteChoiceOptions", "Chosen by comparing the notes of each engine with this track's audio"),
                Qt.ItemDataRole.ToolTipRole)
            for option in self.state.engines:
                self.engine_combo.addItem(engine_label(option), option.engine)
                tooltip = engine_tooltip(option)
                if tooltip:
                    self.engine_combo.setItemData(self.engine_combo.count() - 1, tooltip,
                                                  Qt.ItemDataRole.ToolTipRole)
            current = AUTOMATIC_ENGINE if self.state.is_automatic else self.state.engine
            self.engine_combo.setCurrentIndex(max(0, self.engine_combo.findData(current)))
        self.engine_combo.blockSignals(False)

    def _on_value_changed(self, value: int) -> None:
        self.value_label.setText(sensitivity_text(value))
        if self.slider.isSliderDown():
            self.sensitivity_previewed.emit(value)
        else:
            self.sensitivity_committed.emit(value)

    def _choose_automatic(self) -> None:
        if self.state is not None and self.engine_combo.isEnabled():
            self.engine_chosen.emit(AUTOMATIC_ENGINE)


class NoteChoiceController(QObject):
    """The Sensitivity and Engine controls of each viewer: what they show and what they do.

    What touches the view goes through signals, not stored calls: so the controller does not hold the view and it is
    freed at once on closing (tests/test_main_thread_gc.py). `preview_requested(notes_source, notes)` puts notes in
    the viewer without writing them; `notes_applied` says the active notes of a track changed on disk (the view
    rereads as when a transcription ends); `engine_transcription_requested(track, instrument, part_name, engine,
    instrument_choice)` asks to transcribe a track with another engine through the job queue (an empty engine: with
    the automatic choice)."""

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
        """The work of the controls (None when it closes); they are built with the next `refresh`."""
        self.paths = None if root is None else WorkPaths(root)
        self._candidates.clear()
        self._pending = None
        self._preview_timer.stop()

    def _on_job(self, _job: object) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Rebuilds the controls of the stage viewers (the ones being dragged are left alone)."""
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
            logger.error("Could not read tracks.json of %s: %s", self.paths.root, error)
            return None

    def _candidates_of(self, track: str, engine: str) -> NoteCandidates:
        """The candidates of an engine, read once while their file does not change (the drag uses them at every
        step)."""
        path = candidates_file(self.paths, track, engine)
        modified_ns = path.stat().st_mtime_ns
        cached = self._candidates.get((track, engine))
        if cached is None or cached[0] != modified_ns:
            cached = (modified_ns, read_track_candidates(self.paths, track, engine))
            self._candidates[(track, engine)] = cached
        return cached[1]

    def _mirror(self, viewer: str, value: int) -> None:
        """Another viewer with the same part shows the same value."""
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
        """On releasing the slider (or with the keyboard, the palette or the right click): writes the active notes."""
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
            # The drag ended on the saved value: the viewer goes back to what is on disk.
            self._show_preview(state, value)
            return
        self._apply(state.track, state.engine, value)

    def choose_engine(self, viewer: str, engine: str) -> None:
        """An engine already transcribed becomes active at once; a new one is transcribed through the job queue.
        AUTOMATIC_ENGINE goes back to the automatic choice (transcribing the part again if its engine has no notes
        yet); an engine picked by name is the person's choice."""
        widget = self.options[viewer]
        state = widget.state
        is_automatic = engine == AUTOMATIC_ENGINE
        option = None
        if state is not None:
            option = state.recommended if is_automatic else next(
                (option for option in state.engines if option.engine == engine), None)
        is_unchanged = (option is not None and option.engine == state.engine
                        and is_automatic == state.is_automatic)
        if self.paths is None or state is None or state.is_transcribing or option is None or is_unchanged:
            widget.set_state(state)
            return
        if option.is_transcribed:
            self._apply(state.track, option.engine, state.sensitivity,
                        ENGINE_CHOICE_AUTOMATIC if is_automatic else ENGINE_CHOICE_USER)
            return
        part = self.part_of(viewer)
        self.engine_transcription_requested.emit(state.track, part.instrument, track_label(part),
                                                 "" if is_automatic else option.engine, part.instrument_choice)
        self.message_posted.emit(self.tr("Transcribing {part} with {engine}: follow it in the Jobs panel").format(
            part=track_label(part), engine=ENGINE_NAMES.get(option.engine, option.engine)))
        self.refresh()

    def retranscribe(self, viewer: str) -> None:
        state = self.options[viewer].state
        if state is not None:
            self.transcribe(state.track)
            self.refresh()

    def _apply(self, track: str, engine: str, sensitivity: int, engine_choice: str | None = None) -> None:
        try:
            apply_note_choice(self.paths, track, engine, sensitivity, engine_choice)
        except CodedError as error:
            self._report(error)
            self.refresh()
            return
        self.notes_applied.emit()
        self.refresh()

    def _report(self, error: Exception) -> None:
        logger.error("Could not choose the notes in %s: %s", self.paths.root if self.paths else "", error)
        self.message_posted.emit(self.tr("Could not change the notes of the part: {error}").format(
            error=exception_text(error)))

    # Palette actions: they apply to the first stage viewer that has the controls.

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
