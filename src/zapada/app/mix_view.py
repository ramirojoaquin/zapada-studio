"""Mezclador de pistas y Yo toco en la vista de obra: une el panel Pistas, el switch y el panel de Yo toco y los
chips del encabezado con el reproductor de la mezcla.

El reproductor (fase F5a) es dueño del estado del sonido: la interfaz le pide cambios por su API y se redibuja con
cada `mix_state_changed`. Lo que es solo de la interfaz (familias abiertas y el instrumento elegido sin pista propia)
se suma al guardar el bloque `mix` de obra.json (decisión 15: el mezclador se guarda por obra).
"""
from __future__ import annotations

import copy
import logging
from typing import Protocol

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal, SignalInstance
from PySide6.QtWidgets import QHBoxLayout, QToolButton, QWidget

from zapada.app import theme
from zapada.app.error_messages import exception_text
from zapada.app.icons import icon
from zapada.app.live_text import bind_call
from zapada.app.play_along import PlayAlongControl, PlayAlongPopover
from zapada.app.track_visuals import load_catalog, track_label
from zapada.app.tracks_panel import TracksPanel
from zapada.errors import CodedError
from zapada.mix_state import MixPreset, MixState, PartMode, load_mix_state, save_mix_state
from zapada.stems import read_manifest_or_none
from zapada.track_tree import TOP_LEVEL_ORDER, PartChoice, TrackNode, active_preset, build_track_tree, has_mixer
from zapada.work import WorkPaths

logger = logging.getLogger(__name__)

SAVE_DELAY_MS = 400
OPTIMIZE_IDLE = "idle"
OPTIMIZE_READY = "ready"
OPTIMIZE_INVALIDATED = "invalidated"
# Acciones de la paleta que se marcan según el estado del mezclador.
MIX_CHECKED_ACTIONS = {"toggle_play_along": None, "mix_all": MixPreset.ALL,
                       "mix_without_my_part": MixPreset.WITHOUT_MY_PART, "mix_only_my_part": MixPreset.ONLY_MY_PART}


class MixPlayer(Protocol):
    """Contrato con el reproductor de la mezcla (fase F5a). Ganancia y nivel de guía van de 0 a 1."""

    mix_state_changed: SignalInstance
    track_levels_changed: SignalInstance
    optimize_invalidated: SignalInstance
    optimize_ready: SignalInstance

    def set_track_gain(self, track_id: str, gain: float) -> None: ...
    def set_track_muted(self, track_id: str, is_muted: bool) -> None: ...
    def set_track_solo(self, track_id: str, is_solo: bool) -> None: ...
    def apply_preset(self, preset: MixPreset) -> None: ...
    def set_play_along(self, is_enabled: bool) -> None: ...
    def set_my_part(self, track_id: str | None) -> None: ...
    def set_part_mode(self, mode: PartMode) -> None: ...
    def set_guide_level(self, level: float) -> None: ...
    def is_original_active(self) -> bool: ...
    def mix_state(self) -> MixState: ...
    def start_optimize(self) -> None: ...


