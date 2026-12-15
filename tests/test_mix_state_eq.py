"""Per-track equalizer in the mixer state: saving, undo, inheritance between parents and children and of
curated units, and when the original audio applies."""
from __future__ import annotations

import pytest

from zapada.audio.equalizer import EqSettings
from zapada.audio.mix_state import (
    CuratedMix,
    MixHistory,
    MixState,
    TrackSettings,
    base_term,
    eq_slider,
    is_original_mix,
    part_eqs,
    read_mix_state,
    source_eqs,
    source_gains,
)
from zapada.errors import CodedError

STEMS = ("vocals", "lead_vocals", "backing_vocals", "drums", "bass", "other")
CURATED = CuratedMix(parents={"other/woodwind": "other"})
BRIGHT = EqSettings(high_db=6.0)
WARM = EqSettings(low_db=4.0, high_pass_hz=60.0)


def test_eq_round_trips_and_flat_is_not_saved():
    state = MixState(tracks={"bass": TrackSettings(eq=WARM), "drums": TrackSettings(volume_percent=50)})
    payload = state.to_payload()
    assert "eq" not in payload["tracks"]["drums"]
    assert read_mix_state({"mix": payload}).tracks["bass"].eq == WARM


def test_eq_out_of_range_is_an_explicit_error():
    payload = MixState(tracks={"bass": TrackSettings()}).to_payload()
    payload["tracks"]["bass"]["eq"] = {"low": 30}
    with pytest.raises(CodedError):
        read_mix_state({"mix": payload})


def test_default_state_has_no_eq_and_is_original():
    assert source_eqs(MixState(), STEMS, CURATED) == {}
    assert is_original_mix(MixState(), STEMS, CURATED)


def test_eq_makes_the_mix_not_original():
    assert not is_original_mix(MixState(tracks={"bass": TrackSettings(eq=BRIGHT)}), STEMS, CURATED)


def test_a_child_sounds_with_the_chain_of_its_parent_then_its_own():
    state = MixState(tracks={"vocals": TrackSettings(eq=BRIGHT), "lead_vocals": TrackSettings(eq=WARM)})
    eqs = source_eqs(state, STEMS, CURATED)
    assert eqs["vocals"] == (BRIGHT,)
    assert eqs["lead_vocals"] == (BRIGHT, WARM)
    assert eqs["backing_vocals"] == (BRIGHT,)


def test_a_unit_with_its_own_eq_sounds_apart_from_its_base():
    state = MixState(tracks={"other/woodwind": TrackSettings(eq=BRIGHT)})
    eqs = source_eqs(state, STEMS, CURATED)
    gains = source_gains(state, STEMS, CURATED)
    assert eqs["other/woodwind"] == (BRIGHT,)
    assert base_term("other/woodwind") not in eqs
    assert gains["other/woodwind"] == 1.0
    assert gains[base_term("other/woodwind")] == -1.0


def test_a_unit_inherits_the_eq_of_its_base_without_splitting():
    state = MixState(tracks={"other": TrackSettings(eq=BRIGHT)})
    eqs = source_eqs(state, STEMS, CURATED)
    assert eqs["other"] == eqs["other/woodwind"] == (BRIGHT,)
    assert source_gains(state, STEMS, CURATED).get(base_term("other/woodwind")) is None


def test_part_eqs_follow_the_track():
    state = MixState(tracks={"bass": TrackSettings(eq=WARM)})
    assert part_eqs(state, STEMS, ["bass", "drums"], CURATED) == {"bass": (WARM,)}


def test_eq_steps_of_the_same_knob_merge_in_the_history():
    now = [0.0]
    history = MixHistory(clock=lambda: now[0])
    before = MixState()
    middle = MixState(tracks={"bass": TrackSettings(eq=EqSettings(low_db=1.0))})
    after = MixState(tracks={"bass": TrackSettings(eq=EqSettings(low_db=2.0))})
    assert history.record(before, middle, eq_slider("bass", "low"))
    assert not history.record(middle, after, eq_slider("bass", "low"))
    restored = history.undo(after)
    assert restored is not None
    assert restored.settings("bass").eq == EqSettings()
