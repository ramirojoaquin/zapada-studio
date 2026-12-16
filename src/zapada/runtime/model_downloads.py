"""Weights of the separation models: manifest, download from the origin on first use and verification.

The single source is `separation_models.json` (models, files, origin URL, sha256, size, license). The weights do not
travel with the repository: the first separation downloads them to the models folder (the `models` folder of the
app's data, or the one set by `ZAPADA_SEPARATOR_MODELS`), to a `.part` that is only renamed if the sha256 matches.

Download: if the server accepts ranges it is downloaded in chunks over several connections at once (the state of the
completed chunks is kept next to the `.part`, so an interruption resumes without repeating what was done); if not, over
a single connection that resumes from what was downloaded when it can. Each chunk is retried with growing wait and, if
the origin fails completely, the file's next URL is tried. Several files go at once (`download_model_files`, largest
first) and every connection of the process shares one budget (`TOTAL_CONNECTIONS`), so the bandwidth is used fully
without opening dozens of connections. It only uses the standard library and filelock: the engines
and the app import it.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from filelock import FileLock

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.runtime import locations

MANIFEST_PATH = Path(__file__).with_name("separation_models.json")
LOCK_NAME = ".download.lock"
BLOCK_BYTES = 1 << 20
CHUNK_BYTES = 16 << 20
CONNECTIONS = 8
# Files downloaded at once, and the connections all of them share (a chunk or a whole small file takes one).
PARALLEL_FILES = 6
TOTAL_CONNECTIONS = 24
# Below this size it is not worth opening several connections (the YAMLs weigh a few KB).
PARALLEL_MIN_BYTES = 32 << 20
ATTEMPTS = 4
RETRY_SECONDS = 1.0
TIMEOUT_SECONDS = 60
FREE_SPACE_MARGIN_BYTES = 64 << 20
USER_AGENT = "zapada-model-download"

ProgressCallback = Callable[[int, int], None]
ActiveCallback = Callable[[list[str]], None]

_connection_budget = threading.BoundedSemaphore(TOTAL_CONNECTIONS)


@dataclass(frozen=True)
class ModelFile:
    """A model file: local name, published sha256 and size, and the origin URLs in order of preference."""

    name: str
    sha256: str
    size: int
    urls: tuple[str, ...]


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    role: str
    author: str
    origin: str
    license: str
    note: str
    files: tuple[ModelFile, ...]
    # Downloaded only when a step needs it, never at the first start (a small model that only some works use).
    is_on_demand: bool = False

    @property
    def weights(self) -> ModelFile:
        """The weights file: the largest of the model (the other one is its configuration)."""
        return max(self.files, key=lambda model_file: model_file.size)


@cache
def load_models() -> dict[str, Model]:
    """All the manifest's models by id."""
    document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    models = {}
    for entry in document["models"]:
        files = tuple(ModelFile(item["name"], item["sha256"], int(item["size"]), tuple(item["urls"]))
                      for item in entry["files"])
        models[entry["id"]] = Model(entry["id"], entry["name"], entry["role"], entry["author"], entry["origin"],
                                    entry["license"], entry["note"], files, bool(entry.get("on_demand", False)))
    return models


def model_files(*model_ids: str) -> list[ModelFile]:
    models = load_models()
    return [model_file for model_id in model_ids for model_file in models[model_id].files]


def models_directory() -> Path:
    """Folder of the weights: the `models` location of zapada.runtime.locations."""
    return locations.models_dir()


BEAT_MODEL_ID = "beat-this-final0"
BEAT_FOLDER = "beat_this"


def model_directory(model_id: str, environ: Mapping[str, str] | None = None) -> Path:
    """Where the engine that uses the model reads it from: the models folder, except the beat tracker, which lives
    in the torch home like the checkpoints `beat_this` downloads itself."""
    if model_id == BEAT_MODEL_ID:
        return locations.resolve(locations.TORCH_HOME, environ) / BEAT_FOLDER
    return locations.models_dir(environ)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def origin_of(model_file: ModelFile) -> str:
    """Page of the model that offers that file (the one shown in the error and in the credits)."""
    for model in load_models().values():
        if model_file in model.files:
            return model.origin
    return model_file.urls[0]