class WorkChips(QWidget):
    """Chips del encabezado (IMP-09): cuántas pistas tiene la obra, qué partes tienen notas y si hay partitura."""

    tracks_clicked = Signal()
    notes_clicked = Signal()
    score_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tracks_chip = self._make_chip("ph.stack")
        self.notes_chip = self._make_chip("ph.music-notes")
        self.score_chip = self._make_chip("ph.file-text")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        for chip in (self.tracks_chip, self.notes_chip, self.score_chip):
            layout.addWidget(chip)
        self.tracks_chip.clicked.connect(self.tracks_clicked)
        self.notes_chip.clicked.connect(self.notes_clicked)
        self.score_chip.clicked.connect(self.score_clicked)
        self._tracks: tuple[str, ...] = ()
        self._parts_with_notes: tuple[str, ...] = ()
        bind_call(self, self._retranslate)

    @staticmethod
    def _make_chip(icon_name: str) -> QToolButton:
        chip = QToolButton()
        chip.setObjectName("WorkChip")
        chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        chip.setIcon(icon(icon_name, theme.TEXT_MUTED, theme.TEXT))
        chip.setIconSize(QSize(14, 14))
        return chip

    def set_work(self, tracks: tuple[str, ...], parts_with_notes: tuple[str, ...], has_score: bool) -> None:
        """`tracks` vacío es una obra sin separar: una sola pista, la grabación entera."""
        self._tracks = tracks
        self._parts_with_notes = parts_with_notes
        self.notes_chip.setVisible(bool(parts_with_notes))
        self.score_chip.setVisible(has_score)
        self._retranslate()

    def _retranslate(self) -> None:
        count = max(1, len(self._tracks))
        self.tracks_chip.setText(self.tr("1 track") if count == 1 else self.tr("{count} tracks").format(count=count))
        self.tracks_chip.setToolTip(", ".join(track_label(track) for track in self._tracks) if self._tracks
                                    else self.tr("Recording without separating: Separate instruments in the Work panel"))
        names = ", ".join(track_label(part).lower() for part in self._parts_with_notes)
        self.notes_chip.setText(self.tr("Notes: {parts}").format(parts=names))
        self.notes_chip.setToolTip(self.tr("Tracks with transcribed notes"))
        self.score_chip.setText(self.tr("Score"))
        self.score_chip.setToolTip(self.tr("Show the staff"))


