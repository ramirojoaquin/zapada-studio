"""Dialog with all keyboard shortcuts, generated from the single table in shortcuts.py and translated."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, display_keys, translated
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_text


def build_shortcuts_html() -> str:
    key_style = (f"background:{theme.SURFACE_RAISED.name()}; color:{theme.TEXT.name()}; "
                 f"border:1px solid {theme.BORDER_STRONG.name()}; padding:1px 6px; font-family:monospace;")
    parts: list[str] = []
    current_menu = ""
    for spec in SHORTCUTS:
        if not spec.keys:
            continue
        if spec.menu != current_menu:
            if current_menu:
                parts.append("</table>")
            current_menu = spec.menu
            parts.append(f"<h3 style='color:{theme.ACCENT_TEXT.name()}'>{escape(translated(spec.menu))}</h3>"
                         "<table cellpadding='4' cellspacing='0' width='100%'>")
        parts.append(f"<tr><td width='38%'><span style='{key_style}'>{escape(display_keys(spec))}</span></td>"
                     f"<td>{escape(translated(spec.label))}</td></tr>")
    parts.append("</table>")
    mouse = QCoreApplication.translate(
        "Help",
        "With the mouse: click an empty spot of the notes or the progress bar to jump there, and drag to scrub; "
        "click a note to select it, Shift+click to add or remove one, Ctrl+drag to select a box (Shift+drag adds "
        "the box), right click to change the hand, Esc to clear the selection. Click the video to pause or "
        "resume and double click it for fullscreen. {keys} opens the command palette with every action, "
        "including the ones without a key. Right click on a slider, a stepper, a spin box or the listening and "
        "view buttons sets it back to its default value."
    ).format(keys=display_keys(SHORTCUTS_BY_ID["command_palette"]))
    parts.append(f"<p style='color:{theme.TEXT_MUTED.name()}'>{escape(mouse)}</p>")
    return "".join(parts)


class HelpDialog(QDialog):
    about_requested = Signal()
    report_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Keyboard shortcuts"))
        self.resize(600, 680)
        browser = QTextBrowser()
        browser.setHtml(build_shortcuts_html())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.about_button = QPushButton()
        self.about_button.setProperty("variant", "ghost")
        bind_text(self.about_button, lambda: translated(SHORTCUTS_BY_ID["show_about"].label))
        self.about_button.clicked.connect(self.about_requested)
        buttons.addButton(self.about_button, QDialogButtonBox.ButtonRole.HelpRole)
        self.report_button = QPushButton()
        self.report_button.setProperty("variant", "ghost")
        bind_text(self.report_button, lambda: translated(SHORTCUTS_BY_ID["report_problem"].label))
        self.report_button.clicked.connect(self.report_requested)
        buttons.addButton(self.report_button, QDialogButtonBox.ButtonRole.HelpRole)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_4, theme.SPACE_4, theme.SPACE_4)
        layout.addWidget(browser)
        layout.addWidget(buttons)
