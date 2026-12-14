"""Where the lyrics come from in the Work panel: Whisper by default; on request, LRCLIB, a pasted
text or an `.lrc` file, and the editor to correct them. Below it says which lyrics are in use and, if they were
corrected by hand, that Redo the lyrics would overwrite them."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedButton
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.lyrics.sources import SOURCE_LRC, SOURCE_LRCLIB, SOURCE_PASTED, SOURCE_WHISPER

LRCLIB_CREDIT = "LRCLIB (lrclib.net)"


def source_name(source: str) -> str:
    """The name of the lyrics source as the user sees it."""
    names = {
        SOURCE_WHISPER: lambda: translate("LyricsSource", "Whisper (transcribed from the voice)"),
        SOURCE_LRCLIB: lambda: translate("LyricsSource", "LRCLIB, aligned with the voice"),
        SOURCE_PASTED: lambda: translate("LyricsSource", "pasted text, aligned with the voice"),
        SOURCE_LRC: lambda: translate("LyricsSource", ".lrc file, aligned with the voice"),
    }
    return names.get(source, lambda: source)()


class LyricsSourceSection(QWidget):
    """Title, state and buttons of the lyrics source. It only emits requests: the work view handles them."""

    search_requested = Signal()
    paste_requested = Signal()
    file_requested = Signal()
    whisper_requested = Signal()
    edit_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        bind_text(self.title, lambda: translate("LyricsSource", "LYRICS SOURCE"))
        self.status = QLabel()
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        # With lyrics, correcting them is what is done most: it stays in sight. The other sources are in a menu.
        self.edit_button = self._button(lambda: translate("LyricsSource", "Edit lyrics..."), "")
        self.more_button = self._button(
            lambda: translate("LyricsSource", "Other source"),
            lambda: translate("LyricsSource", "Brings the lyrics from LRCLIB, a pasted text or a .lrc file, or goes "
                                              "back to the ones Whisper transcribes"))
        self.menu = QMenu(self.more_button)
        self.menu.setToolTipsVisible(True)
        self.search_action = self.menu.addAction("")
        self.paste_action = self.menu.addAction("")
        self.file_action = self.menu.addAction("")
        self.menu.addSeparator()
        self.whisper_action = self.menu.addAction("")
        self.more_button.setMenu(self.menu)
        self.credit = QLabel()
        self.credit.setObjectName("Caption")
        self.credit.setWordWrap(True)
        bind_text(self.credit, lambda: translate("LyricsSource", "Lyrics from {service}").format(service=LRCLIB_CREDIT))
        self.credit.hide()
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        row.addWidget(self.edit_button)
        row.addWidget(self.more_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.title)
        layout.addWidget(self.status)
        layout.addLayout(row)
        layout.addWidget(self.credit)
        self.search_action.triggered.connect(self.search_requested)
        self.paste_action.triggered.connect(self.paste_requested)
        self.file_action.triggered.connect(self.file_requested)
        self.whisper_action.triggered.connect(self.whisper_requested)
        self.edit_button.clicked.connect(self.edit_requested)
        enable_reset_on_right_click(self.status, self.whisper_requested.emit,
                                    lambda: translate("LyricsSource", "Whisper lyrics"))
        self._state: tuple[str | None, bool, bool] = (None, False, False)
        self.show_source(None, False, False)
        on_language_change(self, lambda: self.show_source(*self._state))

    @staticmethod
    def _button(text, tooltip) -> QPushButton:
        button = ElidedButton()
        bind_text(button, text)
        bind_tooltip(button, tooltip)
        return button

    def show_source(self, source: str | None, is_edited: bool, has_lyrics: bool) -> None:
        """The source of the current lyrics (None: no lyrics yet) and whether they were corrected by hand."""
        self._state = (source, is_edited, has_lyrics)
        if source is None:
            text = translate("LyricsSource", "No lyrics yet")
        else:
            text = translate("LyricsSource", "Current lyrics: {source}").format(source=source_name(source))
            if is_edited:
                text += "\n" + translate("LyricsSource", "Corrected by hand: redoing the lyrics would replace the "
                                                         "corrections")
        self.status.setText(text)
        self.credit.setVisible(source == SOURCE_LRCLIB)
        self.search_action.setText(translate("LyricsSource", "Search lyrics on LRCLIB..."))
        self.search_action.setToolTip(
            translate("LyricsSource", "Looks the lyrics up on LRCLIB (only the title and the artist you see go out) "
                                      "and times them against the voice on this computer"))
        self.paste_action.setText(translate("LyricsSource", "Paste lyrics..."))
        self.paste_action.setToolTip(
            translate("LyricsSource", "Uses the text you paste as the lyrics and times it against the voice"))
        self.file_action.setText(translate("LyricsSource", "Open .lrc file..."))
        self.file_action.setToolTip(
            translate("LyricsSource", "Uses the lyrics of a .lrc (or text) file and times them against the voice"))
        self.whisper_action.setText(translate("LyricsSource", "Back to Whisper lyrics"))
        self.edit_button.setEnabled(has_lyrics)
        self.edit_button.setToolTip(
            translate("LyricsSource", "Corrects the text, drags the times, realigns a verse, merges and splits "
                                      "verses") if has_lyrics
            else translate("LyricsSource", "Bring or transcribe the lyrics first"))
        is_whisper_available = has_lyrics and (source != SOURCE_WHISPER or is_edited)
        if is_whisper_available:
            whisper_tooltip = translate("LyricsSource", "Transcribes the lyrics from the voice again, replacing the "
                                                        "current ones")
        elif not has_lyrics:
            whisper_tooltip = translate("LyricsSource", "There are no lyrics yet: transcribe them from the voice "
                                                        "with the Lyrics step")
        else:
            whisper_tooltip = translate("LyricsSource", "The lyrics already are the ones Whisper transcribed")
        self.whisper_action.setEnabled(is_whisper_available)
        self.whisper_action.setToolTip(whisper_tooltip)