class MixSection(QObject):
    """Todo lo del mezclador en la vista de obra. `player` None es una app sin reproductor de mezcla: sin Pistas
    ni Yo toco, como una obra Piano solo."""

    notes_requested = Signal(str)
    page_requested = Signal(str)
    score_requested = Signal()
    message_posted = Signal(str)
    availability_changed = Signal(bool)
    state_changed = Signal()

    def __init__(self, player: MixPlayer | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.paths: WorkPaths | None = None
        self.tree: tuple[TrackNode, ...] = ()
        self.instrument: str | None = None
        self._last_saved: dict | None = None
        self._is_available = False
        self.panel = TracksPanel()
        self.control = PlayAlongControl()
        self.popover = PlayAlongPopover(self.control)
        self.chips = WorkChips()
        self.header_extras = QWidget()
        extras_layout = QHBoxLayout(self.header_extras)
        extras_layout.setContentsMargins(0, 0, 0, 0)
        extras_layout.setSpacing(theme.SPACE_3)
        extras_layout.addWidget(self.chips)
        extras_layout.addStretch(1)
        extras_layout.addWidget(self.control)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(SAVE_DELAY_MS)
        self.save_timer.timeout.connect(self.save)
        self._connect_signals()
        self._set_available(False)

    def _connect_signals(self) -> None:
        panel = self.panel
        panel.preset_requested.connect(self.request_preset)
        panel.notes_requested.connect(self.notes_requested)
        panel.expanded_changed.connect(lambda _expanded: self.save_timer.start())
        panel.optimize_requested.connect(self.optimize)
        self.control.enabled_toggled.connect(self.set_enabled)
        self.control.panel_requested.connect(self.show_panel)
        self.popover.part_chosen.connect(self.choose_part)
        self.popover.enabled_toggle_requested.connect(self.toggle_enabled)
        self.chips.tracks_clicked.connect(lambda: self.page_requested.emit("tracks" if self.is_available() else "work"))
        self.chips.notes_clicked.connect(lambda: self.notes_requested.emit("piano"))
        self.chips.score_clicked.connect(self.score_requested)
        if self.player is None:
            return
        player = self.player
        panel.mute_requested.connect(player.set_track_muted)
        panel.solo_requested.connect(player.set_track_solo)
        panel.volume_requested.connect(lambda track, percent: player.set_track_gain(track, percent / 100))
        self.popover.mode_chosen.connect(player.set_part_mode)
        self.popover.guide_level_changed.connect(lambda percent: player.set_guide_level(percent / 100))
        player.mix_state_changed.connect(self._on_mix_state_changed)
        player.track_levels_changed.connect(panel.set_levels)
        player.optimize_invalidated.connect(self._on_optimize_invalidated)
        player.optimize_ready.connect(lambda: panel.set_optimize_state(OPTIMIZE_READY))

    # Obra

    def open_work(self, paths: WorkPaths, parts_with_notes: frozenset[str], has_score: bool) -> None:
        """Arma las pistas de la obra, recupera el estado guardado y se lo pasa al reproductor. Mientras lo pasa no
        hay obra abierta para la interfaz: los avisos intermedios del reproductor no se dibujan ni se guardan."""
        self.flush()
        self.paths = None
        self.tree = build_track_tree(read_manifest_or_none(paths.stems_manifest_file), parts_with_notes)
        notes = tuple(part for part in TOP_LEVEL_ORDER if part in parts_with_notes)
        self.chips.set_work(tuple(node.id for node in self.tree), notes, has_score)
        self._set_available(has_mixer(self.tree) and self.player is not None)
        if not self.is_available():
            self.paths = paths
            return
        saved = self._read_saved_state(paths)
        self.panel.set_tree(self.tree, tuple(saved.expanded))
        self.popover.set_contents(self.tree, load_catalog())
        self._restore(saved)
        self.paths = paths
        self.instrument = saved.your_part.instrument
        state = self.player.mix_state()
        self._last_saved = self._payload(state)
        self._on_mix_state_changed(state)

    def close_work(self) -> None:
        self.flush()
        self.popover.hide()
        self.paths = None

    def flush(self) -> None:
        """Guarda ya un cambio que esperaba su turno (al cerrar la obra o rearmar sus pistas)."""
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.save()

    def is_available(self) -> bool:
        return self._is_available

    def _set_available(self, is_available: bool) -> None:
        self._is_available = is_available
        self.control.setVisible(is_available)
        if not is_available:
            self.popover.hide()
        self.availability_changed.emit(is_available)

    def checked_state(self, action_id: str) -> bool | None:
        """Estado de las acciones del mezclador que se marcan (paleta); None si la acción no es de acá o no se marca."""
        if self.player is None or not self.is_available():
            return None if action_id not in MIX_CHECKED_ACTIONS else False
        state = self.player.mix_state()
        if action_id == "toggle_play_along":
            return state.is_your_part_enabled
        if action_id in MIX_CHECKED_ACTIONS:
            return active_preset(state) == MIX_CHECKED_ACTIONS[action_id]
        return None

    def _read_saved_state(self, paths: WorkPaths) -> MixState:
        try:
            return load_mix_state(paths)
        except (CodedError, ValueError) as error:
            logger.warning("Estado del mezclador ilegible en %s (%s): se usa el de omisión", paths.work_file, error)
            self.message_posted.emit(self.tr("The saved mix of this work could not be read: it starts with "
                                             "everything sounding."))
            return MixState()

    def _restore(self, saved: MixState) -> None:
        """Lleva al reproductor al estado guardado: Todo, y encima lo que se había cambiado."""
        player = self.player
        player.apply_preset(MixPreset.ALL)
        present = {track for node in self.tree for track in node.ids()}
        for track, settings in saved.tracks.items():
            if track not in present:
                continue
            player.set_track_gain(track, settings.volume_percent / 100)
            player.set_track_muted(track, settings.is_muted)
            player.set_track_solo(track, settings.is_soloed)
        part = saved.your_part.track if saved.your_part.track in present else None
        player.set_my_part(part)
        player.set_part_mode(PartMode(saved.your_part.mode))
        player.set_guide_level(saved.your_part.guide_percent / 100)
        player.set_play_along(saved.is_your_part_enabled and part is not None)

    # Estado

    def _on_mix_state_changed(self, state: MixState) -> None:
        if self.paths is None:
            return
        if state.your_part.track is None:
            self.instrument = None
        self.panel.apply_state(state)
        self.panel.set_original_active(self.player.is_original_active())
        self.control.apply(state, self.part_name(state))
        self.popover.apply(self._with_interface_fields(state))
        if self._payload(state) != self._last_saved:
            self.save_timer.start()
        self.state_changed.emit()

    def part_name(self, state: MixState) -> str:
        """El nombre de la parte en el encabezado: el instrumento elegido si no tiene pista propia."""
        track = state.your_part.track
        if track is None:
            return ""
        if self.instrument is not None and self.instrument != track:
            return next((item.name for item in load_catalog() if item.id == self.instrument), track_label(track))
        return track_label(track)

    def _with_interface_fields(self, state: MixState) -> MixState:
        merged = copy.deepcopy(state)
        merged.expanded = list(self.panel.expanded())
        merged.your_part.instrument = self.instrument if state.your_part.track is not None else None
        return merged

    def _payload(self, state: MixState) -> dict:
        return self._with_interface_fields(state).to_payload()

    def save(self) -> None:
        if self.paths is None or self.player is None or not self.is_available():
            return
        state = self._with_interface_fields(self.player.mix_state())
        payload = state.to_payload()
        if payload == self._last_saved:
            return
        try:
            save_mix_state(self.paths, state)
        except (CodedError, OSError) as error:
            logger.error("No se pudo guardar el mezclador en %s: %s", self.paths.work_file, error)
            self.message_posted.emit(self.tr("Could not save the mix of this work: {error}").format(
                error=exception_text(error)))
            return
        self._last_saved = payload

    # Acciones (botones, atajos y paleta)

    def explain_unavailable(self) -> None:
        self.message_posted.emit(self.tr("This work has a single track: Separate instruments in the Work panel to "
                                         "get the mixer and Play along."))

    def _is_blocked(self) -> bool:
        """Las acciones del mezclador (atajos y paleta) en una obra sin mezclador avisan por qué no hacen nada."""
        if self.is_available():
            return False
        self.explain_unavailable()
        return True

    def request_preset(self, preset: MixPreset) -> None:
        if self._is_blocked():
            return
        state = self.player.mix_state()
        if preset != MixPreset.ALL and state.your_part.track is None:
            self.panel.apply_state(state)
            self.message_posted.emit(self.tr("Choose your part first."))
            self.show_panel()
            return
        self.player.apply_preset(preset)

    def set_enabled(self, is_enabled: bool) -> None:
        if self._is_blocked():
            return
        state = self.player.mix_state()
        if is_enabled and state.your_part.track is None:
            self.control.apply(state, "")
            self.show_panel()
            return
        self.player.set_play_along(is_enabled)

    def toggle_enabled(self) -> None:
        """Atajo Y: prende o apaga Yo toco; sin parte elegida abre el panel para elegirla."""
        if self._is_blocked():
            return
        self.set_enabled(not self.player.mix_state().is_your_part_enabled)

    def choose_part(self, choice: PartChoice) -> None:
        if self._is_blocked():
            return
        self.instrument = choice.instrument
        if choice.track is None:
            self.player.set_play_along(False)
        self.player.set_my_part(choice.track)

    def show_panel(self) -> None:
        if self._is_blocked():
            return
        anchor = self.control.part_button
        if not anchor.isVisible():
            self.page_requested.emit("tracks")
            anchor = self.panel.presets
        self.popover.popup_below(anchor)

    def optimize(self) -> None:
        if self._is_blocked():
            return
        self.panel.set_optimize_state("running")
        self.player.start_optimize()

    def _on_optimize_invalidated(self) -> None:
        self.panel.set_optimize_state(OPTIMIZE_INVALIDATED)
        self.message_posted.emit(self.tr("The mix changed: the optimized file no longer matches."))
