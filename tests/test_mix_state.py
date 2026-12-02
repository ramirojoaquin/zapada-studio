"""Estado del mezclador en obra.json: valores por omisión, ida y vuelta, y errores explícitos."""
import json

import pytest

from zapada.errors import CodedError
from zapada.mix_state import (
    DEFAULT_GUIDE_PERCENT, MODE_GUIDE, MixState, TrackSettings, YourPart, load_mix_state, read_mix_state, save_mix_state,
)
from zapada.work import WorkPaths


def test_missing_block_gives_the_defaults():
    state = read_mix_state({"title": "Obra"})
    assert state == MixState()
    assert state.your_part.guide_percent == DEFAULT_GUIDE_PERCENT == 20
    assert state.is_your_part_enabled is False


def test_round_trip_keeps_every_field():
    state = MixState(tracks={"voz": TrackSettings(60, is_muted=True), "bajo": TrackSettings(100, is_soloed=True)},
                     expanded=["bateria"], your_part=YourPart("guitarra", MODE_GUIDE, 35), is_your_part_enabled=True)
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
