"""Track mixer and Play along in the work view: it joins the Tracks panel, the Play along switch and panel and the
header chips with the mix player.

The player (`PlayerController`) owns the mixer state and saves it in the `mix` block of work.json:
the interface asks it for each change through its API and redraws on each `mix_state_changed`.
"""
from __future__ import annotations

import dataclasses
import functools
import logging
from typing import Protocol

from PySide6.QtCore import QObject, QSize, Qt, Signal, SignalInstance
from PySide6.QtWidgets import QHBoxLayout, QToolButton, QWidget

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.mixer.click_strip import ClickStrip
from zapada.app.mixer.play_along import PlayAlongControl, PlayAlongPopover, play_along_unavailable_text
from zapada.app.mixer.tracks_panel import TracksPanel
from zapada.app.shortcuts import TRACKS, translated
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call
from zapada.app.ui.track_visuals import load_catalog, node_icon, track_label_of
from zapada.audio.click import ClickSettings
from zapada.audio.mix_state import MixPreset, MixState, PartMode
from zapada.audio.track_tree import (
    CHILDREN_OF,
    TOP_LEVEL_ORDER,
    PartChoice,
    TrackNode,
    active_preset,
    build_track_tree,
    can_play_along,
    find_node,
    has_mixer,
    track_ids,
)
from zapada.errors import CodedError
from zapada.separation.curated_tracks import CuratedTracks, instrument_for_choice
from zapada.separation.percussion_tracks import read_percussion_tracks_or_none
from zapada.separation.stems import read_manifest_or_none
from zapada.works.track_names import TrackName, read_track_names, record_track_name
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

OPTIMIZE_IDLE = "idle"
OPTIMIZE_RUNNING = "running"
OPTIMIZE_READY = "ready"
OPTIMIZE_INVALIDATED = "invalidated"
# Palette actions that are checked according to the mixer state.
MIX_CHECKED_ACTIONS = {"toggle_play_along": None, "mix_all": MixPreset.ALL,
                       "mix_without_my_part": MixPreset.WITHOUT_MY_PART, "mix_only_my_part": MixPreset.ONLY_MY_PART}


class MixPlayer(Protocol):
    """Contract with the mix player (`PlayerController`). Gain and guide level go from 0 to 1; the track ids are the
    names of `stems.json`."""

    mix_state_changed: SignalInstance
    track_levels_changed: SignalInstance
    curation_changed: SignalInstance
    mix_edited: SignalInstance
    listening_changed: SignalInstance
    optimize_invalidated: SignalInstance
    optimize_ready: SignalInstance
    optimize_stopped: SignalInstance
    click_changed: SignalInstance

    def open_mix(self, paths: WorkPaths, work_id: str) -> None: ...
    def reload_mix_if_stems_changed(self) -> None: ...
    def close_mix(self) -> None: ...
    def track_names(self) -> tuple[str, ...]: ...
    def set_track_volume_percent(self, track_id: str, volume_percent: float) -> None: ...
    def set_track_muted(self, track_id: str, is_muted: bool) -> None: ...
    def set_track_solo(self, track_id: str, is_solo: bool) -> None: ...
    def set_track_source(self, track_id: str, source: str) -> None: ...
    def apply_preset(self, preset: MixPreset) -> None: ...
    def set_play_along(self, is_enabled: bool) -> None: ...
    def set_my_part(self, track_id: str | None, instrument: str | None = None) -> None: ...
    def set_part_mode(self, mode: PartMode) -> None: ...
    def set_guide_level(self, level: float) -> None: ...
    def set_expanded_tracks(self, track_ids: list[str]) -> None: ...
    def curated_tracks(self) -> CuratedTracks | None: ...
    def section_lines(self) -> dict[str, str]: ...
    def splittable_sections(self) -> dict[str, int]: ...
    def percussion_lanes(self) -> dict[str, int]: ...
    def record_curation(self, key: str, action: str, choice: str | None = None,
                        instrument: str | None = None) -> None: ...
    def set_sensitivity(self, sensitivity: str) -> None: ...
    def is_recurating(self) -> bool: ...
    def is_original_active(self) -> bool: ...
    def is_original_playback(self) -> bool: ...
    def needs_line_fallback(self) -> bool: ...
    def is_part_midi_wanted(self) -> bool: ...
    def midi_track_count(self) -> tuple[int, int]: ...
    def sung_track_count(self) -> int: ...
    def is_optimized(self) -> bool: ...
    def mix_state(self) -> MixState: ...
    def start_optimize(self) -> bool: ...
    def can_undo_mix(self) -> bool: ...
    def can_redo_mix(self) -> bool: ...
    def undo_mix(self) -> bool: ...
    def redo_mix(self) -> bool: ...
    def click_settings(self) -> ClickSettings: ...
    def can_click(self) -> bool: ...
    def set_click_enabled(self, is_enabled: bool) -> None: ...
    def set_click_volume(self, percent: int) -> None: ...
    def set_click_muted(self, is_muted: bool) -> None: ...


