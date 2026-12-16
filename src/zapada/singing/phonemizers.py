"""The OpenUtau phonemizer that turns the lyrics of each language into the phonemes of the CHiAKi voice.

The language is the one `lyrics.json` carries (detected by Whisper or set by the person). Only the languages the voice
was trained on or builds from its phonemes are here (its readme): the 13 trained ones without Polish, which has no
phonemizer in OpenUtau-Chiaki, plus Finnish, Latin and the accented ones of the Chiaki Extra Languages plugin, all
bundled with OpenUtau-Chiaki. A language without a phonemizer is not sung: the step skips it with
`singing-language-unsupported`. Standard library only.
"""
from __future__ import annotations

DIFFSINGER = "OpenUtau.Core.DiffSinger."
EXTRA = "DiffSingerChiakiExtra."

PHONEMIZERS: dict[str, str] = {
    "es": DIFFSINGER + "DiffSingerSpanishPhonemizer",
    "en": DIFFSINGER + "DiffSingerEnglishPhonemizer",
    "it": DIFFSINGER + "DiffSingerItalianPhonemizer",
    "fr": DIFFSINGER + "DiffSingerFrenchMillfeuillePhonemizer",
    "de": DIFFSINGER + "DiffSingerGermanPhonemizer",
    "pt": DIFFSINGER + "DiffSingerPortuguesePhonemizer",
    "zh": DIFFSINGER + "DiffSingerChinesePhonemizer",
    "ja": DIFFSINGER + "DiffSingerJapanesePhonemizer",
    "ko": DIFFSINGER + "DiffSingerKoreanPhonemizer",
    "ru": DIFFSINGER + "DiffSingerRussianPhonemizer",
    "uk": DIFFSINGER + "DiffSingerUkrainianPhonemizer",
    "th": DIFFSINGER + "DiffSingerThaiPhonemizer",
    "fi": "DiffSingerFinnish.DiffSingerFinnishPhonemizer",
    "la": "DiffSingerLatin.DiffSingerLatinPhonemizer",
    "ca": EXTRA + "CatalanPhonemizer",
    "gl": EXTRA + "GalicianPhonemizer",
    "id": EXTRA + "IndonesianPhonemizer",
    "ms": EXTRA + "MalayPhonemizer",
    "eo": EXTRA + "EsperantoPhonemizer",
    "sw": EXTRA + "SwahiliPhonemizer",
    "haw": EXTRA + "HawaiianPhonemizer",
    "mi": EXTRA + "MaoriPhonemizer",
    "be": EXTRA + "BelarusianPhonemizer",
    "bg": EXTRA + "BulgarianPhonemizer",
    "mk": EXTRA + "MacedonianPhonemizer",
    "sr": EXTRA + "SerboCroatianPhonemizer",
    "hr": EXTRA + "SerboCroatianPhonemizer",
    "bs": EXTRA + "SerboCroatianPhonemizer",
    "lo": EXTRA + "LaoPhonemizer",
}


def phonemizer_for(language: str) -> str | None:
    """The phonemizer of a language code (`es`, `pt-BR` reads as `pt`); None if the voice does not sing it."""
    return PHONEMIZERS.get(language.strip().lower().split("-")[0])
