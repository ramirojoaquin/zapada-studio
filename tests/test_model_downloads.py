"""Weights of the separation models: the manifest is the single source and the download from the origin is
tested
against a local HTTP server (no internet): it downloads, verifies by sha256, rejects a bad hash, retries, resumes and
tries the next URL."""
from __future__ import annotations

import hashlib
import http.server
import json
import re
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.runtime import model_downloads
from zapada.runtime.model_downloads import ModelFile

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
CHUNK = 1 << 16
SIZE = 5 * CHUNK + 1234
CONTENT = bytes(index % 251 for index in range(SIZE))
CONTENT_SHA256 = hashlib.sha256(CONTENT).hexdigest()


class Origin:
    """Local server with optional ranges; it counts the requests and can fail a chunk a certain number of times."""

    def __init__(self, files: dict[str, bytes], *, is_ranged: bool = True) -> None:
        self.files, self.is_ranged = files, is_ranged
        self.requests: list[tuple[str, str | None]] = []
        self.failures: dict[int, int] = {}
        origin = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *arguments) -> None:
                return

            def do_GET(self) -> None:
                body = origin.files.get(self.path.lstrip("/"))
                header = self.headers.get("Range")
                origin.requests.append((self.path, header))
                if body is None:
                    self.send_error(404)
                    return
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", header or "")
                if match and origin.is_ranged:
                    start = int(match.group(1))
                    end = int(match.group(2)) if match.group(2) else len(body) - 1
                    if origin.failures.get(start, 0) > 0:
                        origin.failures[start] -= 1
                        self.send_error(503)
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
                    chunk = body[start:end + 1]
                else:
                    self.send_response(200)
                    chunk = body
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/{name}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def small_chunks(monkeypatch):
    monkeypatch.setattr(model_downloads, "CHUNK_BYTES", CHUNK)
    monkeypatch.setattr(model_downloads, "PARALLEL_MIN_BYTES", 2 * CHUNK)
    monkeypatch.setattr(model_downloads, "RETRY_SECONDS", 0.0)
    monkeypatch.setattr(model_downloads, "FREE_SPACE_MARGIN_BYTES", 0)


@pytest.fixture
def origin() -> Iterator[Origin]:
    server = Origin({"weights.ckpt": CONTENT, "config.yaml": b"sample_rate: 44100\n"})
    yield server
    server.close()


def weights_file(origin: Origin, sha256: str = CONTENT_SHA256, *urls: str) -> ModelFile:
    return ModelFile("weights.ckpt", sha256, SIZE, urls or (origin.url("weights.ckpt"),))


def test_downloads_in_parallel_chunks_verifies_and_leaves_no_partial_file(tmp_path, origin):
    progress = []
    target = model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: progress.append(
        (done, total)))
    assert target.read_bytes() == CONTENT
    assert sorted(path.name for path in tmp_path.iterdir()) == ["weights.ckpt"]
    assert progress[-1] == (SIZE, SIZE)
    ranges = {header for _, header in origin.requests if header and header != "bytes=0-0"}
    assert len(ranges) == 6


def test_a_server_without_ranges_is_downloaded_in_one_stream(tmp_path, origin):
    origin.is_ranged = False
    target = model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert target.read_bytes() == CONTENT


def test_a_wrong_hash_is_rejected_and_nothing_is_kept(tmp_path, origin):
    with pytest.raises(CodedError) as error:
        model_downloads.download_model_file(weights_file(origin, "0" * 64), tmp_path, lambda done, total: None)
    assert error.value.info.code == "model-hash"
    assert list(tmp_path.iterdir()) == []


def test_a_failing_chunk_is_retried(tmp_path, origin):
    origin.failures[2 * CHUNK] = 2
    target = model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert target.read_bytes() == CONTENT
    assert [header for _, header in origin.requests].count(f"bytes={2 * CHUNK}-{3 * CHUNK - 1}") == 3


