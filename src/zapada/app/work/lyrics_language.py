"""Idioma de la letra en el panel Obra (decisión 5, LYR-08): Whisper lo detecta; acá se fija si se equivocó y la etapa
`lyrics` queda desactualizada para rehacerla desde el panel de trabajos.

El selector ofrece "Detectar automáticamente", después los idiomas con modelo de alineación por palabra
(`zapada.lyrics.align_models`) y al final el resto de los idiomas de Whisper, marcados "solo por versos", cada grupo
por nombre en el idioma de la interfaz. Debajo dice con qué idioma se hizo la letra que ya existe."""
from __future__ import annotations

from functools import cmp_to_key

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCollator, QLocale, Qt, Signal
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.lyrics.align_models import align_model_for
from zapada.lyrics.document import LANGUAGE_FIXED, LyricsLanguage
from zapada.lyrics.language import WHISPER_LANGUAGES

DETECT_LANGUAGE = ""
# Nombre de cada idioma de Whisper (zapada.lyrics.language.WHISPER_LANGUAGES), traducido en zapada_es.ts.
LANGUAGE_NAMES = {
    "af": QT_TRANSLATE_NOOP("LanguageNames", "Afrikaans"),
    "am": QT_TRANSLATE_NOOP("LanguageNames", "Amharic"),
    "ar": QT_TRANSLATE_NOOP("LanguageNames", "Arabic"),
    "as": QT_TRANSLATE_NOOP("LanguageNames", "Assamese"),
    "az": QT_TRANSLATE_NOOP("LanguageNames", "Azerbaijani"),
    "ba": QT_TRANSLATE_NOOP("LanguageNames", "Bashkir"),
    "be": QT_TRANSLATE_NOOP("LanguageNames", "Belarusian"),
    "bg": QT_TRANSLATE_NOOP("LanguageNames", "Bulgarian"),
    "bn": QT_TRANSLATE_NOOP("LanguageNames", "Bengali"),
    "bo": QT_TRANSLATE_NOOP("LanguageNames", "Tibetan"),
    "br": QT_TRANSLATE_NOOP("LanguageNames", "Breton"),
    "bs": QT_TRANSLATE_NOOP("LanguageNames", "Bosnian"),
    "ca": QT_TRANSLATE_NOOP("LanguageNames", "Catalan"),
    "cs": QT_TRANSLATE_NOOP("LanguageNames", "Czech"),
    "cy": QT_TRANSLATE_NOOP("LanguageNames", "Welsh"),
    "da": QT_TRANSLATE_NOOP("LanguageNames", "Danish"),
    "de": QT_TRANSLATE_NOOP("LanguageNames", "German"),
    "el": QT_TRANSLATE_NOOP("LanguageNames", "Greek"),
    "en": QT_TRANSLATE_NOOP("LanguageNames", "English"),
    "es": QT_TRANSLATE_NOOP("LanguageNames", "Spanish"),
    "et": QT_TRANSLATE_NOOP("LanguageNames", "Estonian"),
    "eu": QT_TRANSLATE_NOOP("LanguageNames", "Basque"),
    "fa": QT_TRANSLATE_NOOP("LanguageNames", "Persian"),
    "fi": QT_TRANSLATE_NOOP("LanguageNames", "Finnish"),
    "fo": QT_TRANSLATE_NOOP("LanguageNames", "Faroese"),
    "fr": QT_TRANSLATE_NOOP("LanguageNames", "French"),
    "gl": QT_TRANSLATE_NOOP("LanguageNames", "Galician"),
    "gu": QT_TRANSLATE_NOOP("LanguageNames", "Gujarati"),
    "ha": QT_TRANSLATE_NOOP("LanguageNames", "Hausa"),
    "haw": QT_TRANSLATE_NOOP("LanguageNames", "Hawaiian"),
    "he": QT_TRANSLATE_NOOP("LanguageNames", "Hebrew"),
    "hi": QT_TRANSLATE_NOOP("LanguageNames", "Hindi"),
    "hr": QT_TRANSLATE_NOOP("LanguageNames", "Croatian"),
    "ht": QT_TRANSLATE_NOOP("LanguageNames", "Haitian Creole"),
    "hu": QT_TRANSLATE_NOOP("LanguageNames", "Hungarian"),
    "hy": QT_TRANSLATE_NOOP("LanguageNames", "Armenian"),
    "id": QT_TRANSLATE_NOOP("LanguageNames", "Indonesian"),
    "is": QT_TRANSLATE_NOOP("LanguageNames", "Icelandic"),
    "it": QT_TRANSLATE_NOOP("LanguageNames", "Italian"),
    "ja": QT_TRANSLATE_NOOP("LanguageNames", "Japanese"),
    "jw": QT_TRANSLATE_NOOP("LanguageNames", "Javanese"),
    "ka": QT_TRANSLATE_NOOP("LanguageNames", "Georgian"),
    "kk": QT_TRANSLATE_NOOP("LanguageNames", "Kazakh"),
    "km": QT_TRANSLATE_NOOP("LanguageNames", "Khmer"),
    "kn": QT_TRANSLATE_NOOP("LanguageNames", "Kannada"),
    "ko": QT_TRANSLATE_NOOP("LanguageNames", "Korean"),
    "la": QT_TRANSLATE_NOOP("LanguageNames", "Latin"),
    "lb": QT_TRANSLATE_NOOP("LanguageNames", "Luxembourgish"),
    "ln": QT_TRANSLATE_NOOP("LanguageNames", "Lingala"),
    "lo": QT_TRANSLATE_NOOP("LanguageNames", "Lao"),
    "lt": QT_TRANSLATE_NOOP("LanguageNames", "Lithuanian"),
    "lv": QT_TRANSLATE_NOOP("LanguageNames", "Latvian"),
    "mg": QT_TRANSLATE_NOOP("LanguageNames", "Malagasy"),
    "mi": QT_TRANSLATE_NOOP("LanguageNames", "Maori"),
    "mk": QT_TRANSLATE_NOOP("LanguageNames", "Macedonian"),
    "ml": QT_TRANSLATE_NOOP("LanguageNames", "Malayalam"),
    "mn": QT_TRANSLATE_NOOP("LanguageNames", "Mongolian"),
    "mr": QT_TRANSLATE_NOOP("LanguageNames", "Marathi"),
    "ms": QT_TRANSLATE_NOOP("LanguageNames", "Malay"),
    "mt": QT_TRANSLATE_NOOP("LanguageNames", "Maltese"),
    "my": QT_TRANSLATE_NOOP("LanguageNames", "Burmese"),
    "ne": QT_TRANSLATE_NOOP("LanguageNames", "Nepali"),
    "nl": QT_TRANSLATE_NOOP("LanguageNames", "Dutch"),
    "nn": QT_TRANSLATE_NOOP("LanguageNames", "Norwegian Nynorsk"),
    "no": QT_TRANSLATE_NOOP("LanguageNames", "Norwegian"),
    "oc": QT_TRANSLATE_NOOP("LanguageNames", "Occitan"),
    "pa": QT_TRANSLATE_NOOP("LanguageNames", "Punjabi"),
    "pl": QT_TRANSLATE_NOOP("LanguageNames", "Polish"),
    "ps": QT_TRANSLATE_NOOP("LanguageNames", "Pashto"),
    "pt": QT_TRANSLATE_NOOP("LanguageNames", "Portuguese"),
    "ro": QT_TRANSLATE_NOOP("LanguageNames", "Romanian"),
    "ru": QT_TRANSLATE_NOOP("LanguageNames", "Russian"),
    "sa": QT_TRANSLATE_NOOP("LanguageNames", "Sanskrit"),
    "sd": QT_TRANSLATE_NOOP("LanguageNames", "Sindhi"),
    "si": QT_TRANSLATE_NOOP("LanguageNames", "Sinhala"),
    "sk": QT_TRANSLATE_NOOP("LanguageNames", "Slovak"),
    "sl": QT_TRANSLATE_NOOP("LanguageNames", "Slovenian"),
    "sn": QT_TRANSLATE_NOOP("LanguageNames", "Shona"),
    "so": QT_TRANSLATE_NOOP("LanguageNames", "Somali"),
    "sq": QT_TRANSLATE_NOOP("LanguageNames", "Albanian"),
    "sr": QT_TRANSLATE_NOOP("LanguageNames", "Serbian"),
    "su": QT_TRANSLATE_NOOP("LanguageNames", "Sundanese"),
    "sv": QT_TRANSLATE_NOOP("LanguageNames", "Swedish"),
    "sw": QT_TRANSLATE_NOOP("LanguageNames", "Swahili"),
    "ta": QT_TRANSLATE_NOOP("LanguageNames", "Tamil"),
    "te": QT_TRANSLATE_NOOP("LanguageNames", "Telugu"),
    "tg": QT_TRANSLATE_NOOP("LanguageNames", "Tajik"),
    "th": QT_TRANSLATE_NOOP("LanguageNames", "Thai"),
    "tk": QT_TRANSLATE_NOOP("LanguageNames", "Turkmen"),
    "tl": QT_TRANSLATE_NOOP("LanguageNames", "Tagalog"),
    "tr": QT_TRANSLATE_NOOP("LanguageNames", "Turkish"),
    "tt": QT_TRANSLATE_NOOP("LanguageNames", "Tatar"),
    "uk": QT_TRANSLATE_NOOP("LanguageNames", "Ukrainian"),
    "ur": QT_TRANSLATE_NOOP("LanguageNames", "Urdu"),
    "uz": QT_TRANSLATE_NOOP("LanguageNames", "Uzbek"),
    "vi": QT_TRANSLATE_NOOP("LanguageNames", "Vietnamese"),
    "yi": QT_TRANSLATE_NOOP("LanguageNames", "Yiddish"),
    "yo": QT_TRANSLATE_NOOP("LanguageNames", "Yoruba"),
    "zh": QT_TRANSLATE_NOOP("LanguageNames", "Chinese"),
    "yue": QT_TRANSLATE_NOOP("LanguageNames", "Cantonese"),
}


