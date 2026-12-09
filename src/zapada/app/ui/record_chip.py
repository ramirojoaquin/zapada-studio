"""El botón de grabar tomas, el mismo en el transporte y en la tira Tomas: punto rojo y "Grabar"; grabando se tiñe de
rojo y muestra el tiempo; sin poder grabar queda tenue pero se puede pulsar, y su tooltip dice por qué."""
from __future__ import annotations

from PySide6.QtCore import Qt

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, translate


def record_block_text(has_mix: bool, is_normal_speed: bool) -> str:
    """Por qué no se puede grabar ("" si se puede): grabar necesita las pistas separadas y la obra a 100 % sin transponer."""
    if not has_mix:
        return translate("RecordChip", "Recording needs the separated tracks of the work")
    if not is_normal_speed:
        return translate("RecordChip", "Recording needs the work at 100 % and not transposed. Click to go back to "
                                       "that and record.")
    return ""


class RecordChip(ChipButton):
    """Chip de grabar: marcado es grabando."""

    def __init__(self) -> None:
        super().__init__("", "ph.record", "", True)
        self.setObjectName("RecordTake")
        self._is_recording = False
        self._block_reason = ""
        self._elapsed_text = ""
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

    def set_elapsed_text(self, text: str) -> None:
        self._elapsed_text = text
        if self._is_recording:
            self.setText(text)

    def set_label_visible(self, is_visible: bool) -> None:
        """Con poco lugar queda el punto rojo; grabando muestra siempre el tiempo."""
        self._is_label_visible = is_visible
        self._refresh()

    def _paint_icon(self, color) -> None:
        self.setIcon(icon("ph.record", color, color, color))

    def _refresh(self) -> None:
        is_blocked = bool(self._block_reason) and not self._is_recording
        if self._is_recording:
            text = self._elapsed_text
        else:
            text = translate("RecordChip", "Record") if self._is_label_visible else ""
        self.setText(text)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._paint_icon(theme.TEXT_DISABLED if is_blocked else theme.DANGER)
        self.setProperty("blocked", is_blocked)
        self.style().unpolish(self)
        self.style().polish(self)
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
