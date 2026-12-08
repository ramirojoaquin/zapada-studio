"""Panorama por pista en el estado de la mezcla: persistencia, valores inválidos y panorama de cada archivo."""
import pytest

from zapada.audio.mix_state import (
    MixState,
    TrackSettings,
    is_original_mix,
    pan_slider,
    read_mix_state,
    source_pans,
    volume_slider,
)
from zapada.errors import CodedError


def test_pan_round_trips_and_old_files_without_it_open_centered():
    state = MixState(tracks={"bass": TrackSettings(80, pan_percent=-30), "drums": TrackSettings(pan_percent=100)})
    assert read_mix_state({"mix": state.to_payload()}) == state
    old = {"mix": {"version": 1, "tracks": {"bass": {"volume": 50, "muted": False, "soloed": False}}}}
    assert read_mix_state(old).tracks["bass"].pan_percent == 0


def test_pan_outside_minus_100_to_100_is_an_error():
    with pytest.raises(CodedError) as error:
        read_mix_state({"mix": {"version": 1, "tracks": {"bass": {"pan": 101}}}})
    assert error.value.info.code == "mix-state-invalid"


def test_a_panned_track_is_not_the_original_mix():
    names = ["bass", "drums"]
    assert is_original_mix(MixState(), names)
    assert not is_original_mix(MixState(tracks={"bass": TrackSettings(pan_percent=10)}), names)


def test_pan_of_a_child_adds_to_its_parent_and_is_clamped():
    names = ["drums", "kick", "snare"]
    state = MixState(tracks={"drums": TrackSettings(pan_percent=60), "kick": TrackSettings(pan_percent=-20),
                             "snare": TrackSettings(pan_percent=60)})
    pans = source_pans(state, names)
    assert pans["kick"] == pytest.approx(0.4)
    assert pans["snare"] == 1.0
    assert pans["drums"] == pytest.approx(0.6)


def test_pan_slider_is_its_own_history_key():
    assert pan_slider("bass") != volume_slider("bass")