def test_an_interrupted_download_resumes_without_repeating_the_finished_chunks(tmp_path, origin):
    chunk_count = (SIZE + CHUNK - 1) // CHUNK
    origin.failures[3 * CHUNK] = 99
    with pytest.raises(CodedError) as error:
        model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert error.value.info.code == "model-download"
    assert not (tmp_path / "weights.ckpt").exists()
    state = json.loads((tmp_path / "weights.ckpt.part.json").read_text(encoding="utf-8"))
    saved = set(state["done"])
    # Chunk 3 failed for good, so it is not saved. The futures are read in order, so chunks 0 to 2 had finished before
    # the failure surfaced. Chunks 4 and 5 are saved only if a connection started them before the pool cancelled the
    # rest, which depends on timing.
    assert 3 not in saved
    assert {0, 1, 2} <= saved
    assert saved <= set(range(chunk_count))
    origin.failures.clear()
    origin.requests.clear()
    target = model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert target.read_bytes() == CONTENT
    fetched = sorted(header for _, header in origin.requests if header and header != "bytes=0-0")
    expected = sorted(f"bytes={index * CHUNK}-{min(SIZE, (index + 1) * CHUNK) - 1}"
                      for index in range(chunk_count) if index not in saved)
    assert fetched == expected
    assert not (tmp_path / "weights.ckpt.part.json").exists()


def test_a_one_stream_download_resumes_from_the_partial_file(tmp_path, origin, monkeypatch):
    (tmp_path / "weights.ckpt.part").write_bytes(CONTENT[:CHUNK])
    monkeypatch.setattr(model_downloads, "PARALLEL_MIN_BYTES", SIZE + 1)
    target = model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert target.read_bytes() == CONTENT
    assert ("/weights.ckpt", f"bytes={CHUNK}-") in origin.requests


def test_the_next_url_is_tried_when_the_first_origin_fails(tmp_path, origin):
    model_file = weights_file(origin, CONTENT_SHA256, origin.url("missing.ckpt"), origin.url("weights.ckpt"))
    assert model_downloads.download_model_file(model_file, tmp_path, lambda done, total: None).read_bytes() == CONTENT


def test_an_unreachable_origin_fails_with_the_download_code_and_its_url(tmp_path, origin):
    model_file = weights_file(origin, CONTENT_SHA256, origin.url("missing.ckpt"))
    with pytest.raises(CodedError) as error:
        model_downloads.download_model_file(model_file, tmp_path, lambda done, total: None)
    assert error.value.info.code == "model-download"
    assert error.value.info.params["url"] == origin.url("missing.ckpt")
    assert error.value.info.params["name"] == "weights.ckpt"


def test_a_file_with_the_wrong_size_at_the_origin_is_not_downloaded(tmp_path, origin):
    origin.files["weights.ckpt"] = CONTENT[:-1]
    with pytest.raises(CodedError) as error:
        model_downloads.download_model_file(weights_file(origin), tmp_path, lambda done, total: None)
    assert error.value.info.code == "model-download"
    assert list(tmp_path.iterdir()) == []


def test_ensure_downloads_the_missing_files_once_and_verifies_the_present_ones(tmp_path, origin):
    files = [weights_file(origin), ModelFile("config.yaml", hashlib.sha256(origin.files["config.yaml"]).hexdigest(),
                                             len(origin.files["config.yaml"]), (origin.url("config.yaml"),))]
    progress = []
    paths = model_downloads.ensure_model_files(files, tmp_path, lambda done, total: progress.append((done, total)))
    assert [path.name for path in paths] == ["weights.ckpt", "config.yaml"]
    assert progress[-1] == (SIZE + len(origin.files["config.yaml"]),) * 2
    origin.requests.clear()
    model_downloads.ensure_model_files(files, tmp_path)
    assert origin.requests == []


def test_a_present_file_that_is_not_the_official_one_is_never_overwritten(tmp_path, origin):
    (tmp_path / "weights.ckpt").write_bytes(b"own weights")
    with pytest.raises(CodedError) as error:
        model_downloads.ensure_model_files([weights_file(origin)], tmp_path)
    assert error.value.info.code == "model-hash"
    assert (tmp_path / "weights.ckpt").read_bytes() == b"own weights"
    assert origin.requests == []


def test_not_enough_disk_space_fails_before_downloading(tmp_path, origin, monkeypatch):
    monkeypatch.setattr(model_downloads.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 1024})())
    with pytest.raises(CodedError) as error:
        model_downloads.ensure_model_files([weights_file(origin)], tmp_path)
    assert error.value.info.code == "model-no-space"
    assert origin.requests == []


def test_verify_reports_a_missing_file_with_its_code(tmp_path, origin):
    with pytest.raises(CodedError) as error:
        model_downloads.verify_model_file(tmp_path / "weights.ckpt", weights_file(origin))
    assert error.value.info.code == "model-missing"


