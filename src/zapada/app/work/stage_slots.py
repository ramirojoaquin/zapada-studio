"""The slots of the stage: which viewer and which part each one shows, the Viewer and
Part menus, split, close, "Back to my part" and the transcription of a part on request.

This class decides; the stage (`stage.Stage`) shows and the work view puts the notes in each viewer (it listens to
`slots_changed`) and saves the view of each work.
"""
from __future__ import annotations

import inspect
import logging
import weakref
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtWidgets import QWidget

from zapada.app.mixer.lane_transcription import LaneNotes, LaneTranscription, read_lane_transcription
from zapada.app.mixer.notes_button import NotesStatus, TrackTranscription
from zapada.app.tasks.error_messages import exception_text
from zapada.app.tasks.jobs import Job, JobQueue, JobStatus
from zapada.app.ui import theme
from zapada.app.ui.live_text import on_language_change, translate
from zapada.app.ui.track_visuals import instrument_icon, track_label
from zapada.app.viewers.viewer_catalog import (
    PIANO_VIEWER,
    ROLL_VIEWER,
    default_slots,
    find_instrument,
    is_main_part,
    is_pitched_instrument,
    is_read_as_instrument,
    native_viewer,
    opens_in_own_viewer,
    read_as_groups,
    read_as_viewer,
    resolve_part,
    split_viewer,
    user_track,
    viewer_block_reason,
    viewer_choices,
    viewer_instrument,
)
from zapada.app.viewers.viewer_menus import (
    PartMenu,
    PartRowState,
    PartTitleState,
    ReadAsMenu,
    StagePartChoice,
    ViewerMenu,
    instrument_name,
    part_icon,
    viewer_icon,
    viewer_label,
)
from zapada.app.work.stage import PIANO_PARTS, Stage
from zapada.audio.instrument_sounds import missing_sound_pack
from zapada.audio.track_tree import TrackNode, TreeRow, read_work_tracks, tree_rows, walk
from zapada.errors import CodedError, ErrorInfo
from zapada.works.parts import REASON_DERIVED, REASON_GROUP, Part, available_parts, mix_part, part_tree_rows
from zapada.works.pipeline import TRACK_TRANSCRIPTION_STAGE, TRACKS_TRANSCRIPTION_STAGE
from zapada.works.view_state import DEFAULT_STAGE_SLOTS, MAX_STAGE_SLOTS, StageSlot
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)


def weak_callable[**P, T](function: Callable[P, T], default: T) -> Callable[P, T]:
    """Calls `function` without keeping its owner alive when it is a bound method; once the owner is gone it returns
    `default`."""
    if not inspect.ismethod(function):
        return function
    reference = weakref.WeakMethod(function)

    def call(*args: P.args, **kwargs: P.kwargs) -> T:
        method = reference()
        return default if method is None else method(*args, **kwargs)

    return call