def language_name(code: str) -> str:
    """El nombre del idioma en el idioma de la interfaz; el código si no es uno de Whisper."""
    name = LANGUAGE_NAMES.get(code)
    return translate("LanguageNames", name) if name else code


def has_word_alignment(code: str) -> bool:
    return align_model_for(code) is not None


def ordered_languages() -> list[str]:
    """Los idiomas de Whisper: primero los que se alinean por palabra y después el resto, cada grupo por nombre con
    el orden alfabético de la interfaz ("Árabe" va con la A)."""
    collator = QCollator(QLocale())
    collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    groups = ([code for code in WHISPER_LANGUAGES if has_word_alignment(code)],
              [code for code in WHISPER_LANGUAGES if not has_word_alignment(code)])
    by_name = cmp_to_key(lambda first, second: collator.compare(language_name(first), language_name(second)))
    return [code for group in groups for code in sorted(group, key=by_name)]


class LyricsLanguageSection(QWidget):
    """Título, selector y estado de la letra actual. Emite `language_chosen` con el código elegido (DETECT_LANGUAGE
    para detectar) solo cuando el usuario lo cambia; `show_language` lo pone sin emitir."""

    language_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        bind_text(self.title, lambda: translate("LyricsLanguage", "LYRICS LANGUAGE"))
        self.combo = QComboBox()
        self.combo.setObjectName("LyricsLanguage")
        self.combo.setMaxVisibleItems(16)
        self.status = QLabel()
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        self.status.hide()
        self._lyrics: LyricsLanguage | None = None
        self._needs_redo = False
        layout = QVBoxLayout(self)
        # Arriba, el mismo aire que separa las secciones del panel Obra (su espacio entre controles más el extra).
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.title)
        layout.addWidget(self.combo)
        layout.addWidget(self.status)
        bind_call(self, self._fill)
        self.combo.activated.connect(lambda _index: self.language_chosen.emit(self.chosen_language()))
        enable_reset_on_right_click(self.combo, self._reset, lambda: translate("LyricsLanguage", "Detect automatically"))

    def chosen_language(self) -> str:
        return str(self.combo.currentData() or DETECT_LANGUAGE)

    def show_language(self, fixed_language: str | None, lyrics: LyricsLanguage | None, needs_redo: bool) -> None:
        """El idioma fijado en obra.json (None: detectar), el de la letra escrita (None si no hay) y si la letra quedó
        desactualizada por el idioma."""
        self._select(fixed_language or DETECT_LANGUAGE)
        self._lyrics, self._needs_redo = lyrics, needs_redo
        self._show_status()

    def _fill(self) -> None:
        """Arma las opciones en el idioma vigente de la interfaz, conservando la elegida."""
        chosen = self.chosen_language()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(translate("LyricsLanguage", "Detect automatically"), DETECT_LANGUAGE)
        self.combo.insertSeparator(self.combo.count())
        is_after_aligned = False
        for code in ordered_languages():
            if not has_word_alignment(code) and not is_after_aligned:
                self.combo.insertSeparator(self.combo.count())
                is_after_aligned = True
            name = language_name(code)
            if not has_word_alignment(code):
                name = translate("LyricsLanguage", "{language} (verses only)").format(language=name)
            self.combo.addItem(name, code)
        self.combo.setToolTip(translate(
            "LyricsLanguage", "Whisper detects the language of the lyrics. Set it if it got it wrong and redo Lyrics "
                              "in the Jobs panel. In the languages marked \"verses only\" there is no free word "
                              "alignment model: the karaoke lights whole verses."))
        self.combo.blockSignals(False)
        self._select(chosen)
        self._show_status()

    def _select(self, code: str) -> None:
        index = self.combo.findData(code)
        self.combo.setCurrentIndex(index if index >= 0 else 0)

    def _show_status(self) -> None:
        lyrics = self._lyrics
        self.status.setVisible(lyrics is not None)
        if lyrics is None:
            return
        name = language_name(lyrics.code)
        if lyrics.source == LANGUAGE_FIXED:
            text = translate("LyricsLanguage", "Current lyrics: {language}, set by hand").format(language=name)
        elif lyrics.confidence is not None:
            text = translate("LyricsLanguage", "Current lyrics: {language}, detected ({percent} % sure)").format(
                language=name, percent=round(lyrics.confidence * 100))
        else:
            text = translate("LyricsLanguage", "Current lyrics: {language}, detected").format(language=name)
        if self._needs_redo:
            text += "\n" + translate("LyricsLanguage", "Redo Lyrics in the Jobs panel to use the language chosen here.")
        self.status.setText(text)

    def _reset(self) -> None:
        if self.chosen_language() != DETECT_LANGUAGE:
            self._select(DETECT_LANGUAGE)
            self.language_chosen.emit(DETECT_LANGUAGE)
