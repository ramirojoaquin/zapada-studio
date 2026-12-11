"""Table of lyrics alignment models (OSS-07): only free licenses, pinned revision and verified download."""
import hashlib
import io
import re
import urllib.error

import pytest

from zapada.errors import CodedError
from zapada.lyrics import align_models
from zapada.lyrics.align_models import ALIGN_MODELS, ALLOWED_LICENSES, AlignModel, align_model_for
from zapada.runtime import model_downloads

# Models that WhisperX uses by default and that cannot be used: non-commercial, unlicensed or with their own conditions.
REJECTED_REPOSITORIES = {
    "VOXPOPULI_ASR_BASE_10K_ES", "VOXPOPULI_ASR_BASE_10K_FR", "VOXPOPULI_ASR_BASE_10K_DE", "VOXPOPULI_ASR_BASE_10K_IT",
    "imvladikon/wav2vec2-xls-r-300m-hebrew", "theainerd/Wav2Vec2-large-xlsr-hindi",
    "classla/wav2vec2-xls-r-parlaspeech-hr", "saattrupdan/wav2vec2-xls-r-300m-ftspeech",
    "nguyenvulebinh/wav2vec2-base-vi-vlsp2020",
}


def test_every_model_has_a_license_that_allows_commercial_use_and_redistribution():
    assert {model.license for model in ALIGN_MODELS} <= ALLOWED_LICENSES
    assert not any("nc" in license_name.split("-") for license_name in ALLOWED_LICENSES)


def test_no_rejected_model_is_in_the_table():
    assert not {model.repository for model in ALIGN_MODELS} & REJECTED_REPOSITORIES


def test_one_model_per_language_pinned_to_a_commit_with_its_weights_hash():
    languages = [model.language for model in ALIGN_MODELS]
    assert len(languages) == len(set(languages))
    for model in ALIGN_MODELS:
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), model.repository
        assert re.fullmatch(r"[0-9a-f]{64}", model.weights_sha256), model.repository
        assert model.weights_file in ("model.safetensors", "pytorch_model.bin")
        assert model.weights_bytes > 0


def test_spanish_french_german_and_italian_no_longer_use_voxpopuli():
    for language in ("es", "fr", "de", "it"):
        assert align_model_for(language).repository.startswith("jonatasgrosman/wav2vec2-large-xlsr-53-")


def test_croatian_has_no_free_model_and_goes_by_verse():
    assert align_model_for("hr") is None


def make_model(weights: bytes) -> AlignModel:
    return AlignModel("xx", "someone/wav2vec2-xx", "a" * 40, "apache-2.0", "model.safetensors",
                      hashlib.sha256(weights).hexdigest(), len(weights))


class FakeResponse(io.BytesIO):
    """A whole file, without ranges (status 200): the weights download goes over a single connection."""

    status = 200

    def __init__(self, body: bytes) -> None:
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body))}


def serve(monkeypatch, files: dict[str, bytes]) -> list[str]:
    """Fake urlopen (for the small files and for zapada.runtime.model_downloads, which passes a Request): serves
    `files` by name from the pinned revision and gives 404 for the rest."""
    requested = []
    monkeypatch.setattr(model_downloads, "RETRY_SECONDS", 0.0)

    def fake_urlopen(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        requested.append(url)
        name = url.rsplit("/", 1)[-1]
        if name not in files:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return FakeResponse(files[name])

    monkeypatch.setattr(align_models.urllib.request, "urlopen", fake_urlopen)
    return requested


def test_download_takes_the_pinned_revision_skips_missing_optional_files_and_verifies(tmp_path, monkeypatch):
    weights = b"weights"
    model = make_model(weights)
    files = {"config.json": b"{}", "preprocessor_config.json": b"{}", "vocab.json": b"{}", "model.safetensors": weights}
    requested = serve(monkeypatch, files)
    progress = []
    assert not align_models.is_downloaded(model, tmp_path)
    folder = align_models.download_align_model(model, tmp_path, lambda done, total: progress.append((done, total)))
    assert all(f"/resolve/{'a' * 40}/" in url for url in requested)
    assert requested[-1].endswith("/model.safetensors") and all(name in "".join(requested) for name in files)
    assert sorted(path.name for path in folder.iterdir()) == sorted(files)
    assert progress[-1] == (len(weights), len(weights))
    assert align_models.is_downloaded(model, tmp_path)
    assert align_models.verify_weights(model, tmp_path) == folder


def test_weights_with_another_hash_are_rejected_and_not_kept(tmp_path, monkeypatch):
    model = make_model(b"official weights")
    serve(monkeypatch, {"config.json": b"{}", "preprocessor_config.json": b"{}", "vocab.json": b"{}",
                        "model.safetensors": b"OFFICIAL WEIGHTS"})
    with pytest.raises(CodedError) as caught:
        align_models.download_align_model(model, tmp_path, lambda done, total: None)
    assert caught.value.info.code == "lyrics-align-model-hash"
    assert not align_models.is_downloaded(model, tmp_path)
    assert not any(tmp_path.rglob("*.part"))


def test_a_missing_required_file_fails_with_the_download_code(tmp_path, monkeypatch):
    model = make_model(b"weights")
    serve(monkeypatch, {"config.json": b"{}"})
    with pytest.raises(CodedError) as caught:
        align_models.download_align_model(model, tmp_path, lambda done, total: None)
    assert caught.value.info.code == "lyrics-align-model-download"
    assert caught.value.info.params["url"].endswith("/preprocessor_config.json")


def test_weights_changed_on_disk_fail_the_verification(tmp_path):
    model = make_model(b"weights")
    folder = tmp_path / model.directory_name
    folder.mkdir()
    (folder / model.weights_file).write_bytes(b"changed")
    with pytest.raises(CodedError) as caught:
        align_models.verify_weights(model, tmp_path)
    assert caught.value.info.code == "lyrics-align-model-hash"
    assert caught.value.info.params["origin"] == "https://huggingface.co/someone/wav2vec2-xx"


def test_an_interrupted_weights_download_resumes_from_what_it_already_has(tmp_path, monkeypatch):
    weights = b"0123456789" * 100
    model = make_model(weights)
    folder = tmp_path / model.directory_name
    folder.mkdir()
    (folder / f"{model.weights_file}.part").write_bytes(weights[:400])
    ranges = []

    class RangedResponse(FakeResponse):
        status = 206

    def fake_urlopen(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        name = url.rsplit("/", 1)[-1]
        if name != model.weights_file:
            return FakeResponse(b"{}")
        start, _, end = request.get_header("Range").removeprefix("bytes=").partition("-")
        ranges.append((int(start), end))
        response = RangedResponse(weights[int(start):int(end) + 1 if end else None])
        response.headers["Content-Range"] = f"bytes {start}-{end or len(weights) - 1}/{len(weights)}"
        return response

    monkeypatch.setattr(align_models.urllib.request, "urlopen", fake_urlopen)
    align_models.download_align_model(model, tmp_path, lambda done, total: None)

    assert ranges == [(0, "0"), (400, "")]
    assert (folder / model.weights_file).read_bytes() == weights
