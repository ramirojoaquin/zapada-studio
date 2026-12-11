"""Ids of the steps of a work (each one is a command of the CLI, `zapada-studio <id>`) and the resource each one
competes for. Kept apart from zapada.works.pipeline, which holds their dependency graph, so the modules that run a
step can name it without importing the graph (and the graph can import them)."""
from __future__ import annotations

from enum import Enum

FETCH_STAGE = "fetch"
DETECT_MODE_STAGE = "detect-mode"
SEPARATE_STEMS_STAGE = "separate-stems"
CURATE_STEMS_STAGE = "curate-stems"
TRANSCRIBE_AUDIO_STAGE = "transcribe-audio"
ANALYZE_STAGE = "analyze"
SEPARATE_VOCALS_STAGE = "separate-vocals"
LYRICS_STAGE = "lyrics"
SEPARATE_DRUMS_STAGE = "separate-drums"
SEPARATE_OTHERS_STAGE = "separate-others"
TRACKS_TRANSCRIPTION_STAGE = "transcribe-tracks"
PIANO_STEM_TRANSCRIPTION_STAGE = "transcribe-piano-stem"
SCORE_STAGE = "score"
IMPORT_SCORE_STAGE = "import-score"
CHORDS_STAGE = "chords"
STRUCTURE_STAGE = "structure"
BEATS_STAGE = "beats"

# On-demand steps, requested from the open work (the mixer's Optimize, the Part menu's Transcribe, the spectrogram of
# one track, the exports).
MIX_PROXY_STAGE = "mix-proxy"
TRACK_TRANSCRIPTION_STAGE = "transcribe-track"
TRACK_ANALYSIS_STAGE = "analyze-track"
# The lyrics of a recorded track (the `lyrics` command with `--track`): it is its own stage so that the lyrics row of
# the work does not show it as its own run, but it runs on the same engine and the same GPU resource.
TRACK_LYRICS_STAGE = "lyrics-track"
EXPORT_VIDEO_STAGE = "export-video"
EXPORT_AUDIO_STAGE = "export-audio"
CLEAN_AUDIO_STAGE = "clean-audio"
EXPORT_WORK_STAGE = "export-work"


class Resource(Enum):
    """What a step competes for: the queue runs at most 1 GPU step at a time and a few CPU or disk ones."""

    GPU = "gpu"
    CPU = "cpu"
