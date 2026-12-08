"""Afinación fina (COMP-03) en la barra de transporte: un chip con los cents y el La de referencia que abre un panel con
2 steppers. Los visores se mueven solo de a semitonos; esto afina el audio (los cents) o lo lleva a otro La (415 a 466
Hz, por ejemplo 432 o el barroco 415). Clic derecho en cada stepper lo devuelve a su valor; en el chip, los 2."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from zapada.app.player.pitch_speed import (
    DEFAULT_FINE_CENTS,
    DEFAULT_REFERENCE_HZ,
    MAX_FINE_CENTS,
    MAX_REFERENCE_HZ,
    MIN_FINE_CENTS,
    MIN_REFERENCE_HZ,
)
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, Stepper
from zapada.app.ui.live_text import bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click


def format_cents(cents: int) -> str:
    return f"+{cents}" if cents > 0 else str(cents)


class TuningPopup(QFrame):
    """Panel flotante con los 2 steppers; se cierra al hacer clic afuera."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("TuningPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cents_stepper = Stepper(lambda: translate("TuningControl", "Detune 1 cent down"),
                                     lambda: translate("TuningControl", "Detune 1 cent up"))
        self.cents_stepper.set_caption(lambda: translate("TuningControl", "Cents"))
        self.reference_stepper = Stepper(lambda: translate("TuningControl", "Reference A 1 Hz lower"),
                                         lambda: translate("TuningControl", "Reference A 1 Hz higher"))
        self.reference_stepper.set_caption(lambda: translate("TuningControl", "A ="))
        self.caption = QLabel()
        self.caption.setObjectName("Caption")
        self.caption.setWordWrap(True)
        bind_text(self.caption, lambda: translate(
            "TuningControl", "Works are assumed to be at A = 440 Hz. The views keep showing the same notes."))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        for stepper in (self.cents_stepper, self.reference_stepper):
            row = QHBoxLayout()
            row.addWidget(stepper)
            row.addStretch(1)
            layout.addLayout(row)
        layout.addWidget(self.caption)
        self.setFixedWidth(260)


class TuningControl(QFrame):
    """Chip de la afinación del transporte. Emite `tuning_requested(cents, reference_hz)` con el valor nuevo."""

    tuning_requested = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.fine_cents = DEFAULT_FINE_CENTS
        self.reference_hz = DEFAULT_REFERENCE_HZ
        self.chip = ChipButton("", "ph.sliders-horizontal")
        self.popup = TuningPopup(self)
        bind_tooltip(self.chip, lambda: translate(
            "TuningControl", "Fine tuning: cents and reference A (432, 415...). Right click: reset"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.chip)
        self.chip.clicked.connect(self.toggle_popup)
        self.popup.cents_stepper.step_requested.connect(self._step_cents)
        self.popup.reference_stepper.step_requested.connect(self._step_reference)
        enable_reset_on_right_click(self.popup.cents_stepper, self.reset_cents, format_cents(DEFAULT_FINE_CENTS))
        enable_reset_on_right_click(self.popup.reference_stepper, self.reset_reference, f"{DEFAULT_REFERENCE_HZ} Hz")
        enable_reset_on_right_click(self.chip, self.reset, f"0 / {DEFAULT_REFERENCE_HZ} Hz")
        self.set_tuning(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ)

    def toggle_popup(self) -> None:
        if self.popup.isVisible():
            self.popup.hide()
            return
        self.popup.adjustSize()
        corner = self.chip.mapToGlobal(QPoint(0, 0))
        self.popup.move(corner.x(), corner.y() - self.popup.height() - theme.SPACE_1)
        self.popup.show()

    def set_tuning(self, cents: int, reference_hz: int) -> None:
        """Muestra el estado del controlador (no emite)."""
        self.fine_cents = cents
        self.reference_hz = reference_hz
        is_default = cents == DEFAULT_FINE_CENTS and reference_hz == DEFAULT_REFERENCE_HZ
        self.chip.setText("" if is_default else f"{format_cents(cents)}¢ {reference_hz}")
        self.chip.setProperty("active", not is_default)
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        self.popup.cents_stepper.set_value_text(format_cents(cents), cents == DEFAULT_FINE_CENTS)
        self.popup.reference_stepper.set_value_text(str(reference_hz), reference_hz == DEFAULT_REFERENCE_HZ)

    def set_text_visible(self, is_visible: bool) -> None:
        """En los niveles compactos de la barra, el chip queda solo con el icono."""
        self.chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if is_visible
                                     else Qt.ToolButtonStyle.ToolButtonIconOnly)

    def reset(self) -> None:
        self.tuning_requested.emit(DEFAULT_FINE_CENTS, DEFAULT_REFERENCE_HZ)

    def reset_cents(self) -> None:
        self.tuning_requested.emit(DEFAULT_FINE_CENTS, self.reference_hz)

    def reset_reference(self) -> None:
        self.tuning_requested.emit(self.fine_cents, DEFAULT_REFERENCE_HZ)

    def _step_cents(self, direction: int) -> None:
        cents = max(MIN_FINE_CENTS, min(MAX_FINE_CENTS, self.fine_cents + direction))
        self.tuning_requested.emit(cents, self.reference_hz)

    def _step_reference(self, direction: int) -> None:
        reference = max(MIN_REFERENCE_HZ, min(MAX_REFERENCE_HZ, self.reference_hz + direction))
        self.tuning_requested.emit(self.fine_cents, reference)
