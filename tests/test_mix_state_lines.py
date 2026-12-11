"""How the lines of a section (Chorus 1, Trumpet 2) sound in the mixer: by difference with their section, and Play along
on a line that is not clean silences the whole section and makes the sibling lines sound in MIDI (docs/formats.md)."""
from __future__ import annotations

import pytest

from zapada.audio.mix_state import (
    CuratedMix,
    MixState,
    PartMode,
    TrackSettings,
    YourPart,
    base_term,
    is_original_mix,
    line_fallback_gains,
    meter_gains,
    part_gains,
    source_gains,
    source_pans,
)

STEMS = ("vocals", "drums", "bass", "guitar", "piano", "other", "lead_vocals", "backing_vocals")
CHOIR = CuratedMix(
    parents={"other/trumpet": "other"},
    lines={"backing_vocals~1": "backing_vocals", "backing_vocals~2": "backing_vocals",
           "backing_vocals~3": "backing_vocals", "other/trumpet~1": "other/trumpet",
           "other/trumpet~2": "other/trumpet"},
    dirty_lines=frozenset({"backing_vocals~1"}))


def state_with(your_part: str | None = None, mode: PartMode = PartMode.MUTED, **tracks: TrackSettings) -> MixState:
    return MixState(tracks={name.replace("__", "/").replace("_L", "~"): settings for name, settings in tracks.items()},
                    your_part=YourPart(track=your_part, mode=mode), is_your_part_enabled=your_part is not None)


def gains(state: MixState) -> dict[str, float]:
    return source_gains(state, STEMS, CHOIR)


def test_by_default_lines_are_not_read():
    result = gains(MixState())
    assert all(result[line] == 0.0 for line in CHOIR.lines)
    assert is_original_mix(MixState(), STEMS, CHOIR)


def test_muting_a_line_subtracts_it_from_its_section():
    result = gains(state_with(backing_vocals_L2=TrackSettings(is_muted=True)))
    assert result["backing_vocals~2"] == -1.0
    assert result["backing_vocals~1"] == 0.0 and result["backing_vocals~3"] == 0.0


def test_line_volume_follows_its_section():
    result = gains(state_with(other__trumpet=TrackSettings(volume_percent=50),
                              other__trumpet_L1=TrackSettings(volume_percent=0)))
    assert result["other/trumpet"] == pytest.approx(-0.5)
    assert result["other/trumpet~1"] == pytest.approx(-0.5)


def test_soloing_a_line_leaves_only_its_file():
    result = gains(state_with(other__trumpet_L2=TrackSettings(is_soloed=True)))
    assert result["other/trumpet~2"] == 1.0
    assert result["other"] == 0.0 and result["other/trumpet"] == 0.0 and result["other/trumpet~1"] == 0.0


def test_a_panned_line_adds_its_base_term():
    state = state_with(other__trumpet_L1=TrackSettings(pan_percent=50))
    result = gains(state)
    assert result["other/trumpet~1"] == 1.0 and result[base_term("other/trumpet~1")] == -1.0
    assert source_pans(state, STEMS, CHOIR)["other/trumpet~1"] == 0.5


def test_your_part_on_a_clean_line_removes_only_that_line():
    result = gains(state_with("other/trumpet~1"))
    assert result["other/trumpet~1"] == -1.0 and result["other/trumpet~2"] == 0.0
    assert line_fallback_gains(state_with("other/trumpet~1"), STEMS, CHOIR) == {}


def test_your_part_on_a_dirty_line_silences_the_section_and_plays_siblings_in_midi():
    state = state_with("backing_vocals~1")
    result = gains(state)
    assert result["backing_vocals"] == 0.0 and result["vocals"] == 0.0
    assert all(result[line] == 0.0 for line in ("backing_vocals~1", "backing_vocals~2", "backing_vocals~3"))
    assert line_fallback_gains(state, STEMS, CHOIR) == {"backing_vocals~2": 1.0, "backing_vocals~3": 1.0}


def test_guide_on_a_dirty_line_leaves_the_section_at_guide_and_completes_siblings():
    state = state_with("backing_vocals~1", PartMode.GUIDE)
    assert gains(state)["backing_vocals"] == pytest.approx(0.2)
    fallback = line_fallback_gains(state, STEMS, CHOIR)
    assert fallback["backing_vocals~2"] == pytest.approx(0.8)


def test_a_section_with_line_renders_plays_its_midi_line_by_line():
    state = state_with(other__trumpet_L1=TrackSettings(is_muted=True))
    result = part_gains(state, STEMS, ["other/trumpet", "other/trumpet~1", "other/trumpet~2"], CHOIR)
    assert result == {"other/trumpet": 0.0, "other/trumpet~1": 0.0, "other/trumpet~2": 1.0}
    assert part_gains(state, STEMS, ["other/trumpet"], CHOIR)["other/trumpet"] == 1.0


def test_meters_and_midi_parts_use_the_heard_gain():
    state = state_with(other__trumpet=TrackSettings(volume_percent=50))
    assert meter_gains(state, STEMS, CHOIR)["other/trumpet~2"] == pytest.approx(0.5)
    assert part_gains(state, STEMS, ["other/trumpet~2"], CHOIR)["other/trumpet~2"] == pytest.approx(0.5)
