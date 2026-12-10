"""Nombres de las 24 tonalidades en el idioma de la interfaz ("E minor" se lee "Mi menor") y su transposición."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

from zapada.app.ui.live_text import translate
from zapada.score.harmony import ALL_KEYS, Key

# Cada etiqueta de `Key.label()` es su propia clave de traducción; el español usa notas latinas (Sib, Reb, Fa#).
KEY_LABELS = (
    QT_TRANSLATE_NOOP("KeyNames", "C major"), QT_TRANSLATE_NOOP("KeyNames", "G major"),
    QT_TRANSLATE_NOOP("KeyNames", "D major"), QT_TRANSLATE_NOOP("KeyNames", "A major"),
    QT_TRANSLATE_NOOP("KeyNames", "E major"), QT_TRANSLATE_NOOP("KeyNames", "B major"),
    QT_TRANSLATE_NOOP("KeyNames", "F# major"), QT_TRANSLATE_NOOP("KeyNames", "Db major"),
    QT_TRANSLATE_NOOP("KeyNames", "Ab major"), QT_TRANSLATE_NOOP("KeyNames", "Eb major"),
    QT_TRANSLATE_NOOP("KeyNames", "Bb major"), QT_TRANSLATE_NOOP("KeyNames", "F major"),
    QT_TRANSLATE_NOOP("KeyNames", "A minor"), QT_TRANSLATE_NOOP("KeyNames", "E minor"),
    QT_TRANSLATE_NOOP("KeyNames", "B minor"), QT_TRANSLATE_NOOP("KeyNames", "F# minor"),
    QT_TRANSLATE_NOOP("KeyNames", "C# minor"), QT_TRANSLATE_NOOP("KeyNames", "G# minor"),
    QT_TRANSLATE_NOOP("KeyNames", "Eb minor"), QT_TRANSLATE_NOOP("KeyNames", "Bb minor"),
    QT_TRANSLATE_NOOP("KeyNames", "F minor"), QT_TRANSLATE_NOOP("KeyNames", "C minor"),
    QT_TRANSLATE_NOOP("KeyNames", "G minor"), QT_TRANSLATE_NOOP("KeyNames", "D minor"),
)


def key_display_name(key: Key) -> str:
    """El nombre de la tonalidad en el idioma vigente."""
    return translate("KeyNames", key.label())


def transpose_key(key: Key | None, semitones: int) -> Key | None:
    """La tonalidad `semitones` más arriba, con el mismo modo (la de armadura más corta entre las 24)."""
    if key is None or semitones % 12 == 0:
        return key
    target = (key.tonic_pitch_class() + semitones) % 12
    candidates = [other for other in ALL_KEYS if other.mode == key.mode and other.tonic_pitch_class() == target]
    return min(candidates, key=lambda other: abs(other.sharps))
