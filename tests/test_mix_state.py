"""Estado del mezclador en obra.json: valores por omisión, ida y vuelta, y errores explícitos."""
import json

import pytest

from zapada.errors import CodedError
from zapada.mix_state import (
    DEFAULT_GUIDE_PERCENT, MixPreset, MixState, PartMode, TrackSettings, YourPart, apply_preset, is_original_mix,
    load_mix_state, read_mix_state, save_mix_state, source_gains,
)
from zapada.work import WorkPaths


def test_missing_block_gives_the_defaults():
    state = read_mix_state({"title": "Obra"})
    assert state == MixState()
    assert state.your_part.guide_percent == DEFAULT_GUIDE_PERCENT == 20
    assert state.is_your_part_enabled is False


def test_round_trip_keeps_every_field():
    state = MixState(tracks={"voz": TrackSettings(60, is_muted=True), "bajo": TrackSettings(100, is_soloed=True)},
                     expanded=["bateria"], your_part=YourPart("guitarra", PartMode.GUIDE, 35), is_your_part_enabled=True)
    assert read_mix_state({"mix": state.to_payload()}) == state


def test_guide_level_outside_five_to_fifty_is_an_error():
    with pytest.raises(CodedError) as error:
        read_mix_state({"mix": {"version": 1, "your_part": {"guide_percent": 60}}})
    assert error.value.info.code == "mix-state-invalid"


def test_unknown_part_mode_is_an_error_not_a_silent_default():
    with pytest.raises(CodedError) as error:
        read_mix_state({"mix": {"version": 1, "your_part": {"mode": "mudo"}}})
    assert error.value.info.code == "mix-state-invalid"


def test_volume_out_of_range_is_an_error():
    with pytest.raises(CodedError):
        read_mix_state({"mix": {"version": 1, "tracks": {"voz": {"volume": 150}}}})


def test_unknown_version_is_an_error():
    with pytest.raises(CodedError):
        read_mix_state({"mix": {"version": 2}})


def test_save_keeps_the_rest_of_the_work_document(tmp_path):
    root = tmp_path / "obra"
    (root / "Transcripcion").mkdir(parents=True)
    paths = WorkPaths(root)
    paths.work_file.write_text(json.dumps({"title": "Canción", "mode": {"value": "band"}}), encoding="utf-8")
    save_mix_state(paths, MixState(expanded=["voz"]))
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert document["title"] == "Canción" and document["mode"] == {"value": "band"}
    assert load_mix_state(paths).expanded == ["voz"]


def test_save_without_work_file_fails_explicitly(tmp_path):
    with pytest.raises(CodedError) as error:
        save_mix_state(WorkPaths(tmp_path / "nada"), MixState())
    assert error.value.info.code == "work-file-missing"


def test_part_mode_is_saved_with_its_stable_value():
    payload = MixState(your_part=YourPart("bass", PartMode.MUTED)).to_payload()
    assert payload["your_part"]["mode"] == "silenced"
    assert read_mix_state({"mix": payload}).your_part.mode == PartMode.MUTED


BAND = ("vocals", "drums", "bass", "guitar", "piano", "other")
REFINED = ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash",
           "bass", "guitar", "piano", "other")


def test_default_state_plays_every_parent_file_and_no_child():
    gains = source_gains(MixState(), REFINED)
    assert gains["vocals"] == gains["drums"] == gains["bass"] == 1.0
    assert all(gains[child] == 0.0 for child in ("lead_vocals", "kick", "crash"))
    assert is_original_mix(MixState(), REFINED)


def test_volume_and_mute_change_only_their_track():
    state = MixState(tracks={"bass": TrackSettings(50), "guitar": TrackSettings(is_muted=True)})
    gains = source_gains(state, BAND)
    assert gains["bass"] == 0.5 and gains["guitar"] == 0.0 and gains["piano"] == 1.0
    assert not is_original_mix(state, BAND)


def test_solo_leaves_only_the_soloed_tracks_and_mute_wins():
    state = MixState(tracks={"bass": TrackSettings(is_soloed=True), "piano": TrackSettings(is_muted=True, is_soloed=True)})
    gains = source_gains(state, BAND)
    assert gains == {"vocals": 0.0, "drums": 0.0, "bass": 1.0, "guitar": 0.0, "piano": 0.0, "other": 0.0}


