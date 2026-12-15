"""The LYRICS section of the Work panel: the language, where the lyrics come from and the button that edits them, under
a single title."""
from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.ui.panel_widgets import make_caption
from zapada.app.work.lyrics_language import LyricsLanguageSection
from zapada.app.work.lyrics_source import LyricsSourceSection


class LyricsSection(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = make_caption(lambda: translate("LyricsSection", "LYRICS"), "SectionTitle")
        self.language = LyricsLanguageSection()
        self.source = LyricsSourceSection()
        layout = QVBoxLayout(self)
        # Above, the same room that separates the sections of the Work panel (its spacing between controls plus the
        # extra).
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.title)
        layout.addWidget(self.language)
        layout.addWidget(self.source)
