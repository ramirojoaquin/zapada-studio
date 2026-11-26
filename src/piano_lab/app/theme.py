"""Tema oscuro legible: paleta de Qt, hoja de estilo y colores compartidos por los widgets."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

BACKGROUND = QColor("#14161a")
SURFACE = QColor("#1d2026")
SURFACE_RAISED = QColor("#262a32")
BORDER = QColor("#363b45")
TEXT = QColor("#e8eaee")
TEXT_MUTED = QColor("#9aa1ad")
ACCENT = QColor("#4cc2ff")
ACCENT_WARM = QColor("#ffb347")
DANGER = QColor("#ff6b6b")
SUCCESS = QColor("#6fd98f")
SOURCE_COLORS = {
    "audio": QColor("#4cc2ff"),
    "video": QColor("#ffb347"),
    "fused": QColor("#6fd98f"),
    "omr": QColor("#c792ea"),
}
COMPARE_SECOND_COLOR = QColor("#ff6bd5")

STYLE_SHEET = """
QWidget { background-color: #14161a; color: #e8eaee; font-size: 14px; }
QMainWindow, QDialog { background-color: #14161a; }
QToolTip { background-color: #262a32; color: #e8eaee; border: 1px solid #363b45; padding: 4px; }
QPushButton, QToolButton {
    background-color: #262a32; border: 1px solid #363b45; border-radius: 6px; padding: 6px 12px; min-height: 22px;
}
QPushButton:hover, QToolButton:hover { background-color: #303541; border-color: #4cc2ff; }
QPushButton:pressed, QToolButton:pressed { background-color: #1d2026; }
QPushButton:checked, QToolButton:checked { background-color: #1f4e66; border-color: #4cc2ff; }
QPushButton:disabled, QToolButton:disabled { color: #6b7280; background-color: #1d2026; }
QPushButton#primary { background-color: #1f6f99; border-color: #4cc2ff; font-weight: bold; }
QPushButton#primary:hover { background-color: #2584b6; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background-color: #1d2026; border: 1px solid #363b45; border-radius: 5px; padding: 5px;
    selection-background-color: #1f6f99;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #4cc2ff; }
QComboBox QAbstractItemView { background-color: #1d2026; selection-background-color: #1f6f99; }
QListWidget, QTreeWidget, QTableWidget {
    background-color: #1d2026; border: 1px solid #363b45; border-radius: 5px; alternate-background-color: #20242b;
}
QListWidget::item { padding: 6px; }
QListWidget::item:selected, QTreeWidget::item:selected { background-color: #1f6f99; color: #ffffff; }
QTabWidget::pane { border: 1px solid #363b45; border-radius: 5px; }
QTabBar::tab { background: #1d2026; padding: 8px 14px; border: 1px solid #363b45; border-bottom: none; }
QTabBar::tab:selected { background: #262a32; color: #4cc2ff; }
QProgressBar {
    border: 1px solid #363b45; border-radius: 5px; text-align: center; background-color: #1d2026; min-height: 18px;
}
QProgressBar::chunk { background-color: #1f9ad6; border-radius: 4px; }
QSlider::groove:horizontal { height: 6px; background: #363b45; border-radius: 3px; }
QSlider::handle:horizontal { background: #4cc2ff; width: 16px; margin: -6px 0; border-radius: 8px; }
QSlider::sub-page:horizontal { background: #1f6f99; border-radius: 3px; }
QScrollBar:vertical { background: #14161a; width: 12px; }
QScrollBar::handle:vertical { background: #363b45; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QSplitter::handle { background-color: #262a32; }
QStatusBar { background-color: #1d2026; color: #9aa1ad; }
QGroupBox { border: 1px solid #363b45; border-radius: 6px; margin-top: 12px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #9aa1ad; }
QLabel#muted { color: #9aa1ad; }
QLabel#title { font-size: 22px; font-weight: bold; }
QLabel#error { color: #ff6b6b; }
"""


def apply_dark_theme(application: QApplication) -> None:
    application.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, BACKGROUND)
    palette.setColor(QPalette.ColorRole.WindowText, TEXT)
    palette.setColor(QPalette.ColorRole.Base, SURFACE)
    palette.setColor(QPalette.ColorRole.AlternateBase, SURFACE_RAISED)
    palette.setColor(QPalette.ColorRole.Text, TEXT)
    palette.setColor(QPalette.ColorRole.Button, SURFACE_RAISED)
    palette.setColor(QPalette.ColorRole.ButtonText, TEXT)
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#1f6f99"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, SURFACE_RAISED)
    palette.setColor(QPalette.ColorRole.ToolTipText, TEXT)
    application.setPalette(palette)
    font = QFont(application.font())
    font.setPointSize(11)
    application.setFont(font)
    application.setStyleSheet(STYLE_SHEET)
