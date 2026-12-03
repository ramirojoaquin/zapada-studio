"""Mega de 53 cabezas: verificación del checkpoint oficial (MEGA-02), ventana de solapamiento y la etapa
separate-others sobre un manifiesto (la pista "otros" silenciosa no aplica; el resto se prueba con el separador de mentira)."""
import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

from zapada import curation, pipeline
from zapada.errors import CodedError
from zapada.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.pipeline import StageStatus
from zapada.stems import StemEntry, StemsManifest, write_manifest
from zapada.work import WorkPaths

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import mega_others  # noqa: E402


def test_missing_checkpoint_fails_with_its_code_and_the_official_origin(tmp_path):
    with pytest.raises(CodedError) as error:
        mega_others.verify_checkpoint(tmp_path / mega_others.MEGA_CHECKPOINT_NAME)
    assert error.value.info.code == "mega-checkpoint-missing"
    assert error.value.info.params["origin"] == mega_others.MEGA_RELEASE_URL


def test_a_checkpoint_that_is_not_the_official_one_is_rejected_by_hash(tmp_path):
    fake = tmp_path / mega_others.MEGA_CHECKPOINT_NAME
    fake.write_bytes(b"otro checkpoint")
    with pytest.raises(CodedError) as error:
        mega_others.verify_checkpoint(fake)
    assert error.value.info.code == "mega-checkpoint-hash"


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


def official_file(directory: Path, content: bytes) -> mega_others.ModelFile:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "model.ckpt").write_bytes(content)
    return mega_others.ModelFile("model.ckpt", hashlib.sha256(content).hexdigest())


def test_the_model_is_downloaded_from_its_origin_and_verified_on_first_use(tmp_path, monkeypatch):
    model_file = official_file(tmp_path / "origin", b"pesos oficiales")
    monkeypatch.setattr(mega_others, "MEGA_DOWNLOAD_URL", (tmp_path / "origin").as_uri())
    progress = []
    target = mega_others.download_model_file(model_file, tmp_path / "models", lambda done, total: progress.append(done))
    assert target.read_bytes() == b"pesos oficiales"
    assert progress[-1] == len(b"pesos oficiales")
    assert not (tmp_path / "models" / "model.ckpt.part").exists()
    mega_others.verify_model_file(target, model_file.sha256)


def test_a_download_that_is_not_the_official_file_is_rejected_and_not_kept(tmp_path, monkeypatch):
    model_file = official_file(tmp_path / "origin", b"pesos oficiales")
    (tmp_path / "origin" / "model.ckpt").write_bytes(b"otros pesos")
    monkeypatch.setattr(mega_others, "MEGA_DOWNLOAD_URL", (tmp_path / "origin").as_uri())
    with pytest.raises(CodedError) as error:
        mega_others.download_model_file(model_file, tmp_path / "models", lambda done, total: None)
    assert error.value.info.code == "mega-checkpoint-hash"
    assert list((tmp_path / "models").iterdir()) == []


def test_an_unreachable_origin_fails_with_the_download_code_and_its_url(tmp_path, monkeypatch):
    monkeypatch.setattr(mega_others, "MEGA_DOWNLOAD_URL", (tmp_path / "missing").as_uri())
    model_file = mega_others.ModelFile("model.ckpt", "0" * 64)
    with pytest.raises(CodedError) as error:
        mega_others.download_model_file(model_file, tmp_path / "models", lambda done, total: None)
    assert error.value.info.code == "mega-checkpoint-download"
    assert error.value.info.params["url"] == model_file.url


def test_the_official_files_point_to_the_verified_release():
    assert {model_file.name for model_file in mega_others.MODEL_FILES} == {
        mega_others.MEGA_CHECKPOINT_NAME, mega_others.MEGA_CONFIG_NAME}
    for model_file in mega_others.MODEL_FILES:
        assert model_file.url.startswith(
            "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.21/")
        assert len(model_file.sha256) == 64
    assert mega_others.missing_model_files(Path("/nonexistent")) == list(mega_others.MODEL_FILES)