def test_changing_a_child_switches_the_family_to_its_children_with_the_parent_volume():
    state = MixState(tracks={"drums": TrackSettings(50), "snare": TrackSettings(is_muted=True)})
    gains = source_gains(state, REFINED)
    assert gains["drums"] == 0.0 and gains["snare"] == 0.0
    assert gains["kick"] == gains["crash"] == 0.5
    assert gains["vocals"] == 1.0 and gains["lead_vocals"] == 0.0


def test_muting_the_parent_silences_its_children():
    state = MixState(tracks={"vocals": TrackSettings(is_muted=True), "lead_vocals": TrackSettings(80)})
    gains = source_gains(state, REFINED)
    assert gains["vocals"] == gains["lead_vocals"] == gains["backing_vocals"] == 0.0


def test_soloing_the_parent_lets_its_children_sound():
    state = MixState(tracks={"drums": TrackSettings(is_soloed=True), "kick": TrackSettings(70)})
    gains = source_gains(state, REFINED)
    assert gains["kick"] == 0.7 and gains["snare"] == 1.0 and gains["bass"] == 0.0


def test_your_part_muted_or_as_a_guide():
    state = MixState(your_part=YourPart("bass", PartMode.MUTED), is_your_part_enabled=True)
    assert source_gains(state, BAND)["bass"] == 0.0
    state.your_part.mode = PartMode.GUIDE
    assert source_gains(state, BAND)["bass"] == DEFAULT_GUIDE_PERCENT / 100
    state.is_your_part_enabled = False
    assert is_original_mix(state, BAND)


def test_your_part_on_a_child_track_uses_the_children():
    state = MixState(your_part=YourPart("lead_vocals", PartMode.MUTED), is_your_part_enabled=True)
    gains = source_gains(state, REFINED)
    assert gains["vocals"] == 0.0 and gains["lead_vocals"] == 0.0 and gains["backing_vocals"] == 1.0


def test_preset_all_resets_tracks_and_turns_play_along_off():
    state = MixState(tracks={"bass": TrackSettings(30)}, your_part=YourPart("bass"), is_your_part_enabled=True)
    result = apply_preset(state, MixPreset.ALL)
    assert result.tracks == {} and not result.is_your_part_enabled
    assert is_original_mix(result, BAND)
    assert state.tracks == {"bass": TrackSettings(30)}


def test_preset_without_my_part_keeps_the_saved_mode():
    state = MixState(your_part=YourPart("guitar", PartMode.GUIDE, 30), tracks={"piano": TrackSettings(10)})
    result = apply_preset(state, MixPreset.WITHOUT_MY_PART)
    assert result.is_your_part_enabled and result.tracks == {}
    assert source_gains(result, BAND)["guitar"] == 0.3


def test_preset_only_my_part_solos_the_part_without_play_along():
    state = MixState(your_part=YourPart("guitar"), is_your_part_enabled=True)
    result = apply_preset(state, MixPreset.ONLY_MY_PART)
    assert not result.is_your_part_enabled
    gains = source_gains(result, BAND)
    assert gains["guitar"] == 1.0 and sum(gains.values()) == 1.0


def test_preset_and_part_mode_values_are_the_saved_ones():
    assert MixPreset("all") is MixPreset.ALL and MixPreset("without_my_part") is MixPreset.WITHOUT_MY_PART
    assert MixPreset("only_my_part") is MixPreset.ONLY_MY_PART
    assert PartMode.MUTED == "silenced" and PartMode.GUIDE == "guide"


def test_chosen_instrument_round_trips_and_defaults_to_none():
    state = MixState(your_part=YourPart("other", instrument="alto-sax"))
    assert read_mix_state({"mix": state.to_payload()}).your_part.instrument == "alto-sax"
    assert read_mix_state({"mix": {"version": 1, "your_part": {"track": "piano"}}}).your_part.instrument is None


def test_instrument_that_is_not_text_is_an_error():
    with pytest.raises(CodedError) as error:
        read_mix_state({"mix": {"version": 1, "your_part": {"instrument": 7}}})
    assert error.value.info.code == "mix-state-invalid"
