"""Language of the lyrics from Whisper's detection over several windows of the song.

A single window (a song's intro is often instrumental) can give another language: that is why the probabilities of
all the windows are added up and the one with the highest sum wins.
"""
from __future__ import annotations


def pick_language(window_probabilities: list[dict[str, float]]) -> tuple[str, float]:
    """Language with the highest sum of probabilities across windows, and its confidence (its average across
    windows)."""
    if not window_probabilities:
        raise ValueError("no hay ventanas para detectar el idioma")
    totals: dict[str, float] = {}
    for probabilities in window_probabilities:
        for language, probability in probabilities.items():
            totals[language] = totals.get(language, 0.0) + probability
    best = max(totals, key=totals.get)
    return best, round(totals[best] / len(window_probabilities), 3)


# The 100 languages Whisper large-v3 recognizes, in the order of its tokenizer (faster_whisper.tokenizer, the one
# WhisperX uses). They are the ones that can be pinned in `lyrics_language`; those without a free alignment model
# (zapada.lyrics.align_models) go by verses.
WHISPER_LANGUAGES = (
    "af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs", "cy", "da", "de", "el", "en",
    "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu", "ha", "haw", "he", "hi", "hr", "ht", "hu", "hy", "id", "is",
    "it", "ja", "jw", "ka", "kk", "km", "kn", "ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml", "mn",
    "mr", "ms", "mt", "my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt", "ro", "ru", "sa", "sd", "si", "sk",
    "sl", "sn", "so", "sq", "sr", "su", "sv", "sw", "ta", "te", "tg", "th", "tk", "tl", "tr", "tt", "uk", "ur", "uz",
    "vi", "yi", "yo", "zh", "yue",
)