class StageSlots(QObject):
    """What each slot of the stage shows and what the person asks for from the header and the bars."""

    slots_changed = Signal()
    bars_refreshed = Signal()
    split_moved = Signal()
    stage_task_requested = Signal(str)
    message_posted = Signal(str)
    part_toggle_requested = Signal(str)
    # The parts were read again (`parts`): whether the work is of a solo instrument may have changed.
    parts_refreshed = Signal()
    # A track is read as another instrument (View as): the viewer and its instrument, so the work view sets the
    # instrument option of that viewer, and the view is saved.
    read_as_applied = Signal(str, str)
    read_as_changed = Signal()
    read_as_track_chosen = Signal(str)  # a lane's "View as": the track to open in the viewer of its instrument

    def __init__(self, stage: Stage, queue: JobQueue, play_along_track: Callable[[], str | None],
                 work_title: Callable[[], str], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.stage = stage
        self.queue = queue
        # Methods of the owner view: through a weak reference, so as not to close a cycle with it (the closed view is
        # freed at once, without waiting for the garbage collector).
        self.play_along_track = weak_callable(play_along_track, None)
        self.work_title = weak_callable(work_title, "")
        self.work_root: Path | None = None
        # View as: track -> instrument id (view.json `stage.read_as`).
        self.read_as: dict[str, str] = {}
        self.parts: list[Part] = []
        # The parts in the tree of the Tracks panel, as the Part menu lists them (read with the parts).
        self.part_tree: tuple[TreeRow, ...] = ()
        self.part_nodes: dict[str, TrackNode] = {}
        # The part opened from the multitrack: the top viewer carries the breadcrumb "All parts › Part".
        self.open_part_track = ""
        # True while the app (not the person) changes the viewers: it must not bring the stage up.
        self.is_automatic_change = False
        self.part_menu = PartMenu(stage)
        self.viewer_menu = ViewerMenu(stage)
        self.read_as_menu = ReadAsMenu(stage)
        self.read_as_menu.instrument_chosen.connect(self._on_read_as_chosen)
        self._menu_viewer: str | None = None
        self._menu_track = ""
        self.part_menu.part_chosen.connect(lambda track: self.choose_part(self._menu_viewer, track))
        self.part_menu.transcribe_requested.connect(self.transcribe)
        self.viewer_menu.viewer_chosen.connect(lambda viewer: self.choose_viewer(viewer, self._menu_viewer))
        self.viewer_menu.part_toggled.connect(self.part_toggle_requested)
        stage.viewer_restore_requested.connect(lambda: self.show_viewer_menu(anchor=stage.viewer_restore_button))
        stage.part_menu_requested.connect(self.show_part_menu)
        stage.viewer_menu_requested.connect(self.show_viewer_menu)
        stage.back_to_my_part_requested.connect(self.back_to_my_part)
        stage.transcribe_requested.connect(self._transcribe_viewer_part)
        stage.split_requested.connect(self.toggle_split)
        stage.viewer_close_requested.connect(self.close_viewer)
        stage.split_moved.connect(self.split_moved)
        queue.job_added.connect(self._on_queue_changed)
        queue.job_finished.connect(self._on_queue_changed)
        on_language_change(stage, self.refresh_bars)

    @property
    def slots(self) -> tuple[StageSlot, ...]:
        return self.stage.slots

    def open_work(self, root: Path, slots: tuple[StageSlot, ...] | None, read_as: dict[str, str] | None = None) -> None:
        """Opens the stage of a work with its saved viewers, or (None: no saved view) those of `default_slots`, and
        the instrument each track is read as."""
        self.work_root = Path(root)
        self.read_as = {track: instrument for track, instrument in (read_as or {}).items()
                        if is_read_as_instrument(instrument)}
        self.refresh_parts()
        self.stage.set_slots(slots if slots is not None else default_slots(self.parts))
        self.refresh_bars()

    def follow_solo_part(self) -> None:
        """A work without a saved view whose solo instrument is known now (its transcription ended while it was open)
        moves from the piano to that instrument's viewer; a stage the user already changed stays."""
        if self.slots == DEFAULT_STAGE_SLOTS:
            self.is_automatic_change = True
            try:
                self.set_slots(default_slots(self.parts))
            finally:
                self.is_automatic_change = False

    def refresh_parts(self) -> None:
        """Reads the parts of the work again (when it opens and when a job that changes their notes ends)."""
        if self.work_root is None:
            self.parts = []
        else:
            try:
                self.parts = available_parts(self.work_root, with_groups=True)
                self.part_tree = part_tree_rows(self.work_root, self.parts)
                self.part_nodes = {node.id: node for node in walk(read_work_tracks(self.work_root).tree)}
            except CodedError as error:
                logger.error("Could not read the parts of %s: %s", self.work_root, error)
                self.message_posted.emit(self.tr("Could not read the parts of this work: {error}").format(
                    error=exception_text(error)))
                self.parts = [mix_part(WorkPaths(self.work_root))]
        self.parts_refreshed.emit()

    def refresh_parts_with_new_notes(self) -> bool:
        """Reads the parts again if one without notes already has its file (transcribe-tracks ends part by part, before
        the whole job ends). True if something changed."""
        if self.work_root is None:
            return False
        paths = WorkPaths(self.work_root)
        if not any(not part.has_notes and paths.notes_file(part.notes_source).is_file() for part in self.parts):
            return False
        self.refresh_parts()
        return True

    def find_part(self, track: str) -> Part | None:
        """The part of the work with that track; None if the work does not have it (any more)."""
        return next((part for part in self.parts if part.track == track), None)

    def part_of(self, viewer: str) -> Part | None:
        """The part the viewer `viewer` shows (the user's one if the viewer is not on the stage)."""
        slot = next((slot for slot in self.slots if slot.viewer == viewer), StageSlot(viewer))
        return resolve_part(self.parts, slot, self.play_along_track())

    def missing_sound_packs(self) -> list[str]:
        """The sound packs (ids) the parts on the stage would sound with, read as they are, and are not downloaded."""
        packs = []
        for slot in self.slots:
            part = self.part_of(slot.viewer)
            pack = None if part is None else missing_sound_pack(
                self.read_as.get(part.track, viewer_instrument(part)), part.family)
            if pack is not None and pack.id not in packs:
                packs.append(pack.id)
        return packs

    def my_track(self) -> str:
        return user_track(self.parts, self.play_along_track())

    # Position changes.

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
        """The viewer chosen in the Viewer menu replaces the one of the slot where the menu opened (the top one from the
        header); without viewers on the stage, it takes the first slot."""
        slots = list(self.slots)
        if not slots:
            self.set_slots([StageSlot(viewer)])
            return
        position = self._position_of(current)
        slots[position] = StageSlot(viewer, slots[position].part)
        self.set_slots(slots)

    def viewer_of_part(self, part: Part) -> str:
        """The viewer a part opens in: the one of the instrument it is read as (View as) or its own."""
        return read_as_viewer(self.read_as.get(part.track, viewer_instrument(part)))

    def _apply_read_as(self, track: str) -> None:
        """Tells the work view to set the instrument option of the viewer the track is read as."""
        instrument = self.read_as.get(track)
        if instrument:
            self.read_as_applied.emit(read_as_viewer(instrument), instrument)

    def read_as_instrument(self, viewer: str | None) -> str:
        """The instrument the part of a viewer is read as: the chosen one or that of the part."""
        part = self.part_of(viewer) if viewer else None
        if part is None:
            return viewer_instrument(None)
        return self.read_as.get(part.track, viewer_instrument(part))

    def choose_read_as(self, viewer: str | None, instrument_id: str) -> None:
        """"View as" of a viewer bar: the part of that slot is read as `instrument_id`, in the own viewer of that
        instrument (if it is already in the other slot, that one takes the part). The choice is saved per track."""
        part = self.part_of(viewer) if viewer else None
        if part is None or not is_read_as_instrument(instrument_id):
            return
        if instrument_id == viewer_instrument(part):
            self.read_as.pop(part.track, None)
        else:
            self.read_as[part.track] = instrument_id
        target = read_as_viewer(instrument_id)
        stored = "" if part.track == self.my_track() else part.track
        slots = list(self.slots) or [StageSlot(target, stored)]
        position = self._position_of(viewer)
        others = [slot for index, slot in enumerate(slots) if index != position]
        if target in [slot.viewer for slot in others]:
            slots = [StageSlot(slot.viewer, stored) if slot.viewer == target else slot for slot in others]
        else:
            slots[position] = StageSlot(target, stored)
        self.read_as_applied.emit(target, instrument_id)
        self.set_slots(slots)
        self.refresh_bars()
        self.read_as_changed.emit()

    def _on_read_as_chosen(self, instrument_id: str) -> None:
        if self._menu_track:
            self.choose_track_read_as(self._menu_track, instrument_id)
        else:
            self.choose_read_as(self._menu_viewer, instrument_id)

    def choose_track_read_as(self, track: str, instrument_id: str) -> None:
        """"View as" of a lane header: the track is read as `instrument_id` (saved per track) and opens in the viewer of
        that instrument."""
        part = self.find_part(track)
        if part is None or not is_read_as_instrument(instrument_id):
            return
        if instrument_id == viewer_instrument(part):
            self.read_as.pop(track, None)
        else:
            self.read_as[track] = instrument_id
        self.read_as_changed.emit()
        self.read_as_track_chosen.emit(track)

    def show_track_read_as_menu(self, track: str, point: QPoint) -> None:
        """The "View as" menu of a lane header, under its button."""
        part = self.find_part(track)
        if part is None:
            return
        self._menu_track = track
        self.read_as_menu.set_groups(read_as_groups(), self.read_as.get(track, viewer_instrument(part)))
        self.read_as_menu.popup(point)

    def show_read_as_menu(self, viewer: str | None = None, anchor: QWidget | None = None) -> None:
        self._menu_track = ""
        self._menu_viewer = viewer if viewer is not None else (self.slots[0].viewer if self.slots else None)
        self.read_as_menu.set_groups(read_as_groups(), self.read_as_instrument(self._menu_viewer))
        self.read_as_menu.popup(self._anchor_point(anchor, self._menu_viewer))

    def choose_part(self, viewer: str | None, track: str) -> None:
        """The part chosen in the Part menu; if the viewer does not suit it (the drums on the piano), it moves to its
        native viewer. Choosing the own part leaves it as "my part" (it follows Play along)."""
        part = self.find_part(track)
        if part is None:
            return
        stored = "" if track == self.my_track() else track
        slots = list(self.slots) or [StageSlot(self.viewer_of_part(part))]
        position = self._position_of(viewer)
        target = slots[position].viewer
        if track in self.read_as:
            # A part read as another instrument opens in the viewer of that instrument.
            target = self.viewer_of_part(part)
            self._apply_read_as(track)
        elif opens_in_own_viewer(part) or viewer_block_reason(target, viewer_instrument(part)):
            native = native_viewer(viewer_instrument(part))
            if native not in [slot.viewer for index, slot in enumerate(slots) if index != position]:
                target = native
        slots[position] = StageSlot(target, stored)
        self.set_slots(slots)

    def follow_renamed_part(self, track: str) -> None:
        """A track renamed to another instrument: each slot showing it in a viewer that no longer suits it (a flute
        renamed to congas on the winds viewer) moves to the viewer of its new instrument, if no other slot has it."""
        part = self.find_part(track)
        if part is None:
            return
        slots = list(self.slots)
        for position, slot in enumerate(slots):
            shown = self.part_of(slot.viewer)
            if shown is None or shown.track != track or track in self.read_as:
                continue
            native = self.viewer_of_part(part)
            if slot.viewer != native and native not in [other.viewer for other in slots]:
                slots[position] = StageSlot(native, slot.part)
        self.set_slots(slots)

    def back_to_my_part(self, viewer: str | None = None) -> None:
        slots = list(self.slots)
        if not slots:
            return
        position = self._position_of(viewer)
        slots[position] = StageSlot(slots[position].viewer)
        self.set_slots(slots)

    def toggle_split(self) -> None:
        """Split adds a second viewer with the same part as the first one; with 2, it closes the bottom one."""
        slots = list(self.slots)
        if len(slots) >= MAX_STAGE_SLOTS:
            self.set_slots(slots[:1])
        elif slots:
            part = self.part_of(slots[0].viewer)
            instrument = viewer_instrument(part)
            self.set_slots([*slots, StageSlot(split_viewer(self.slots, instrument), slots[0].part)])
        else:
            self.set_slots([StageSlot(split_viewer(()))])

    def close_viewer(self, viewer: str) -> None:
        self.set_slots([slot for slot in self.slots if slot.viewer != viewer])

    def show_viewer(self, viewer: str, part: str = "") -> None:
        """Puts a viewer on the stage: if it is already there, nothing changes; if there is room, it is added below;
        otherwise it replaces the bottom one."""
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
        """Opens a part of the multitrack: on top in its native viewer and, if the stage was split, below in the viewer
        Split adds, both with that part, always saved with its track (it does not follow Play along). False if the
        work does not have that part."""
        part = self.find_part(track)
        if part is None:
            return False
        self._apply_read_as(track)
        slots = [StageSlot(self.viewer_of_part(part), track)]
        if len(self.slots) > 1:
            slots.append(StageSlot(split_viewer(tuple(slots), self.read_as.get(track, viewer_instrument(part))), track))
        self.open_part_track = track
        self.set_slots(slots)
        self.refresh_bars()
        return True

    def close_part(self) -> None:
        self.open_part_track = ""
        self.refresh_bars()

    def show_part_in_its_viewer(self, track: str) -> bool:
        """The notes button of a track: the part on top, in its native viewer. False if the
        work does not have that part."""
        part = self.find_part(track)
        if part is None:
            return False
        viewer = self.viewer_of_part(part)
        self._apply_read_as(track)
        stored = "" if track == self.my_track() else track
        others = [slot for slot in self.slots if slot.viewer != viewer]
        self.set_slots([StageSlot(viewer, stored), *others][:MAX_STAGE_SLOTS])
        return True

    # Menus.

    def _anchor_point(self, anchor: QWidget | None, viewer: str | None) -> QPoint:
        if anchor is None and viewer in self.stage.panes and self.stage.panes[viewer].isVisible():
            anchor = self.stage.panes[viewer].bar.viewer_button
        if anchor is None:
            return self.stage.mapToGlobal(QPoint(self.stage.width() // 2, 0))
        return anchor.mapToGlobal(QPoint(0, anchor.height()))

    def show_viewer_menu(self, viewer: str | None = None, anchor: QWidget | None = None) -> None:
        """The Viewer menu of the slot of `viewer` (the top one if None)."""
        self._menu_viewer = viewer if viewer is not None else (self.slots[0].viewer if self.slots else None)
        part = self.part_of(self._menu_viewer) if self._menu_viewer else resolve_part(
            self.parts, StageSlot(""), self.play_along_track())
        others = tuple(slot.viewer for slot in self.slots if slot.viewer != self._menu_viewer)
        self.viewer_menu.set_choices(viewer_choices(viewer_instrument(part), others),
                                     self._menu_viewer,
                                    self._stage_part_choices())
        if self._menu_viewer and self.can_read_as(self._menu_viewer):
            # "View as" is part of the viewer chip: the part read as any instrument, in that instrument's viewer.
            self._menu_track = ""
            self.read_as_menu.set_groups(read_as_groups(), self.read_as_instrument(self._menu_viewer))
            self.viewer_menu.add_read_as(self.read_as_menu)
        self.viewer_menu.popup(self._anchor_point(anchor, self._menu_viewer))

    def can_read_as(self, viewer: str) -> bool:
        """The part of a viewer can be read as another instrument: it has pitches."""
        part = self.part_of(viewer)
        return part is not None and is_pitched_instrument(viewer_instrument(part))

    def _stage_part_choices(self) -> tuple[StagePartChoice, ...]:
        """The parts of the stage the Viewer menu can show or hide: the video and, if the piano viewer is the one of the
        menu, its keyboard and its notes."""
        parts = ["video", *(PIANO_PARTS if self._menu_viewer == PIANO_VIEWER else ())]
        return tuple(StagePartChoice(part, self.stage.visible_parts[part]) for part in parts)

    def part_rows(self, viewer: str | None) -> list[PartRowState | PartTitleState]:
        """The rows of the Part menu: every part in the tree of the Tracks panel, with the families that are not parts
        as titles."""
        current = self.part_of(viewer) if viewer else None
        by_track = {part.track: part for part in self.parts}
        tree = self.part_tree
        if {row.track for row in tree if not row.is_title} != set(by_track):
            tree = tree_rows((), list(by_track))
        return [PartTitleState(row.track, row.depth, self.part_nodes.get(row.track)) if row.is_title else
                PartRowState(by_track[row.track], current is not None and row.track == current.track,
                             self._is_transcribing(by_track[row.track]), row.depth) for row in tree]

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
        """The state of the notes of the part by its own job and the transcribe-tracks of the work."""
        tracks_job = None if self.work_root is None else self.queue.last_job(self.work_root,
                                                                             TRACKS_TRANSCRIPTION_STAGE)
        return read_lane_transcription(part, self.last_job(part), tracks_job)

    def transcriptions(self) -> dict[str, TrackTranscription]:
        """The state of the notes button of each part in the Tracks panel: with notes, transcribing with its
        progress, the error of the last attempt, transcribable, or why not."""
        states = {}
        for part in self.parts:
            job = self.last_job(part)
            if job is not None and job.is_active:
                states[part.track] = TrackTranscription(NotesStatus.TRANSCRIBING, job.overall_fraction()
                                                        if job.status == JobStatus.RUNNING else None)
            elif part.has_notes:
                states[part.track] = TrackTranscription(NotesStatus.HAS_NOTES)
            elif part.reason in (REASON_GROUP, REASON_DERIVED):
                # A group (or a part read from another track) has the notes of its tracks, never a job of its own: it
                # stays "No notes yet" until they have them.
                continue
            elif not part.can_transcribe:
                states[part.track] = TrackTranscription(NotesStatus.BLOCKED, error=ErrorInfo(
                    part.reason, {"track": track_label(part)}))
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

    def _on_queue_changed(self, job: Job) -> None:
        if self.work_root is not None and job.work_root == self.work_root and self.part_menu.isVisible():
            self.part_menu.set_rows(self.part_rows(self._menu_viewer))

    def transcribe(self, track: str) -> None:
        """"Transcribe" of the Part menu: the separated track queues transcribe-track with its instrument (it shows in
        the jobs panel with its progress, its log and Cancel); the piano and the mix run their pipeline step."""
        part = self.find_part(track)
        if part is None or self.work_root is None or not part.can_transcribe:
            return
        if self._is_transcribing(part):
            self.message_posted.emit(self.tr("{part} is already being transcribed: follow it in the Jobs panel").format(
                part=track_label(part)))
            return
        if part.stage == TRACK_TRANSCRIPTION_STAGE:
            self.queue.enqueue_track_transcription(self.work_root, track, part.instrument, track_label(part),
                                                   self.work_title(), instrument_choice=part.instrument_choice)
        else:
            self.stage_task_requested.emit(part.stage)
        self.message_posted.emit(self.tr("Transcribing {part}: follow it in the Jobs panel").format(
            part=track_label(part)))

    def _transcribe_viewer_part(self, viewer: str) -> None:
        part = self.part_of(viewer)
        if part is not None:
            self.transcribe(part.track)

    # Bars.

    def refresh_empty_states(self) -> None:
        """The card over each viewer whose part has no notes: "No notes yet for this part" with Transcribe, or the
        progress of its transcription."""
        for slot in self.slots:
            part = resolve_part(self.parts, slot, self.play_along_track())
            card = self.stage.panes[slot.viewer].empty_notice
            if part is None or is_main_part(part) or part.has_notes:
                card.show_state("", False)
                continue
            state = self.lane_transcription(part)
            if state.state == LaneNotes.RUNNING:
                card.show_state(self.tr("Transcribing... {percent} %").format(percent=round(state.fraction * 100)),
                                False)
            elif self._is_transcribing(part):
                card.show_state(self.tr("Waiting to transcribe..."), False)
            else:
                card.show_state(self.tr("No notes yet for this part"), part.can_transcribe)

    @staticmethod
    def _viewer_name(viewer: str, part: Part | None) -> str:
        """The roll that reads a track of no known instrument is named "Notes": it is not a roll of a family but the
        notes of that track, which "View as" can read as any sheet."""
        if viewer == ROLL_VIEWER and part is not None and not part.is_group and part.instrument is None:
            return translate("Viewers", "Notes")
        return viewer_label(viewer)

    def refresh_bars(self) -> None:
        """Part, viewer and "Back to my part" in the bar of each viewer; then it tells (`bars_refreshed`) so the view
        rebuilds what depends on the part of each viewer (Sensitivity and Engine)."""
        for index, slot in enumerate(self.slots):
            bar = self.stage.panes[slot.viewer].bar
            part = resolve_part(self.parts, slot, self.play_along_track())
            if part is not None:
                bar.set_part(track_label(part), part_icon(part))
            if part is not None and part.track in self.read_as:
                # Read as another instrument: the viewer chip names that instrument ("Bass in Flute").
                read_as = self.read_as[part.track]
                read_as_family = find_instrument(read_as).family if find_instrument(read_as) else "generic"
                bar.set_viewer(instrument_name(read_as), instrument_icon(read_as, read_as_family, theme.TEXT))
            else:
                bar.set_viewer(self._viewer_name(slot.viewer, part), viewer_icon(slot.viewer))
            is_crumbs = bool(self.open_part_track) and index == 0
            bar.set_crumbs(is_crumbs)
            bar.set_back_visible(bool(slot.part) and slot.part != self.my_track())
        self.refresh_empty_states()
        self.bars_refreshed.emit()
