"""Filters of the open file dialogs (new works and scores), built from the extensions of zapada.works.media."""
from __future__ import annotations

from collections.abc import Iterable

from zapada.app.ui.live_text import translate
from zapada.works.media import (
    AUDIO_SUFFIXES,
    MEDIA_SUFFIXES,
    MIDI_SUFFIXES,
    SCORE_NOTATION_SUFFIXES,
    SCORE_OPTICAL_SUFFIXES,
    SCORE_SUFFIXES,
    VIDEO_SUFFIXES,
)


def glob_patterns(suffixes: Iterable[str]) -> str:
    return " ".join(f"*{suffix}" for suffix in suffixes)


def media_file_filters() -> str:
    """Filters to open a video, an audio, a MIDI or a score as a new work."""
    return ";;".join([
        translate("FileFilters",
                  "Video, audio, MIDI and scores ({patterns})").format(patterns=glob_patterns(MEDIA_SUFFIXES)),
        translate("FileFilters", "Video ({patterns})").format(patterns=glob_patterns(VIDEO_SUFFIXES)),
        translate("FileFilters", "Audio ({patterns})").format(patterns=glob_patterns(AUDIO_SUFFIXES)),
        translate("FileFilters", "MIDI ({patterns})").format(patterns=glob_patterns(MIDI_SUFFIXES)),
        translate("FileFilters", "Scores ({patterns})").format(patterns=glob_patterns(SCORE_SUFFIXES)),
        translate("FileFilters", "All files (*)"),
    ])


def score_file_filters() -> str:
    """Filters to import a score: printed or scanned (optical recognition) or in digital notation."""
    return ";;".join([
        translate("FileFilters", "Scores ({patterns})").format(patterns=glob_patterns(SCORE_SUFFIXES)),
        translate("FileFilters", "Printed or scanned scores ({patterns})").format(
            patterns=glob_patterns(SCORE_OPTICAL_SUFFIXES)),
        translate("FileFilters", "Digital notation ({patterns})").format(
            patterns=glob_patterns(SCORE_NOTATION_SUFFIXES)),
        translate("FileFilters", "All files (*)"),
    ])
