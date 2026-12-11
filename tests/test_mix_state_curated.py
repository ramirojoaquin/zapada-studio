"""How the curated Others units sound in the mixer: by difference
with their parent, with the children of a family always with their own values, and the folds with their SW track."""
from __future__ import annotations

import pytest

from zapada.audio.mix_state import (
    CuratedMix,
    MixHistory,
    MixState,
    PartMode,
    TrackSettings,
    is_original_mix,
    meter_gains,
    read_mix_state,
    source_gains,
)

STEMS = ("vocals", "drums", "bass", "guitar", "piano", "other")
BAND = CuratedMix(
    parents={"other/wind": "other", "other/trumpet": "other/wind", "other/saxophone": "other/wind",
             "other/organ": "other"},
    folds={"other/electric-guitar": "guitar"})


def state_with(**tracks: TrackSettings) -> MixState:
    return MixState(tracks={name.replace("__", "/"): settings for name, settings in tracks.items()})


def gains(state: MixState) -> dict[str, float]:
    return source_gains(state, STEMS, BAND)


def test_by_default_the_units_are_not_read_and_other_sounds_whole():
    result = gains(MixState())
    assert result["other"] == 1.0
    assert all(result[unit] == 0.0 for unit in (*BAND.parents, "other/electric-guitar"))
    assert is_original_mix(MixState(), STEMS, BAND)


def test_muting_the_sax_subtracts_only_the_sax_from_other():
    result = gains(state_with(other__saxophone=TrackSettings(is_muted=True)))
    assert result["other"] == 1.0 and result["other/saxophone"] == -1.0
    assert result["other/wind"] == 0.0 and result["other/trumpet"] == 0.0 and result["other/organ"] == 0.0


def test_soloing_a_unit_leaves_only_its_file():
    result = gains(state_with(other__trumpet=TrackSettings(is_soloed=True)))
    assert result["other/trumpet"] == 1.0
    assert all(value == 0.0 for name, value in result.items() if name != "other/trumpet")


def test_muting_other_silences_everything_inside_but_not_the_folded_guitar():
    result = gains(state_with(other=TrackSettings(is_muted=True)))
    assert result["other"] == 0.0 and all(result[unit] == 0.0 for unit in BAND.parents)
    assert result["guitar"] == 1.0 and result["other/electric-guitar"] == 1.0


def test_soloing_other_keeps_its_units_inside():
    result = gains(state_with(other=TrackSettings(is_soloed=True)))
    assert result["other"] == 1.0 and all(result[unit] == 0.0 for unit in BAND.parents)
    assert result["guitar"] == 0.0 and result["other/electric-guitar"] == -1.0


def test_a_unit_volume_multiplies_its_mothers():
    state = state_with(other=TrackSettings(50), other__wind=TrackSettings(60), other__saxophone=TrackSettings(25))
    result = gains(state)
    assert result["other"] == 0.5
    assert result["other/wind"] == pytest.approx(0.3 - 0.5)
    assert result["other/saxophone"] == pytest.approx(0.25 * 0.3 - 0.3)
    assert result["other/trumpet"] == 0.0
    assert meter_gains(state, STEMS, BAND)["other/saxophone"] == pytest.approx(0.075)
    assert meter_gains(state, STEMS, BAND)["other/organ"] == 0.5


def test_a_family_is_a_mother_like_any_other_and_its_children_always_count():
    """Muted Sax subtracts only the sax; M of the family silences its children; S of the family lets all of them
    sound."""
    result = gains(state_with(other__saxophone=TrackSettings(is_muted=True)))
    assert result["other/saxophone"] == -1.0 and result["other/wind"] == 0.0 and result["other"] == 1.0
    muted = gains(state_with(other__wind=TrackSettings(is_muted=True)))
    assert muted["other/wind"] == -1.0 and muted["other/trumpet"] == 0.0 and muted["other/saxophone"] == 0.0
    soloed = gains(state_with(other__wind=TrackSettings(is_soloed=True)))
    assert soloed["other"] == 0.0 and soloed["other/wind"] == 1.0 and soloed["other/trumpet"] == 0.0
    assert soloed["guitar"] == 0.0 and soloed["other/organ"] == 0.0
    assert meter_gains(state_with(other__wind=TrackSettings(is_soloed=True)), STEMS, BAND)["other/trumpet"] == 1.0


def test_soloing_one_child_of_a_family_plays_only_that_child():
    result = gains(state_with(other__saxophone=TrackSettings(is_soloed=True)))
    assert result["other/saxophone"] == 1.0
    assert all(value == 0.0 for name, value in result.items() if name != "other/saxophone")
    assert meter_gains(state_with(other__saxophone=TrackSettings(is_soloed=True)), STEMS, BAND)["other/trumpet"] == 0.0


def test_muting_the_folded_track_also_silences_what_was_folded_from_other():
    result = gains(state_with(guitar=TrackSettings(is_muted=True)))
    assert result["guitar"] == 0.0 and result["other/electric-guitar"] == -1.0 and result["other"] == 1.0


def test_play_along_on_a_unit_mutes_only_that_unit():
    """with the Sax unit of a band work only the sax is silenced."""
    state = MixState(is_your_part_enabled=True)
    state.your_part.track = "other/saxophone"
    result = gains(state)
    assert result["other"] == 1.0 and result["other/saxophone"] == -1.0
    state.your_part.mode = PartMode.GUIDE
    assert gains(state)["other/saxophone"] == pytest.approx(0.2 - 1.0)
    assert not is_original_mix(state, STEMS, BAND)


def test_play_along_on_a_child_of_a_family_mutes_only_that_child():
    state = MixState(is_your_part_enabled=True)
    state.your_part.track = "other/trumpet"
    assert gains(state)["other/trumpet"] == -1.0


def test_without_other_the_units_do_not_sound():
    result = source_gains(MixState(), ("vocals", "bass"), BAND)
    assert set(result) == {"vocals", "bass"}


def test_an_old_mix_with_subdivided_is_still_read_and_the_key_is_ignored():
    state = read_mix_state({"mix": {"version": 1, "subdivided": {"other/wind": False}, "expanded": ["other"]}})
    assert state == MixState(expanded=["other"])
    assert "subdivided" not in state.to_payload()


def test_undo_and_redo_bring_back_the_sound_and_keep_the_open_families():
    history = MixHistory()
    before = MixState(expanded=["other"])
    after = MixState(tracks={"other/trumpet": TrackSettings(is_soloed=True)}, expanded=["other"])
    assert history.record(before, after)
    undone = history.undo(MixState(tracks=after.tracks, expanded=["other", "drums"]))
    assert undone.tracks == {} and undone.expanded == ["other", "drums"]
    redone = history.redo(undone)
    assert redone.tracks == after.tracks and redone.expanded == ["other", "drums"]
