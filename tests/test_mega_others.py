"""53-head Mega: verification of the official checkpoint (MEGA-02), overlap window and the separate-others
stage over a manifest (the silent "others" track does not apply; the rest is tested with the fake separator)."""
import json
import sys
from pathlib import Path

import numpy as np
from curated_work import write_stem_curation

from zapada.runtime.model_downloads import load_models
from zapada.separation import curation
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works import pipeline
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import mega_others


def test_the_official_hash_constant_is_a_sha256():
    assert len(mega_others.MEGA_CHECKPOINT_SHA256) == 64
    assert set(mega_others.MEGA_CHECKPOINT_SHA256) <= set("0123456789abcdef")


def test_windowing_fades_in_and_out_and_is_flat_between():
    window = mega_others.windowing_array(100, 10)
    assert window[0] == 0.0 and window[-1] == 0.0
    assert np.all(window[10:90] == 1.0)
    assert np.all(np.diff(window[:10]) >= 0) and np.all(np.diff(window[-10:]) <= 0)


def test_other_in_discarded_means_separate_others_is_not_applicable(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.stems_dir.mkdir()
    paths.work_file.write_text("{}", encoding="utf-8")
    pipeline.record_mode(paths, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_manifest(paths.stems_manifest_file,
                   StemsManifest(44100, stems=[StemEntry("other", "other.flac", "m", -80.0)]))
    write_stem_curation(paths, {"other": -60.0}, discarded=("other",))
    state = pipeline.derive_stage_state(paths, "separate-others")
    assert state.status == StageStatus.NOT_APPLICABLE
    assert state.reason == pipeline.REASON_OTHER_DISCARDED


def test_separate_others_is_done_when_curation_json_has_the_mega_part(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.stems_dir.mkdir()
    write_manifest(paths.stems_manifest_file,
                   StemsManifest(44100, stems=[StemEntry("other", "other.flac", "m", -20.0)]))
    write_stem_curation(paths, {"other": -2.0})
    assert pipeline.derive_stage_state(paths, "separate-others").status != StageStatus.DONE
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload.update(heads=[], units=[], discarded=[], folds=[], questions=[])
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    loaded = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    assert loaded["version"] == curation.CURATION_VERSION == 3 and "mix" in loaded
    assert pipeline.derive_stage_state(paths, "separate-others").status == StageStatus.DONE


def test_the_mega_weights_come_from_the_manifest_with_the_official_release():
    mega = load_models()[mega_others.MEGA_MODEL_ID]
    assert {model_file.name for model_file in mega.files} == {mega_others.MEGA_CHECKPOINT_NAME,
                                                               mega_others.MEGA_CONFIG_NAME}
    for model_file in mega.files:
        assert model_file.urls == (
            "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.21/"
            + model_file.name,)