def test_the_models_directory_follows_the_data_folder_unless_overridden(tmp_path, monkeypatch):
    monkeypatch.delenv("ZAPADA_SEPARATOR_MODELS", raising=False)
    monkeypatch.setenv("ZAPADA_DATA_DIR", str(tmp_path / "data"))
    assert model_downloads.models_directory() == tmp_path / "data" / "models" / "separation"
    monkeypatch.setenv("ZAPADA_SEPARATOR_MODELS", str(tmp_path / "mine"))
    assert model_downloads.models_directory() == tmp_path / "mine"


def test_the_manifest_lists_every_model_the_engines_download():
    models = model_downloads.load_models()
    assert set(models) == {"bs-roformer-sw", "bs-roformer-karaoke", "mdx23c-drumsep", "mvsep-mega-53",
                           "efficientat-mn10-as", "yourmt3-moe-multi", "beat-this-final0",
                           "zapada-percussion-classifier", "zapada-track-classifier"}
    for model in models.values():
        assert model.license and model.origin.startswith("https://")
        assert len(model.files) == (1 if model.role in ("transcription", "tagging", "beats") else 2)
        for model_file in model.files:
            assert re.fullmatch(r"[0-9a-f]{64}", model_file.sha256)
            assert model_file.size > 0 and model_file.urls
            assert all(url.startswith("https://") for url in model_file.urls)
        assert model.weights.name.endswith((".ckpt", ".pth", ".pt", ".npz"))


def test_the_engine_model_names_are_manifest_files():
    sys.path.insert(0, str(ENGINE_DIR))
    import separate
    models = model_downloads.load_models()
    for file_name, model_id in separate.MODEL_IDS.items():
        assert models[model_id].weights.name == file_name
    assert separate.MEGA_MODEL_ID in models


def test_the_beat_engine_downloads_its_checkpoint_from_the_manifest():
    sys.path.insert(0, str(ENGINE_DIR.parent / "omr"))
    from omr_tools import beats
    model = model_downloads.load_models()[beats.MODEL_ID]
    assert [model_file.name for model_file in model.files] == ["final0.ckpt"]


def test_a_local_disk_error_is_not_retried_as_if_it_were_the_network(monkeypatch):
    calls = []

    def fail_on_disk() -> None:
        calls.append(1)
        raise OSError(28, "No space left on device")

    with pytest.raises(OSError):
        model_downloads._retrying(fail_on_disk, "download")
    assert len(calls) == 1


def test_a_full_disk_while_downloading_has_its_own_error(monkeypatch, tmp_path):
    def fail_on_disk(*_arguments) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(model_downloads, "_download_from", fail_on_disk)
    model_file = next(iter(model_downloads.load_models().values())).weights
    with pytest.raises(CodedError) as error:
        model_downloads.download_model_file(model_file, tmp_path, lambda _count: None)
    assert error.value.info.code == "model-write-failed"
    assert error.value.info.params == {"name": model_file.name, "path": str(tmp_path)}


def test_network_errors_are_retried_and_a_permanent_http_code_is_not(monkeypatch):
    calls = []

    def fail_with(error: Exception):
        def action() -> None:
            calls.append(1)
            raise error
        return action

    with pytest.raises(model_downloads._SourceFailure):
        model_downloads._retrying(fail_with(ConnectionResetError("reset")), "download")
    assert len(calls) == model_downloads.ATTEMPTS
    calls.clear()
    not_found = model_downloads.urllib.error.HTTPError("http://x/y", 404, "not found", {}, None)
    with pytest.raises(model_downloads._SourceFailure):
        model_downloads._retrying(fail_with(not_found), "download")
    assert len(calls) == 1


def test_progress_restarts_when_the_server_ignores_the_range_header(tmp_path, monkeypatch):
    import io

    class WholeFileResponse(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

    partial = tmp_path / "weights.ckpt.part"
    partial.write_bytes(CONTENT[:CHUNK])
    monkeypatch.setattr(model_downloads, "_open", lambda url, byte_range=None: WholeFileResponse(CONTENT))
    reported: list[int] = []
    model_downloads._download_sequential("http://x/y", partial, SIZE, True, lambda done, total: reported.append(done))
    assert partial.read_bytes() == CONTENT
    assert max(reported) == SIZE
    assert reported[-1] == SIZE
