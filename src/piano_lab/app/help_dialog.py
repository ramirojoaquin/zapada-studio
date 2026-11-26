"""Diálogo con todos los atajos de teclado, generado desde la tabla única de shortcuts.py."""
from __future__ import annotations

from html import escape

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget

from piano_lab.app.shortcuts import SHORTCUTS, display_keys


def build_shortcuts_html() -> str:
    parts: list[str] = []
    current_menu = ""
    for spec in SHORTCUTS:
        if spec.menu != current_menu:
            if current_menu:
                parts.append("</table>")
            current_menu = spec.menu
            parts.append(f"<h3>{escape(spec.menu)}</h3><table cellpadding='3'>")
        parts.append(f"<tr><td><b>{escape(display_keys(spec))}</b></td><td>{escape(spec.label)}</td></tr>")
    parts.append("</table>")
    parts.append("<p>Con el mouse: clic en el piano roll o en la línea de tiempo para saltar a ese momento; "
                 "clic en el video para pausar o reanudar.</p>")
    return "".join(parts)


class HelpDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Atajos de teclado")
        self.resize(560, 640)
        browser = QTextBrowser()
        browser.setHtml(build_shortcuts_html())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(browser)
        layout.addWidget(buttons)