class WorkChips(QWidget):
    """Header chips: how many tracks the work has, which parts have notes and whether there is a score."""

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
        self._tree: tuple[TrackNode, ...] = ()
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

    def set_work(self, tree: tuple[TrackNode, ...], parts_with_notes: tuple[str, ...], has_score: bool) -> None:
        """The track tree names the tracks and the parts with notes (a percussion instrument, the drums by their
        verdict)."""
        self._tree = tree
        self._parts_with_notes = parts_with_notes
        self.notes_chip.setVisible(bool(parts_with_notes))
        self.score_chip.setVisible(has_score)
        self._retranslate()

    def set_lanes(self, tracks: tuple[str, ...]) -> None:
        """The tracks are the lanes of the multitrack, the parts the person sees (the same count as "All parts").
        Without lanes (a work not separated) there is a single track: the whole recording."""
        self._tracks = tracks
        self._retranslate()

    def _retranslate(self) -> None:
        count = max(1, len(self._tracks))
        self.tracks_chip.setText(self.tr("%n tracks", None, count))
        self.tracks_chip.setToolTip(
            ", ".join(track_label_of(self._tree, track) for track in self._tracks) if self._tracks
            else self.tr("Recording without separating: Separate instruments in the Work panel"))
        names = ", ".join(track_label_of(self._tree, part) for part in self._parts_with_notes)
        self.notes_chip.setText(self.tr("Notes: {parts}").format(parts=names))
        self.notes_chip.setToolTip(self.tr("Tracks with transcribed notes"))
        self.score_chip.setText(self.tr("Score"))
        self.score_chip.setToolTip(self.tr("Show the staff"))


def your_part_name(tree: tuple[TrackNode, ...], track: str | None, instrument: str | None) -> str:
    """The name of the Play along part in the current language: the chosen instrument if it has no track of its own; a
    curated unit, with its name even if it carries its suggested instrument. The header asks for it again when the
    language changes."""
    if track is None:
        return ""
    node = find_node(tree, track)
    if instrument is not None and instrument != track and (node is None or node.unit is None):
        return next((instrument_name(item.id, item.name) for item in load_catalog() if item.id == instrument),
                    track_label_of(tree, track))
    return track_label_of(tree, track)


