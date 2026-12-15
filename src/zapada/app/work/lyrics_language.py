"""Language of the lyrics in the Work panel: Whisper detects it; here it is fixed when it was wrong
and the `lyrics` stage becomes outdated, to be redone from the jobs panel.

The selector offers "Detect automatically", then the languages with a word alignment model
(`zapada.lyrics.align_models`) and last the rest of the Whisper languages, marked "lines only", each group sorted by
name in the language of the interface. Below it says in which language the existing lyrics were made."""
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
# Name of each Whisper language (zapada.lyrics.language.WHISPER_LANGUAGES), translated in every catalog.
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
    """The name of the language in the language of the interface; the code if it is not a Whisper one."""
    name = LANGUAGE_NAMES.get(code)
    return translate("LanguageNames", name) if name else code


def has_word_alignment(code: str) -> bool:
    return align_model_for(code) is not None


def ordered_languages() -> list[str]:
    """The Whisper languages: first the ones aligned by word and then the rest, each group by name in the alphabetical
    order of the interface ("Árabe" goes with the A)."""
    collator = QCollator(QLocale())
    collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    groups = ([code for code in WHISPER_LANGUAGES if has_word_alignment(code)],
              [code for code in WHISPER_LANGUAGES if not has_word_alignment(code)])
    by_name = cmp_to_key(lambda first, second: collator.compare(language_name(first), language_name(second)))
    return [code for group in groups for code in sorted(group, key=by_name)]


class LyricsLanguageSection(QWidget):
    """Title, selector and state of the current lyrics. Emits `language_chosen` with the chosen code (DETECT_LANGUAGE to
    detect) only when the user changes it; `show_language` sets it without emitting."""

    language_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        bind_text(self.title, lambda: translate("LyricsLanguage", "LYRICS LANGUAGE"))
        self.combo = QComboBox()
        self.combo.setObjectName("LyricsLanguage")
        self.combo.setMaxVisibleItems(16)
        # The panel is narrow: the chosen language elides instead of widening it.
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(8)
        self.status = QLabel()
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        self.status.hide()
        self._lyrics: LyricsLanguage | None = None
        self._needs_redo = False
        layout = QVBoxLayout(self)
        # Above, the same room that separates the sections of the Work panel (its spacing between controls plus the
        # extra).
        layout.setContentsMargins(0, theme.SPACE_4, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.title)
        layout.addWidget(self.combo)
        layout.addWidget(self.status)
        bind_call(self, self._fill)
        self.combo.activated.connect(lambda _index: self.language_chosen.emit(self.chosen_language()))
        enable_reset_on_right_click(self.combo, self._reset,
                                    lambda: translate("LyricsLanguage", "Detect automatically"))

    def chosen_language(self) -> str:
        return str(self.combo.currentData() or DETECT_LANGUAGE)

    def show_language(self, fixed_language: str | None, lyrics: LyricsLanguage | None, needs_redo: bool) -> None:
        """The language fixed in work.json (None: detect), the one of the written lyrics (None without lyrics) and
        whether the lyrics became outdated by the language."""
        self._select(fixed_language or DETECT_LANGUAGE)
        self._lyrics, self._needs_redo = lyrics, needs_redo
        self._show_status()

    def _fill(self) -> None:
        """Builds the options in the current language of the interface, keeping the chosen one."""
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
