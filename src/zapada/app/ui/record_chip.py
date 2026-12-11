"""The take record button, the same in the transport and in the Takes strip: red dot and "Record"; while recording it
turns red and shows the time; when it cannot record it is dim but can be pressed, and its tooltip says why."""
from __future__ import annotations

from PySide6.QtCore import Qt

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, set_property
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, translate


def record_block_text(has_mix: bool, is_normal_speed: bool) -> str:
    """Why it cannot record ("" if it can): recording needs the separated tracks and the work at 100 % without
    transposing."""
    if not has_mix:
        return translate("RecordChip", "Recording needs the separated tracks of the work")
    if not is_normal_speed:
        return translate("RecordChip", "Recording needs the work at 100 % and not transposed. Click to go back to "
                                       "that and record.")
    return ""


class RecordChip(ChipButton):
    """Record chip: checked means recording."""

    def __init__(self) -> None:
        super().__init__("", "ph.record", "", True)
        self.setObjectName("RecordTake")
        self._is_recording = False
        self._block_reason = ""
        self._elapsed_text = ""
        self._stop_label = ""
        self._is_label_visible = True
        self._paint_icon(theme.DANGER)
        bind_call(self, self._refresh)

    def set_recording(self, is_recording: bool) -> None:
        self._is_recording = is_recording
        self.blockSignals(True)
        self.setChecked(is_recording)
        self.blockSignals(False)
        self._refresh()

    def set_block_reason(self, reason: str) -> None:
        self._block_reason = reason
        self._refresh()

    def set_stop_label(self, text: str) -> None:
        """A word shown before the time while recording ("Stop"), for chips that sit where nothing else says that a
        click stops."""
        self._stop_label = text
        self._refresh()

    def set_elapsed_text(self, text: str) -> None:
        self._elapsed_text = text
        if self._is_recording:
            self.setText(self._recording_text())

    def set_label_visible(self, is_visible: bool) -> None:
        """With little room only the red dot remains; while recording it always shows the time."""
        self._is_label_visible = is_visible
        self._refresh()

    def _recording_text(self) -> str:
        return " ".join(part for part in (self._stop_label, self._elapsed_text) if part)

    def _paint_icon(self, color) -> None:
        self.setIcon(icon("ph.record", color, color, color))

    def _refresh(self) -> None:
        is_blocked = bool(self._block_reason) and not self._is_recording
        if self._is_recording:
            text = self._recording_text()
        else:
            text = translate("RecordChip", "Record") if self._is_label_visible else ""
        self.setText(text)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._paint_icon(theme.TEXT_DISABLED if is_blocked else theme.DANGER)
        set_property(self, "blocked", is_blocked)
        self.setToolTip(self._tooltip())

    def _tooltip(self) -> str:
        shortcut = tooltip_for(SHORTCUTS_BY_ID["toggle_take_recording"])
        if self._is_recording:
            reason = translate("RecordChip", "Stop recording and save the take")
        elif self._block_reason:
            reason = self._block_reason
        else:
            reason = translate("RecordChip", "Record yourself with the microphone while the work plays")
        return "\n".join((shortcut, reason))
