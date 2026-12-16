"""Real mouse events shared by the end-to-end tests."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

LEFT = Qt.MouseButton.LeftButton


def click(widget: QWidget, position: QPoint | None = None) -> None:
    """Left click on a visible and enabled widget (at its center unless a position is given)."""
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def right_click(widget: QWidget) -> None:
    """Right click, as the context menu event the platform sends."""
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def reveal(control: QWidget) -> None:
    """A control of a viewer bar folded into a panel (a fold chip, or Viewer settings in the minimal bar) is reached as
    a person does: a real click on the chip that opens its panel."""
    from zapada.app.ui.zone_bar import ZoneBox, ZonePanel

    QApplication.processEvents()
    if control.isVisible():
        return
    widget = control.parentWidget()
    while widget is not None and not isinstance(widget, ZoneBox):
        widget = widget.parentWidget()
    assert widget is not None, f"{control} is not in a viewer bar"
    panel = widget.parentWidget()
    assert isinstance(panel, ZonePanel), f"{control} is hidden in its bar, not folded"
    bar = panel.parentWidget()
    chips = [chip for chip in (*bar.fold_chips.values(), bar.settings_chip) if chip.panel is panel]
    click(chips[0])
    assert control.isVisible(), control
