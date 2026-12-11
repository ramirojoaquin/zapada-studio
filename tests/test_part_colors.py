"""The notes of a part have one color in every viewer, on screen and in the exported video: a curated unit takes its
family's, a line of a split section its section's (VIS-01)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from zapada.app.ui import theme
from zapada.app.viewers.song_viewers import SongViewers
from zapada.app.viewers.video_frames import build_drum_frame, build_voice_frame
from zapada.app.viewers.viewer_menus import part_notes_color
from zapada.works.parts import MIX_PART, Part


@pytest.fixture(autouse=True)
def application(qapp):
    return qapp


def curated_part(family: str, instrument: str) -> Part:
    return Part(track=f"other/{family}", suggested_instrument=instrument, instrument=instrument,
                notes_source=f"track-other-{family}", has_notes=False, reason="", stage="transcribe-track",
                name=family.title(), family=family)


def section_line(section: str, line: int) -> Part:
    return Part(track=f"{section}-{line}", suggested_instrument="voice-alto", instrument="voice-alto",
                notes_source=f"track-{section}-{line}", has_notes=False, reason="", stage="transcribe-track",
                section=section, line=line)


def video_notes() -> SimpleNamespace:
    """What the video's frame builders read from a work with no notes and no lyrics yet."""
    plan = SimpleNamespace(viewer_options={}, transpose=0)
    return SimpleNamespace(plan=plan, part_index=lambda part: None, measure_times=lambda: np.zeros(0),
                           lyric_lines=lambda: [])


def screen_colors(part: Part) -> tuple:
    stage = MagicMock()
    viewers = SongViewers(stage, MagicMock())
    viewers._apply_drums(part, None)
    viewers._apply_voice(None, part, None, 0)
    return stage.drums.set_note_color.call_args.args[0], stage.voice.set_note_color.call_args.args[0]


@pytest.mark.parametrize(("part", "expected"), [
    (curated_part("percussion", "drums"), theme.FAMILY_COLORS["percussion"]),
    (curated_part("voice", "voice-soprano"), theme.FAMILY_COLORS["voice"]),
    (section_line("backing_vocals", 2), theme.TRACK_COLORS["backing_vocals"]),
])
def test_drums_and_voice_paint_a_part_in_the_same_color_on_screen_and_in_the_video(part, expected):
    drums, voice = screen_colors(part)
    video_drums = build_drum_frame(video_notes(), part).scene.note_color
    video_voice = build_voice_frame(video_notes(), part).scene.note_color
    assert drums == voice == expected
    assert video_drums == video_voice == expected


def test_the_main_part_is_painted_with_the_right_hand_color():
    assert part_notes_color(None) == theme.RIGHT_HAND
    main_part = Part(track=MIX_PART, suggested_instrument="piano", instrument="piano", notes_source="audio",
                     has_notes=True, reason="", stage="transcribe-audio")
    assert part_notes_color(main_part) == theme.RIGHT_HAND
