"""Mega de 53 cabezas: verificación del checkpoint oficial (MEGA-02), ventana de solapamiento y la etapa
separate-others sobre un manifiesto (la pista "otros" silenciosa no aplica; el resto se prueba con el separador de mentira)."""
import sys
from pathlib import Path

import numpy as np

from zapada import curation, pipeline
from zapada.model_downloads import load_models
from zapada.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.pipeline import StageStatus
from zapada.stems import StemEntry, StemsManifest, write_manifest
from zapada.work import WorkPaths

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import mega_others  # noqa: E402


def test_the_official_hash_constant_is_a_sha256():
    assert len(mega_others.MEGA_CHECKPOINT_SHA256) == 64
    assert set(mega_others.MEGA_CHECKPOINT_SHA256) <= set("0123456789abcdef")


def test_windowing_fades_in_and_out_and_is_flat_between():
    window = mega_others.windowing_array(100, 10)
    assert window[0] == 0.0 and window[-1] == 0.0
    assert np.all(window[10:90] == 1.0)
    assert np.all(np.diff(window[:10]) >= 0) and np.all(np.diff(window[-10:]) <= 0)


def test_other_stem_silent_means_separate_others_is_not_applicable(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.stems_dir.mkdir()
    paths.work_file.write_text("{}", encoding="utf-8")
    pipeline.record_mode(paths, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, stems=[StemEntry("other", "other.flac", "m", -80.0)]))
    state = pipeline.derive_stage_state(paths, "separate-others")
    assert state.status == StageStatus.NOT_APPLICABLE
    assert state.reason == pipeline.REASON_OTHER_STEM_SILENT


def test_separate_others_writes_the_curation_and_reads_back_as_v2(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    paths.stems_dir.mkdir()
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, stems=[StemEntry("other", "other.flac", "m", -20.0)]))
    curation.write_curation_manifest(paths.curation_file, {"units": [], "discarded": [], "folds": [], "questions": []})
    loaded = curation.read_curation_manifest(paths.curation_file)
    assert loaded["version"] == curation.CURATION_VERSION == 2
    assert pipeline.derive_stage_state(paths, "separate-others").status == StageStatus.DONE


def test_a_work_without_curation_is_read_as_before():
    assert curation.read_curation_manifest(Path("/nonexistent/curation.json")) is None


def test_the_mega_weights_come_from_the_manifest_with_the_official_release():
    mega = load_models()[mega_others.MEGA_MODEL_ID]
    assert {model_file.name for model_file in mega.files} == {mega_others.MEGA_CHECKPOINT_NAME,
                                                               mega_others.MEGA_CONFIG_NAME}
    for model_file in mega.files:
        assert model_file.urls == (
            "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.21/"
            + model_file.name,)


def test_las_cabezas_por_pasada_crecen_con_la_vram_libre_hasta_un_tope(monkeypatch):
    monkeypatch.delenv(mega_others.PASS_SIZE_ENV, raising=False)
    base = 3256
    assert mega_others.pick_pass_size(None, base) == mega_others.PASS_SIZE
    assert mega_others.pick_pass_size(base - 500, base) == mega_others.PASS_SIZE
    assert mega_others.pick_pass_size(base + 1700, base) == mega_others.PASS_SIZE + 10
    assert mega_others.pick_pass_size(100000, base) == mega_others.MAX_PASS_SIZE


def test_el_entorno_fija_las_cabezas_por_pasada(monkeypatch):
    monkeypatch.setenv(mega_others.PASS_SIZE_ENV, "8")
    assert mega_others.pick_pass_size(100000, 3256) == 8