def verify_model_file(path: Path, model_file: ModelFile) -> None:
    """Fails with a code if the file is missing or its sha256 is not the published one."""
    if not path.is_file():
        raise CodedError("model-missing", path=str(path), origin=origin_of(model_file))
    if path.stat().st_size != model_file.size or file_sha256(path) != model_file.sha256:
        raise CodedError("model-hash", path=str(path), origin=origin_of(model_file))


def is_present(directory: Path, model_file: ModelFile) -> bool:
    return (directory / model_file.name).is_file()


class _SourceFailure(Exception):
    """An origin did not deliver the file (network, HTTP, size or sha256); the next URL is tried."""

    def __init__(self, message: str, *, is_hash_mismatch: bool = False) -> None:
        super().__init__(message)
        self.is_hash_mismatch = is_hash_mismatch


def _open(url: str, byte_range: tuple[int, int | None] | None = None):
    headers = {"User-Agent": USER_AGENT}
    if byte_range is not None:
        start, end = byte_range
        headers["Range"] = f"bytes={start}-{'' if end is None else end}"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT_SECONDS)


NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)
PERMANENT_HTTP_CODES = (400, 401, 403, 404, 410)


def _retrying[T](action: Callable[[], T], what: str) -> T:
    """Runs `action` up to ATTEMPTS times with growing waits, retrying only network failures: a local error (disk
    full, permissions) is not the server's fault, so it propagates at once. The last network error leaves as
    _SourceFailure."""
    last_error: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            return action()
        except NETWORK_ERRORS as error:
            last_error = error
            if isinstance(error, urllib.error.HTTPError) and error.code in PERMANENT_HTTP_CODES:
                break
            time.sleep(RETRY_SECONDS * (2 ** attempt))
    raise _SourceFailure(f"{what}: {last_error}") from last_error


def _probe(url: str) -> tuple[int, bool]:
    """Total size of the file and whether the server accepts ranges (it asks for the first byte)."""
    def ask() -> tuple[int, bool]:
        with _open(url, (0, 0)) as response:
            if response.status == 206:
                return int(response.headers["Content-Range"].rsplit("/", 1)[1]), True
            return int(response.headers.get("Content-Length") or 0), False
    return _retrying(ask, f"query of {url}")


class _Progress:
    """Adds up the bytes of several connections and reports `on_bytes(done, total)` under a lock."""

    def __init__(self, on_bytes: ProgressCallback, total: int, done: int = 0) -> None:
        self._on_bytes, self._total, self._done = on_bytes, total, done
        self._lock = threading.Lock()

    def add(self, count: int) -> None:
        with self._lock:
            self._done += count
            self._on_bytes(self._done, self._total)


def _state_path(partial: Path) -> Path:
    return partial.with_name(partial.name + ".json")


