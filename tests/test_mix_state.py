"""Estado del mezclador en obra.json: valores por omisión, ida y vuelta, y errores explícitos."""
import json

import pytest

from zapada.audio.mix_state import (
    DEFAULT_GUIDE_PERCENT,
    MIX_HISTORY_LIMIT,
    MIX_HISTORY_MERGE_SECONDS,
    MixHistory,
    MixPreset,
    MixState,
    PartMode,
    TrackSettings,
    YourPart,
    apply_preset,
    is_original_mix,
    load_mix_state,
    read_mix_state,
    save_mix_state,
    source_gains,
    volume_slider,
)
from zapada.errors import CodedError
from zapada.works.work import WorkPaths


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



# Deshacer del mezclador (TRK-04)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def edited(state: MixState, **tracks: TrackSettings) -> MixState:
    result = state.copy()
    result.tracks.update(tracks)
    return result


def test_a_preset_right_after_dragging_a_volume_is_its_own_step():
    clock = FakeClock()
    history = MixHistory(clock=clock)
    base = MixState()
    dragged = edited(base, bass=TrackSettings(60))
    assert history.record(base, dragged, volume_slider("bass"))
    clock.now += 0.2
    assert history.record(dragged, apply_preset(dragged, MixPreset.ALL))
    assert history.undo(MixState()).tracks == dragged.tracks


def test_history_undoes_and_redoes_whole_states_and_a_new_edit_drops_the_redo():
    history = MixHistory(clock=FakeClock())
    first = MixState()
    second = edited(first, guitar=TrackSettings(is_muted=True))
    third = apply_preset(MixState(your_part=YourPart("bass")), MixPreset.ONLY_MY_PART)
    assert not history.can_undo() and history.undo(first) is None
    assert history.record(first, second) and history.record(second, third)
    assert history.undo(third).tracks == second.tracks
    assert history.undo(second).tracks == {} and not history.can_undo()
    assert history.redo(first).tracks == second.tracks
    assert history.can_redo()
    assert history.record(second, edited(second, piano=TrackSettings(50)))
    assert not history.can_redo() and history.redo(second) is None


def test_history_keeps_the_open_families_of_the_current_state():
    history = MixHistory(clock=FakeClock())
    before = MixState()
    after = edited(before, drums=TrackSettings(is_muted=True))
    history.record(before, after)
    current = after.copy()
    current.expanded = ["drums"]
    restored = history.undo(current)
    assert restored.tracks == {} and restored.expanded == ["drums"]


def test_dragging_one_slider_is_one_step_but_a_pause_or_another_slider_is_not():
    clock = FakeClock()
    history = MixHistory(clock=clock)
    state = MixState()
    steps = []
    for volume in (90, 80, 70):
        clock.now += 0.1
        after = edited(state, piano=TrackSettings(volume))
        steps.append(history.record(state, after, volume_slider("piano")))
        state = after
    assert steps == [True, False, False]
    clock.now += MIX_HISTORY_MERGE_SECONDS + 0.5
    after = edited(state, piano=TrackSettings(60))
    assert history.record(state, after, volume_slider("piano"))
    state = after
    clock.now += 0.1
    assert history.record(state, edited(state, bass=TrackSettings(50)), volume_slider("bass"))
    assert history.undo(edited(state, bass=TrackSettings(50))).tracks == {"piano": TrackSettings(60)}
    assert history.undo(state).tracks == {"piano": TrackSettings(70)}
    assert history.undo(MixState(tracks={"piano": TrackSettings(70)})).tracks == {}


def test_view_only_changes_are_not_steps_and_the_history_has_a_limit():
    history = MixHistory(limit=3, clock=FakeClock())
    state = MixState()
    folded = state.copy()
    folded.expanded = ["vocals"]
    assert not history.record(state, folded)
    assert MIX_HISTORY_LIMIT == 100
    for index in range(5):
        after = edited(state, **{f"track{index}": TrackSettings(is_muted=True)})
        history.record(state, after)
        state = after
    undone = 0
    while history.undo(state) is not None:
        undone += 1
    assert undone == 3


def test_a_fractional_volume_round_trips_and_integers_from_older_files_still_load():
    state = MixState(tracks={"voz": TrackSettings(0.1234), "bajo": TrackSettings(60)})
    assert read_mix_state({"mix": state.to_payload()}) == state
    assert read_mix_state({"mix": {"version": 1, "tracks": {"voz": {"volume": 45}}}}).tracks["voz"].volume_percent == 45
    for invalid in (100.5, -0.1, True, "50"):
        with pytest.raises(CodedError):
            read_mix_state({"mix": {"version": 1, "tracks": {"voz": {"volume": invalid}}}})


@pytest.mark.parametrize("mix", [
    [1, 2], 3, {"version": 1, "tracks": []}, {"version": 1, "tracks": {"bass": 5}},
    {"version": 1, "your_part": []}, {"version": 1, "your_part": {"track": 3}}, {"version": 1, "expanded": "vocals"}])
def test_a_mix_block_of_the_wrong_shape_is_mix_state_invalid(mix):
    with pytest.raises(CodedError) as caught:
        read_mix_state({"mix": mix})
    assert caught.value.info.code == "mix-state-invalid"


def save_mixes(root: str, count: int) -> None:
    paths = WorkPaths(__import__("pathlib").Path(root))
    for index in range(count):
        save_mix_state(paths, MixState(tracks={"bass": TrackSettings(volume_percent=index)}))


def test_saving_the_mix_while_another_process_updates_obra_json_loses_nothing(tmp_path):
    import multiprocessing

    from zapada.works.work import read_work_document, update_work_document
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Obra"}), encoding="utf-8")
    worker = multiprocessing.get_context("spawn").Process(target=save_mixes, args=(str(tmp_path), 40))
    worker.start()
    for index in range(40):
        update_work_document(paths, lambda document, key=f"step-{index}": document.update({key: True}))
    worker.join(60)
    assert worker.exitcode == 0
    document = read_work_document(paths)
    assert all(document[f"step-{index}"] for index in range(40))
    assert load_mix_state(paths).settings("bass").volume_percent == 39
