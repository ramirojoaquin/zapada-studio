"""De dónde sale la letra en el panel Obra (COMP-16 y COMP-17): Whisper por omisión; a pedido, LRCLIB, un texto pegado
o un archivo `.lrc`, y el editor para corregirla. Debajo dice cuál es la letra de ahora y, si se corrigió a mano, que
Rehacer la letra la pisaría."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_text, bind_tooltip, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.lyrics.sources import SOURCE_LRC, SOURCE_LRCLIB, SOURCE_PASTED, SOURCE_WHISPER

LRCLIB_CREDIT = "LRCLIB (lrclib.net)"


def source_name(source: str) -> str:
    """El nombre de la fuente de la letra para el usuario."""
    names = {
        SOURCE_WHISPER: lambda: translate("LyricsSource", "Whisper (transcribed from the voice)"),
        SOURCE_LRCLIB: lambda: translate("LyricsSource", "LRCLIB, aligned with the voice"),
        SOURCE_PASTED: lambda: translate("LyricsSource", "pasted text, aligned with the voice"),
        SOURCE_LRC: lambda: translate("LyricsSource", ".lrc file, aligned with the voice"),
    }
    return names.get(source, lambda: source)()


class LyricsSourceSection(QWidget):
    """Título, estado y botones de la fuente de la letra. Solo emite pedidos: la vista de obra los atiende."""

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
        self.search_button = self._button(
            lambda: translate("LyricsSource", "Search lyrics on LRCLIB..."),
            lambda: translate("LyricsSource", "Looks the lyrics up on LRCLIB (only the title and the artist you see "
                                              "go out) and times them against the voice on this computer"))
        self.paste_button = self._button(
            lambda: translate("LyricsSource", "Paste lyrics..."),
            lambda: translate("LyricsSource", "Uses the text you paste as the lyrics and times it against the voice"))
        self.file_button = self._button(
            lambda: translate("LyricsSource", "Open .lrc file..."),
            lambda: translate("LyricsSource", "Uses the lyrics of a .lrc (or text) file and times them against the "
                                              "voice"))
        # Los tooltips de estos 2 botones los arma `show_source`: cuando están apagados dicen por qué.
        self.whisper_button = self._button(lambda: translate("LyricsSource", "Back to Whisper lyrics"), "")
        self.edit_button = self._button(lambda: translate("LyricsSource", "Edit lyrics..."), "")
        self.credit = QLabel()
        self.credit.setObjectName("Caption")
        self.credit.setWordWrap(True)
        bind_text(self.credit, lambda: translate("LyricsSource", "Lyrics from {service}").format(service=LRCLIB_CREDIT))
        self.credit.hide()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        self._layout.setSpacing(theme.SPACE_2)
        for widget in (self.title, self.status, self.search_button, self.paste_button, self.file_button,
                       self.whisper_button, self.edit_button, self.credit):
            self._layout.addWidget(widget)
        self.search_button.clicked.connect(self.search_requested)
        self.paste_button.clicked.connect(self.paste_requested)
        self.file_button.clicked.connect(self.file_requested)
        self.whisper_button.clicked.connect(self.whisper_requested)
        self.edit_button.clicked.connect(self.edit_requested)
        enable_reset_on_right_click(self.status, self.whisper_requested.emit,
                                    lambda: translate("LyricsSource", "Whisper lyrics"))
        self._state: tuple[str | None, bool, bool] = (None, False, False)
        self.show_source(None, False, False)
        on_language_change(self, lambda: self.show_source(*self._state))

    @staticmethod
    def _button(text, tooltip) -> QPushButton:
        button = QPushButton()
        bind_text(button, text)
        bind_tooltip(button, tooltip)
        return button

    def show_source(self, source: str | None, is_edited: bool, has_lyrics: bool) -> None:
        """La fuente de la letra que hay (None: todavía no hay letra) y si se corrigió a mano."""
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
        # Con letra, corregirla es lo que más se hace: va primero, debajo del estado.
        self._layout.removeWidget(self.edit_button)
        self._layout.insertWidget(self._layout.indexOf(self.status) + 1 if has_lyrics
                                  else self._layout.indexOf(self.credit), self.edit_button)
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
        self.whisper_button.setEnabled(is_whisper_available)
        self.whisper_button.setToolTip(whisper_tooltip)
