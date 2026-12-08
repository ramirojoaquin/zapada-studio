"""Filtros de los diálogos de abrir archivo (obras nuevas y partituras), armados con las extensiones de zapada.works.media."""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QCoreApplication

from zapada.works.media import (
    AUDIO_SUFFIXES,
    MEDIA_SUFFIXES,
    MIDI_SUFFIXES,
    SCORE_NOTATION_SUFFIXES,
    SCORE_OPTICAL_SUFFIXES,
    SCORE_SUFFIXES,
    VIDEO_SUFFIXES,
)


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def glob_patterns(suffixes: Iterable[str]) -> str:
    return " ".join(f"*{suffix}" for suffix in suffixes)


def media_file_filters() -> str:
    """Filtros para abrir un video, un audio, un MIDI o una partitura como obra nueva."""
    return ";;".join([
        translate("FileFilters", "Video, audio, MIDI and scores ({patterns})").format(patterns=glob_patterns(MEDIA_SUFFIXES)),
        translate("FileFilters", "Video ({patterns})").format(patterns=glob_patterns(VIDEO_SUFFIXES)),
        translate("FileFilters", "Audio ({patterns})").format(patterns=glob_patterns(AUDIO_SUFFIXES)),
        translate("FileFilters", "MIDI ({patterns})").format(patterns=glob_patterns(MIDI_SUFFIXES)),
        translate("FileFilters", "Scores ({patterns})").format(patterns=glob_patterns(SCORE_SUFFIXES)),
        translate("FileFilters", "All files (*)"),
    ])


def score_file_filters() -> str:
    """Filtros para importar una partitura: impresa o escaneada (reconocimiento óptico) o en notación digital."""
    return ";;".join([
        translate("FileFilters", "Scores ({patterns})").format(patterns=glob_patterns(SCORE_SUFFIXES)),
        translate("FileFilters", "Printed or scanned scores ({patterns})").format(
            patterns=glob_patterns(SCORE_OPTICAL_SUFFIXES)),
        translate("FileFilters", "Digital notation ({patterns})").format(
            patterns=glob_patterns(SCORE_NOTATION_SUFFIXES)),
        translate("FileFilters", "All files (*)"),
    ])