class MixSection(QObject):
    """Everything about the mixer in the work view. Without more than one separated track (a work of a single
    track or one not separated yet) there is no Tracks or Play along."""

    notes_requested = Signal(str)
    transcribe_requested = Signal(str)
    page_requested = Signal(str)
    score_requested = Signal()
    message_posted = Signal(str)
    availability_changed = Signal(bool)
    state_changed = Signal()
    curation_changed = Signal()
    # The person renamed a track (its key): its name, icon, sheet, viewer and sound follow.
    track_renamed = Signal(str)
    # A new user change in the mixer: one more step to undo.
    edited = Signal()

    def __init__(self, player: MixPlayer, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.player = player
        self.paths: WorkPaths | None = None
        self.tree: tuple[TrackNode, ...] = ()
        self._parts_with_notes: frozenset[str] = frozenset()
        self._has_score = False
        self._is_available = False
        self._is_play_along_possible = True
        self.panel = TracksPanel()
        self.click_strip = ClickStrip()
        self._extra_click_strips: list[ClickStrip] = []
        self.panel.add_footer(self.click_strip)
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
        self._connect_signals()
        self._set_available(False)

    def _connect_signals(self) -> None:
        panel = self.panel
        player = self.player
        panel.preset_requested.connect(self.request_preset)
        panel.notes_requested.connect(self.notes_requested)
        panel.transcribe_requested.connect(self.transcribe_requested)
        panel.expanded_changed.connect(lambda expanded: player.set_expanded_tracks(list(expanded)))
        panel.optimize_requested.connect(self.optimize)
        panel.mute_requested.connect(player.set_track_muted)
        panel.solo_requested.connect(player.set_track_solo)
        panel.volume_requested.connect(player.set_track_volume_percent)
        panel.source_requested.connect(player.set_track_source)
        panel.sound_requested.connect(player.set_track_sound)
        panel.set_sound_choices(player.track_sound_choices, player.track_sound)
        player.midi_loading_changed.connect(self._show_midi_loading)
        panel.curation_requested.connect(self.decide_curation)
        panel.rename_requested.connect(self.rename_track)
        panel.split_question_answered.connect(self.answer_split_question)
        panel.sensitivity_requested.connect(player.set_sensitivity)
        self.click_strip.enabled_requested.connect(player.set_click_enabled)
        self.click_strip.mute_requested.connect(player.set_click_muted)
        self.click_strip.volume_requested.connect(player.set_click_volume)
        player.click_changed.connect(self._show_click)
        player.curation_changed.connect(self._on_curation_changed)
        player.mix_edited.connect(self.edited)
        self.control.enabled_toggled.connect(self.set_enabled)
        self.control.panel_requested.connect(self.show_panel)
        self.popover.part_chosen.connect(self.choose_part)
        self.popover.enabled_toggle_requested.connect(self.toggle_enabled)
        self.popover.mode_chosen.connect(player.set_part_mode)
        self.popover.guide_level_changed.connect(lambda percent: player.set_guide_level(percent / 100))
        self.chips.tracks_clicked.connect(lambda: self.page_requested.emit("tracks" if self.is_available() else "work"))
        self.chips.notes_clicked.connect(lambda: self.notes_requested.emit("piano"))
        self.chips.score_clicked.connect(self.score_requested)
        player.mix_state_changed.connect(self._on_mix_state_changed)
        player.listening_changed.connect(self._show_sources)
        player.track_levels_changed.connect(panel.set_levels)
        player.optimize_invalidated.connect(self._on_optimize_invalidated)
        player.optimize_ready.connect(lambda: panel.set_optimize_state(OPTIMIZE_READY))
        player.optimize_stopped.connect(lambda: panel.set_optimize_state(OPTIMIZE_IDLE))

    def add_click_strip(self, strip: ClickStrip) -> None:
        """Another metronome strip (the docked mixer's): it asks for the same and shows the same state."""
        strip.enabled_requested.connect(self.player.set_click_enabled)
        strip.mute_requested.connect(self.player.set_click_muted)
        strip.volume_requested.connect(self.player.set_click_volume)
        self._extra_click_strips.append(strip)
        self._show_click()

    def _show_click(self) -> None:
        for strip in (self.click_strip, *self._extra_click_strips):
            strip.apply(self.player.click_settings(), self.player.can_click())

    # Work

    def open_work(self, paths: WorkPaths, work_id: str, parts_with_notes: frozenset[str], has_score: bool) -> None:
        """The player loads the tracks and the saved state of the work, and the interface is built from that."""
        self.paths = None
        self.player.open_mix(paths, work_id)
        self._show_work(paths, parts_with_notes, has_score)

    def refresh_work(self, paths: WorkPaths, parts_with_notes: frozenset[str], has_score: bool) -> None:
        """After a job finished in the open work (a new separation, transcribed notes): the player reloads the tracks if
        they changed and the interface is rebuilt."""
        self.paths = None
        self.player.reload_mix_if_stems_changed()
        self._show_work(paths, parts_with_notes, has_score)

    def _show_work(self, paths: WorkPaths, parts_with_notes: frozenset[str], has_score: bool) -> None:
        """While it is being built there is no work for the interface: the intermediate notices of the player are not
        drawn. The tracks are those of the manifest the player could load."""
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        if manifest is not None:
            loaded = set(self.player.track_names())
            manifest = dataclasses.replace(manifest, stems=[stem for stem in manifest.stems if stem.name in loaded])
        self._parts_with_notes, self._has_score = parts_with_notes, has_score
        self.tree = build_track_tree(manifest, parts_with_notes, self.player.curated_tracks(),
                                     self.player.section_lines(), self.player.percussion_lanes(),
                                     read_percussion_tracks_or_none(paths.percussion_tracks_file),
                                     read_track_names(paths))
        # The vocals and the drums are transcribed in their children (lead vocals, pieces): the chip names the parent
        # track.
        notes = tuple(part for part in TOP_LEVEL_ORDER
                      if part in parts_with_notes or not parts_with_notes.isdisjoint(CHILDREN_OF.get(part, ())))
        self.chips.set_work(self.tree, notes, has_score)
        self._set_available(has_mixer(self.tree, self.player.curated_tracks()))
        self.paths = paths
        if not self.is_available():
            return
        self._is_play_along_possible = can_play_along(self.tree)
        self.control.set_possible(self._is_play_along_possible)
        self.panel.set_play_along_possible(self._is_play_along_possible)
        if not self._is_play_along_possible and self.player.mix_state().is_your_part_enabled:
            self.player.set_play_along(False)
        state = self.player.mix_state()
        self.panel.set_tree(self.tree, tuple(state.expanded), self.player.curated_tracks(),
                            self.player.splittable_sections())
        self.panel.curation_section.set_sensitivity_busy(self.player.is_recurating())
        self.panel.set_optimize_state(OPTIMIZE_READY if self.player.is_optimized() else OPTIMIZE_IDLE)
        self.popover.set_contents(self.tree, load_catalog())
        if state.your_part.track is not None and state.your_part.track not in track_ids(self.tree):
            self.player.set_my_part(None)
            return
        self._on_mix_state_changed(state)

    def close_work(self) -> None:
        self.popover.hide()
        self.paths = None
        self.player.close_mix()

    def is_available(self) -> bool:
        return self._is_available

    def _set_available(self, is_available: bool) -> None:
        self._is_available = is_available
        self.control.setVisible(is_available)
        if not is_available:
            self.popover.hide()
        self.availability_changed.emit(is_available)

    def checked_state(self, action_id: str) -> bool | None:
        """State of the checkable mixer actions (palette); None if the action is not from here or is not checkable."""
        if action_id not in MIX_CHECKED_ACTIONS:
            return None
        if not self.is_available():
            return False
        state = self.player.mix_state()
        if action_id == "toggle_play_along":
            return state.is_your_part_enabled
        return active_preset(state) == MIX_CHECKED_ACTIONS[action_id]

    # Estado

    def _on_mix_state_changed(self, state: MixState) -> None:
        if self.paths is None or not self.is_available():
            return
        self.panel.apply_state(state)
        self._show_sources()
        self._show_click()
        node = find_node(self.tree, state.your_part.track) if state.your_part.track is not None else None
        self.control.apply(state,
                           functools.partial(your_part_name, self.tree, state.your_part.track,
                                             state.your_part.instrument),
                           node_icon(node) if node is not None and node.unit is not None else None)
        self.popover.apply(state)
        self.state_changed.emit()

    # Other curation

    def decide_curation(self, key: str, action: str, choice: str | None = None) -> None:
        """A decision of the Tracks panel about what was found in Other. An answer carries the catalog instrument with
        that name, if it exists. Splitting a family queues the transcription of its instruments that have no notes yet,
        so their parts and lanes fill without another click."""
        instrument = instrument_for_choice(choice) if action == "answer" and choice else None
        self.player.record_curation(key, action, choice, instrument)
        curated = self.player.curated_tracks()
        unit = curated.unit(key) if curated is not None and action == "split" else None
        if unit is None or not unit.is_split:
            return
        for member in unit.members:
            if member.key not in self._parts_with_notes:
                self.transcribe_requested.emit(member.key)

    def rename_track(self, track: str, name: TrackName | None) -> None:
        """The name the person gave a track in its row or its lane, or None to give it back its own: saved in work.json
        (`track_names`) and the tracks are built again with it. `track_renamed` lets the work view follow it in the
        parts, the lanes, the viewers and the MIDI sound."""
        if self.paths is None:
            return
        try:
            record_track_name(self.paths, track, name)
        except CodedError as error:
            logger.error("Could not save the name of the track %s in %s: %s", track, self.paths.root, error.info)
            self.message_posted.emit(error_text(error.info))
            return
        self._show_work(self.paths, self._parts_with_notes, self._has_score)
        self.track_renamed.emit(track)

    def answer_split_question(self, is_split: bool) -> None:
        """The answer to the one question per work of the "Ask once" mode: it splits (and queues the transcription of
        the instruments with no notes yet) or joins every group the rule would have split."""
        curated = self.player.curated_tracks()
        if curated is None:
            return
        units = curated.split_question()
        self.player.record_curation_decisions([(unit.key, "split" if is_split else "join") for unit in units])
        if not is_split:
            return
        curated = self.player.curated_tracks()
        for unit in units:
            current = curated.unit(unit.key) if curated is not None else None
            for member in (current.shown()[1:] if current is not None else ()):
                if not member.children and member.key not in self._parts_with_notes:
                    self.transcribe_requested.emit(member.key)

    def palette_commands(self) -> list[PaletteCommand]:
        """The curation decisions that can be taken now, for the command palette: the same as the menu of each row, the
        questions and the discarded ones of the Tracks panel."""
        if self.paths is None or not self.is_available():
            return []
        return [PaletteCommand(f"curation:{command.action}:{command.key}:{command.choice or ''}", command.palette_text,
                               translated(TRACKS),
                               lambda command=command: self.decide_curation(command.key, command.action,
                                                                            command.choice))
                for command in self.panel.curation_commands()]

    def _on_curation_changed(self) -> None:
        """The curation changed: the tracks of the panel and of Play along are rebuilt with the new units."""
        if self.paths is None or not self.is_available():
            return
        self._show_work(self.paths, self._parts_with_notes, self._has_score)
        self.curation_changed.emit()

    # Actions (buttons, shortcuts and palette)

    def explain_unavailable(self) -> None:
        self.message_posted.emit(self.tr("This work has a single track: Separate instruments in the Work panel to "
                                         "get the mixer and Play along."))

    def _is_blocked(self) -> bool:
        """The mixer actions (shortcuts and palette) in a work without a mixer say why they do nothing."""
        if self.is_available():
            return False
        self.explain_unavailable()
        return True

    def _is_play_along_blocked(self) -> bool:
        """The Play along actions in a work with a mixer but a single kept track say why they do nothing."""
        if self._is_blocked():
            return True
        if self._is_play_along_possible:
            return False
        self.message_posted.emit(play_along_unavailable_text())
        return True

    def request_preset(self, preset: MixPreset) -> None:
        if self._is_blocked() or (preset != MixPreset.ALL and self._is_play_along_blocked()):
            return
        state = self.player.mix_state()
        if preset != MixPreset.ALL and state.your_part.track is None:
            self.panel.apply_state(state)
            self.message_posted.emit(self.tr("Choose your part first."))
            self.show_panel()
            return
        self.player.apply_preset(preset)

    def set_enabled(self, is_enabled: bool) -> None:
        if self._is_play_along_blocked():
            return
        state = self.player.mix_state()
        if is_enabled and state.your_part.track is None:
            self.control.apply(state,
                               functools.partial(your_part_name, self.tree, state.your_part.track,
                                                 state.your_part.instrument))
            self.show_panel()
            return
        self.player.set_play_along(is_enabled)

    def toggle_enabled(self) -> None:
        """Y shortcut: turns Play along on or off; without a chosen part it opens the panel to choose it."""
        if self._is_play_along_blocked():
            return
        self.set_enabled(not self.player.mix_state().is_your_part_enabled)

    def choose_part(self, choice: PartChoice) -> None:
        if self._is_play_along_blocked():
            return
        if choice.track is None:
            self.player.set_play_along(False)
        self.player.set_my_part(choice.track, choice.instrument)

    def show_panel(self) -> None:
        if self._is_play_along_blocked():
            return
        anchor = self.control.part_button
        if not anchor.isVisible():
            self.page_requested.emit("tracks")
            anchor = self.panel.presets
        self.popover.popup_below(anchor)

    # Undo and redo: M, S, volumes, shortcuts and Play along, only within the session.

    def can_undo(self) -> bool:
        return self.is_available() and self.player.can_undo_mix()

    def can_redo(self) -> bool:
        return self.is_available() and self.player.can_redo_mix()

    def undo(self) -> bool:
        """Goes back to the mixer state before the last change and says so (the panel may be closed)."""
        if not self.can_undo() or not self.player.undo_mix():
            return False
        self.message_posted.emit(self.tr("Mixer change undone"))
        return True

    def redo(self) -> bool:
        if not self.can_redo() or not self.player.redo_mix():
            return False
        self.message_posted.emit(self.tr("Mixer change redone"))
        return True

    def _show_midi_loading(self) -> None:
        done, total = self.player.midi_loading_progress()
        self.panel.set_midi_loading(self.player.midi_loading_tracks(), done, total)

    def _show_sources(self) -> None:
        if self.paths is None or not self.is_available():
            return
        midi_count, track_count = self.player.midi_track_count()
        self.panel.set_sources(midi_count, track_count, self.player.sung_track_count(),
                               not self.player.is_original_active())

    def optimize(self) -> None:
        """Renders the current mix: the job shows in the jobs panel and when it ends the optimized file sounds.
        """
        if self._is_blocked():
            return
        self.panel.set_optimize_state(OPTIMIZE_RUNNING)
        if not self.player.start_optimize():
            self.panel.set_optimize_state(OPTIMIZE_IDLE)
            if self.player.is_transcription_wanted() or self.player.needs_line_fallback():
                self.message_posted.emit(self.tr("Optimize works with the recorded tracks: switch to Original to use "
                                                 "it."))
            elif self.player.is_original_playback():
                self.message_posted.emit(self.tr("Nothing to optimize: the original recording is playing."))
            else:
                self.message_posted.emit(self.tr("The tracks are still loading: try Optimize again in a moment."))
        elif self.player.is_optimized():
            self.panel.set_optimize_state(OPTIMIZE_READY)

    def _on_optimize_invalidated(self) -> None:
        self.panel.set_optimize_state(OPTIMIZE_INVALIDATED)
        self.message_posted.emit(self.tr("The mix changed: the optimized file no longer matches."))
