"""The user's edits in the work view: hands of the notes, markers, bars, saved loops and the alignment of the
keyboard, with the undo shared with the mixer."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QInputDialog, QMenu

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.player.transport import format_precise_time
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui.live_text import bind_text, translate
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.piano.hand_editing import HandEditor
from zapada.app.work.undo_order import UndoOrder
from zapada.errors import ErrorInfo
from zapada.instruments.keyboard_geometry import ManualAlignment

if TYPE_CHECKING:
    from zapada.app.work.work_view_host import WorkViewHost
else:
    WorkViewHost = object

logger = logging.getLogger(__name__)

# The histories that share Ctrl+Z: the hands of the notes, the mixer and the anchors of the score.
HANDS_HISTORY = "hands"
MIX_HISTORY = "mix"
SYNC_HISTORY = "sync"


class WorkEditingMixin(WorkViewHost):
    """The edits of WorkView: what the user changes in the work by hand."""

    def _init_editing_state(self) -> None:
        """Note selection and hand correction: the editor belongs to this view and the roll, the falling notes and
        the selection bar share it."""
        self.hand_editor = HandEditor(self)
        self.undo_order = UndoOrder({HANDS_HISTORY: self.hand_editor, MIX_HISTORY: self.mix,
                                     SYNC_HISTORY: self.score_view})
        self.hand_menu = QMenu(self)
        for text, handler in (
                (lambda: translate("WorkView", "Move to left hand"), lambda: self.move_selection_to_hand(HAND_LEFT)),
                (lambda: translate("WorkView", "Move to right hand"), lambda: self.move_selection_to_hand(HAND_RIGHT)),
                (lambda: translate("WorkView", "Swap hands"), self.swap_selection_hands)):
            action = self.hand_menu.addAction("")
            bind_text(action, text)
            action.triggered.connect(handler)

    def _connect_editing_signals(self) -> None:
        self.roll.set_editor(self.hand_editor)
        self.falling.set_editor(self.hand_editor)
        bar = self.stage.selection_bar
        bar.left_requested.connect(lambda: self.move_selection_to_hand(HAND_LEFT))
        bar.right_requested.connect(lambda: self.move_selection_to_hand(HAND_RIGHT))
        bar.swap_requested.connect(self.swap_selection_hands)
        bar.clear_requested.connect(self.hand_editor.clear)
        self.hand_editor.selection_changed.connect(self._update_selection_bar)
        self.hand_editor.hands_changed.connect(self._on_hands_changed)
        self.hand_editor.history_changed.connect(self._update_fingering_availability)
        self.hand_editor.save_failed.connect(lambda error: self.message_posted.emit(
            translate("WorkView", "Could not save the hand changes: {error}").format(error=error)))
        self.mix.edited.connect(self._note_mix_edit)
        self.score_view.sync_edited.connect(lambda: self.undo_order.note_edit(SYNC_HISTORY))
        self.score_view.sync_message.connect(self.message_posted)
        for widget in (self.roll, self.falling):
            widget.context_menu_requested.connect(self.hand_menu.popup)
        self.markers_panel.jump_requested.connect(self.controller.seek)
        self.markers_panel.add_requested.connect(self.add_marker_here)
        self.loops_panel.play_requested.connect(self.controller.play_loop)
        self.loops_panel.save_requested.connect(self.save_current_loop)
        strip = self.stage.keyboard_strip
        strip.mode_requested.connect(self.set_keyboard_mode)
        strip.align_toggled.connect(self.set_alignment_editing)
        strip.reset_requested.connect(self.reset_alignment)
        self.keyboard.alignment_changed.connect(self.stage.set_manual_alignment)
        self.keyboard.alignment_committed.connect(self._on_alignment_committed)
        self.keyboard.alignment_reset.connect(self.reset_alignment)

    def move_selection_to_hand(self, code: int) -> None:
        if self.hand_editor.move_selection(code):
            self.undo_order.note_edit(HANDS_HISTORY)

    def swap_selection_hands(self) -> None:
        if self.hand_editor.swap_selection():
            self.undo_order.note_edit(HANDS_HISTORY)

    def score_sync_palette_commands(self) -> list[PaletteCommand]:
        """The score sync actions for the palette, with the undo and redo of its anchors."""
        commands = self.score_view.sync_palette_commands()
        if not commands:
            return []
        group = translate("ScoreView", "Score sync")
        return [
            *commands,
            PaletteCommand("score_sync:undo", translate("ScoreView", "Undo the last anchor change"), group,
                           lambda: self.undo(SYNC_HISTORY)),
            PaletteCommand("score_sync:redo", translate("ScoreView", "Redo the last anchor change"), group,
                           lambda: self.redo(SYNC_HISTORY)),
        ]

    def _note_mix_edit(self) -> None:
        self.undo_order.note_edit(MIX_HISTORY)

    def undo(self, history: str | None = None) -> None:
        """Ctrl+Z: undoes the last change of the session, of the hands, the mixer or the score anchors (or the one of
        the history asked for from the palette)."""
        if self.undo_order.undo(history) is None:
            self.message_posted.emit(translate("WorkView", "Nothing to undo"))

    def redo(self, history: str | None = None) -> None:
        if self.undo_order.redo(history) is None:
            self.message_posted.emit(translate("WorkView", "Nothing to redo"))

    def hand_counts(self) -> tuple[int, int]:
        """Notes of the left and right hand in the source that can be corrected (0, 0 without one)."""
        index = self.hand_editor.index
        return index.hand_counts() if index is not None else (0, 0)

    def _update_fingering_availability(self) -> None:
        self.stage.roll_toolbar.set_has_hands(sum(self.hand_counts()) > 0)

    def _update_selection_bar(self) -> None:
        editor = self.hand_editor
        left, right = editor.selected_hand_counts()
        self.stage.selection_bar.set_selection(editor.count(), left, right)

    def _on_hands_changed(self) -> None:
        self.wait_session.rebuild()
        self._update_selection_bar()
        self.refresh_statistics()
        for widget in (*self.stage.visual_widgets(), self.stage.floating_keyboard.keyboard):
            widget.update()
        self.hands_changed.emit()

    def add_marker_here(self, is_label_asked: bool = False) -> None:
        if self.markers is None:
            return
        label = ""
        position = self.controller.current_time()
        if is_label_asked:
            label, accepted = QInputDialog.getText(self, translate("WorkView", "New marker"),
                                                   translate("WorkView", "Marker name:"))
            if not accepted:
                return
        marker = self.markers.add_marker(position, label.strip())
        self.markers_panel.select_marker(marker.id)
        self.message_posted.emit(
            translate("WorkView", "Marker added at {time}").format(time=format_precise_time(position)))

    def add_downbeat_here(self) -> None:
        if self.markers is None:
            return
        self.markers.add_downbeat(self.controller.current_time())

    def undo_downbeat(self) -> None:
        if self.markers is None:
            return
        if self.markers.undo_downbeat() is None:
            self.message_posted.emit(translate("WorkView", "There are no marked bars to undo."))

    def tap_next_measure(self) -> None:
        """Key D: marks the next measure of the staff viewer as starting now, only while its sync mode is on."""
        if not (self.score_view.isVisible() and self.score_view.is_syncing):
            self.message_posted.emit(translate("WorkView", "Turn on Sync in the staff viewer to mark the measures."))
            return
        self.score_view.tap_next_measure()

    def jump_previous_marker(self) -> None:
        target = None if self.markers is None else self.markers.previous_marker_time(self.controller.current_time())
        self.controller.seek(0.0 if target is None else target)

    def jump_next_marker(self) -> None:
        target = None if self.markers is None else self.markers.next_marker_time(self.controller.current_time())
        if target is not None:
            self.controller.seek(target)

    def save_current_loop(self) -> None:
        if self.markers is None:
            return
        if not self.controller.has_loop():
            self.message_posted.emit(translate("WorkView", "There is no A-B loop to save: set A and B with the L key."))
            return
        label, accepted = QInputDialog.getText(self, translate("WorkView", "Save loop"),
                                               translate("WorkView", "Loop name:"))
        if accepted:
            self.markers.add_loop(self.controller.loop_start, self.controller.loop_end, label.strip())
            self.sidebar.show_page("loops")

    def set_alignment_editing(self, is_editing: bool) -> None:
        """Aligning switches to manual mode, starting from what is shown; the handles stay on the keyboard."""
        if is_editing:
            self.show_part("keyboard")
            if self.view_settings.keyboard_mode != "manual":
                self.view_settings.manual_alignment = self.keyboard.current_alignment()
                self.stage.set_manual_alignment(self.view_settings.manual_alignment)
                self.set_keyboard_mode("manual")
        self.keyboard.set_alignment_editing(is_editing)
        self.stage.keyboard_strip.set_aligning(is_editing)
        if is_editing:
            self.message_posted.emit(translate("WorkView", "Drag the handles to align the keyboard with the video."))
        self.state_changed.emit()

    def _on_alignment_committed(self, alignment: ManualAlignment) -> None:
        self.view_settings.manual_alignment = alignment
        self.stage.set_manual_alignment(alignment)
        self._save_view_settings()

    def reset_alignment(self) -> None:
        self.view_settings.manual_alignment = None
        self.stage.set_manual_alignment(None)
        self.set_keyboard_mode("full")
        self.message_posted.emit(translate("WorkView", "Keyboard alignment reset to full width."))

    def _on_markers_error(self, error: ErrorInfo) -> None:
        self.message_posted.emit(error_text(error))
