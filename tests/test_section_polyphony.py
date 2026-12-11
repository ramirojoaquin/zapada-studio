"""Polyphony of a track (TRN-06): voices per frame of the Basic Pitch output and the section rule, plus when a
track is measured and which mode the measurement gives it."""
import numpy as np
import pytest

from zapada.instruments.catalog import load_catalog
from zapada.transcription.section_polyphony import (
    MIN_ACTIVE_FRAMES,
    SECTION_POLYPHONY,
    drop_high_overtones,
    frame_levels,
    frame_voices,
    is_section,
    measure_polyphony,
)
from zapada.transcription.track_notes import can_be_section, section_mode

FRAMES = 200


def posteriorgram(voices_by_frame: list[tuple[int, ...]], strength: float = 0.8) -> np.ndarray:
    note = np.zeros((len(voices_by_frame), 88), dtype=np.float32)
    for frame, pitches in enumerate(voices_by_frame):
        for pitch in pitches:
            note[frame, pitch] = strength
    return note


def test_a_frame_counts_separate_peaks_as_voices():
    assert frame_voices(posteriorgram([(30, 34, 37)])[0]) == 3


def test_overtones_and_neighbours_of_a_stronger_pitch_are_not_voices():
    frame = posteriorgram([(30,)])[0]
    frame[30 + 12] = 0.6
    frame[30 + 19] = 0.5
    frame[31] = 0.4
    assert frame_voices(frame) == 1


def test_a_peak_below_the_threshold_is_not_a_voice():
    frame = posteriorgram([(30,)])[0]
    frame[35] = 0.2
    assert frame_voices(frame) == 1


def test_one_line_measures_zero_and_two_lines_measure_one():
    level = np.zeros(FRAMES)
    assert measure_polyphony(posteriorgram([(30,)] * FRAMES), level) == 0.0
    assert measure_polyphony(posteriorgram([(30, 34)] * FRAMES), level) == 1.0


def test_only_frames_where_the_track_sounds_count():
    voices = [(30, 34)] * (FRAMES // 2) + [(30,)] * (FRAMES // 2)
    level = np.concatenate([np.full(FRAMES // 2, -60.0), np.zeros(FRAMES // 2)])
    assert measure_polyphony(posteriorgram(voices), level) == 0.0


def test_too_few_sounding_frames_measure_as_a_solo_line():
    voices = [(30, 34)] * (MIN_ACTIVE_FRAMES - 1) + [()] * FRAMES
    assert measure_polyphony(posteriorgram(voices), np.zeros(len(voices))) == 0.0


def test_frame_levels_follow_the_audio_level():
    audio = np.concatenate([np.full(1000, 0.1), np.full(1000, 0.001)]).astype(np.float32)
    levels = frame_levels(audio, 100.0, 20)
    assert levels[0] == pytest.approx(-20.0, abs=0.1) and levels[15] == pytest.approx(-60.0, abs=0.1)


def test_the_section_rule_sits_between_the_measured_solos_and_sections():
    assert not is_section(0.30) and is_section(0.56)
    assert is_section(SECTION_POLYPHONY)


@pytest.mark.parametrize("track, instrument, expected", [
    ("other/violin", "violin", True),
    ("other/cello", "cello", True),
    ("other/wind", "alto-sax", True),
    ("other/trumpet", "trumpet-bb", True),
    ("other/strings", "roll", False),
    ("lead_vocals", "tenor", False),
    ("bass", "bass-4-string", False),
    ("other/violin", "guitar", False),
])
def test_only_curated_heads_with_a_one_voice_sheet_of_strings_or_winds_are_measured(track, instrument, expected):
    assert can_be_section(load_catalog().get(instrument), track) == expected


def test_a_measured_section_goes_with_several_voices_except_with_swift_f0():
    assert section_mode("monophonic", 0.8, "basic-pitch") == "polyphonic"
    assert section_mode("monophonic", 0.8, "transkun") == "polyphonic"
    assert section_mode("monophonic", 0.8, "swift-f0") == "monophonic"
    assert section_mode("monophonic", 0.1, "basic-pitch") == "monophonic"
    assert section_mode("monophonic", None, "basic-pitch") == "monophonic"
    assert section_mode("polyphonic", 0.0, "basic-pitch") == "polyphonic"


def test_a_section_loses_the_weaker_high_overtones_but_keeps_octaves_and_louder_notes():
    def event(pitch, amplitude, start=0.0, end=1.0):
        return {"pitch": pitch, "start": start, "end": end, "amplitude": amplitude}

    kept = [event(65, 0.8), event(77, 0.4), event(89, 0.9), event(96, 0.3, start=1.0, end=2.0)]
    dropped = [event(89, 0.3), event(96, 0.2, start=0.5)]
    assert drop_high_overtones(kept + dropped) == kept