def _read_completed_chunks(partial: Path, size: int) -> set[int]:
    """Chunks already downloaded from the previous `.part`; empty if there is no state or it is for another size or
    chunk."""
    try:
        state = json.loads(_state_path(partial).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    is_same = state.get("size") == size and state.get("chunk") == CHUNK_BYTES
    return {int(index) for index in state.get("done", [])} if is_same and partial.is_file() else set()


def _write_state(partial: Path, size: int, completed: set[int]) -> None:
    write_json_atomically(_state_path(partial), {"size": size, "chunk": CHUNK_BYTES, "done": sorted(completed)})


def _download_chunk(url: str, partial: Path, start: int, end: int, progress: _Progress) -> None:
    """Downloads bytes [start, end] and writes them in place (each chunk opens its own file: os.pwrite does not exist on
    Windows); a retry subtracts what had already been counted."""
    counted = 0

    def fetch() -> None:
        nonlocal counted
        if counted:
            progress.add(-counted)
            counted = 0
        position = start
        with _open(url, (start, end)) as response, partial.open("r+b") as target:
            if response.status != 206:
                raise urllib.error.URLError(f"the server did not answer the range {start}-{end}")
            target.seek(start)
            for block in iter(lambda: response.read(BLOCK_BYTES), b""):
                target.write(block)
                position += len(block)
                counted += len(block)
                progress.add(len(block))
        if position != end + 1:
            raise urllib.error.URLError(f"the range {start}-{end} arrived incomplete")

    with _connection_budget:
        _retrying(fetch, f"chunk {start}-{end}")


def _download_parallel(url: str, partial: Path, size: int, progress_callback: ProgressCallback,
                       connections: int) -> None:
    completed = _read_completed_chunks(partial, size)
    chunks = [(index, index * CHUNK_BYTES, min(size, (index + 1) * CHUNK_BYTES) - 1)
              for index in range((size + CHUNK_BYTES - 1) // CHUNK_BYTES)]
    done = sum(end - start + 1 for index, start, end in chunks if index in completed)
    progress = _Progress(progress_callback, size, done)
    progress_callback(done, size)
    state_lock = threading.Lock()
    with partial.open("ab") as created:
        created.truncate(size)

    def run(chunk: tuple[int, int, int]) -> None:
        index, start, end = chunk
        _download_chunk(url, partial, start, end, progress)
        with state_lock:
            completed.add(index)
            _write_state(partial, size, completed)

    pending = [chunk for chunk in chunks if chunk[0] not in completed]
    pool = ThreadPoolExecutor(max_workers=max(1, connections))
    try:
        for future in [pool.submit(run, chunk) for chunk in pending]:
            future.result()
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()


def _download_sequential(url: str, partial: Path, size: int, is_resumable: bool,
                         progress_callback: ProgressCallback) -> None:
    """A single connection. If the server accepts ranges it resumes from what is already in the `.part`."""
    def fetch() -> None:
        offset = partial.stat().st_size if is_resumable and partial.is_file() else 0
        if offset > size > 0:
            offset = 0
        progress_callback(offset, size)
        progress = _Progress(progress_callback, size, offset)
        with _open(url, (offset, None) if offset else None) as response:
            if offset and response.status != 206:
                # The server ignored the Range header and sends the whole file: start over, progress included.
                offset = 0
                progress = _Progress(progress_callback, size, 0)
                progress_callback(0, size)
            with partial.open("ab" if offset else "wb") as stream:
                for block in iter(lambda: response.read(BLOCK_BYTES), b""):
                    stream.write(block)
                    progress.add(len(block))

    with _connection_budget:
        _retrying(fetch, f"download of {url}")


def _download_from(url: str, model_file: ModelFile, partial: Path, progress: ProgressCallback,
                   connections: int) -> None:
    size, is_ranged = _probe(url)
    if size and size != model_file.size:
        raise _SourceFailure(f"{url} is {size} bytes and {model_file.size} were expected")
    if is_ranged and model_file.size >= PARALLEL_MIN_BYTES and connections > 1:
        _download_parallel(url, partial, model_file.size, progress, connections)
    else:
        _download_sequential(url, partial, model_file.size, is_ranged, progress)
    if partial.stat().st_size != model_file.size:
        raise _SourceFailure(f"{url} delivered {partial.stat().st_size} bytes and {model_file.size} were expected")
    if file_sha256(partial) != model_file.sha256:
        partial.unlink()
        _state_path(partial).unlink(missing_ok=True)
        raise _SourceFailure(f"{url} did not deliver the official file (different sha256)", is_hash_mismatch=True)


def download_model_file(model_file: ModelFile, directory: Path, on_bytes: ProgressCallback,
                        connections: int = CONNECTIONS) -> Path:
    """Downloads a file from its origin to `<file>.part`, verifies it by sha256 and only then renames it. It tries
    each URL in order; if all fail, `model-hash` is raised (one delivered a different file) or `model-download` (none
    responded). An interruption leaves the `.part` and its state: the next call resumes without repeating the complete
    chunks."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / model_file.name
    partial = directory / f"{model_file.name}.part"
    failures: list[_SourceFailure] = []
    for url in model_file.urls:
        try:
            _download_from(url, model_file, partial, on_bytes, connections)
        except _SourceFailure as failure:
            failures.append(failure)
            continue
        except OSError as error:
            # Network failures leave as _SourceFailure: an OSError here is the disk (full, read only, permissions).
            raise CodedError("model-write-failed", str(error), name=model_file.name, path=str(directory)) from error
        partial.replace(target)
        _state_path(partial).unlink(missing_ok=True)
        return target
    if any(failure.is_hash_mismatch for failure in failures):
        raise CodedError("model-hash", str(failures[-1]), path=str(target), origin=origin_of(model_file))
    raise CodedError("model-download", str(failures[-1]), name=model_file.name, url=model_file.urls[-1])


@contextmanager
def _directory_lock(directory: Path) -> Iterator[None]:
    """Only one process downloads at a time into a folder: the second waits and then finds the files ready."""
    directory.mkdir(parents=True, exist_ok=True)
    with FileLock(directory / LOCK_NAME):
        yield


def missing_model_files(directory: Path, files: list[ModelFile]) -> list[ModelFile]:
    return [model_file for model_file in files if not is_present(directory, model_file)]


def download_model_files(files: Sequence[ModelFile], directory: Path, on_bytes: ProgressCallback,
                         on_active: ActiveCallback | None = None, parallel_files: int = PARALLEL_FILES,
                         connections: int = CONNECTIONS) -> None:
    """Downloads `files` into `directory` `parallel_files` at a time, the largest first so the last ones do not leave
    the connections idle. Each file keeps its own `.part`, resume and sha256 check (`download_model_file`).
    `on_bytes(done, total)` counts the bytes of all of them; `on_active` gets the names of the files being downloaded
    each time one starts or ends, in the order they started (the largest first, so the first name is the largest in
    flight). The first failure stops the files that have not started."""
    ordered = sorted(files, key=lambda model_file: model_file.size, reverse=True)
    total = sum(model_file.size for model_file in ordered)
    lock = threading.Lock()
    progress = dict.fromkeys((model_file.name for model_file in ordered), 0)
    active: list[str] = []

    def announce(name: str, is_start: bool) -> None:
        with lock:
            if is_start:
                active.append(name)
            else:
                active.remove(name)
            names = list(active)
        if on_active is not None:
            on_active(names)

    def download(model_file: ModelFile) -> None:
        def report(done: int, _size: int) -> None:
            with lock:
                progress[model_file.name] = done
                counted = sum(progress.values())
            on_bytes(counted, total)

        announce(model_file.name, True)
        try:
            download_model_file(model_file, directory, report, connections)
            report(model_file.size, model_file.size)
        finally:
            announce(model_file.name, False)

    pool = ThreadPoolExecutor(max(1, min(parallel_files, len(ordered))))
    try:
        for future in [pool.submit(download, model_file) for model_file in ordered]:
            future.result()
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()


def ensure_model_files(files: list[ModelFile], directory: Path, on_bytes: ProgressCallback | None = None,
                       connections: int = CONNECTIONS) -> list[Path]:
    """Leaves `files` in `directory` verified: downloads those that are missing (several at once) and checks by sha256
    those already there (one that is there and does not match is not overwritten: `model-hash` is raised).
    `on_bytes(done, total)` counts only what is downloaded."""
    notify = on_bytes or (lambda done, total: None)
    with _directory_lock(directory):
        pending = missing_model_files(directory, files)
        needed = sum(model_file.size for model_file in pending)
        free = shutil.disk_usage(directory).free
        if needed and free < needed + FREE_SPACE_MARGIN_BYTES:
            raise CodedError("model-no-space", path=str(directory), needed_mb=needed >> 20, free_mb=free >> 20)
        if pending:
            download_model_files(pending, directory, notify, connections=connections)
        for model_file in files:
            if model_file not in pending:
                verify_model_file(directory / model_file.name, model_file)
    return [directory / model_file.name for model_file in files]
