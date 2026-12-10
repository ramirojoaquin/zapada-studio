"""Pesos de los modelos de separación: manifiesto, descarga del origen en el primer uso y verificación (OSS-06).

La fuente única es `separation_models.json` (modelos, archivos, URL de origen, sha256, tamaño, licencia). Los pesos no
viajan con el repositorio: la primera separación los baja a la carpeta de modelos (la carpeta `models` de los datos de
la app, o la que fije `ZAPADA_SEPARATOR_MODELS`), a un `.part` que solo se renombra si el sha256 coincide.

Descarga: si el servidor acepta rangos se baja en trozos por varias conexiones a la vez (el estado de los trozos
completos queda junto al `.part`, así un corte se retoma sin repetir lo hecho); si no, por una sola conexión que
retoma desde lo bajado cuando puede. Cada trozo se reintenta con espera creciente y, si el origen falla del todo, se
prueba la URL siguiente del archivo. Solo usa la biblioteca estándar y filelock: lo importan los motores y la app.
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
from collections.abc import Callable, Iterator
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
# Debajo de este tamaño no vale la pena abrir varias conexiones (los YAML pesan unos KB).
PARALLEL_MIN_BYTES = 32 << 20
ATTEMPTS = 4
RETRY_SECONDS = 1.0
TIMEOUT_SECONDS = 60
FREE_SPACE_MARGIN_BYTES = 64 << 20
USER_AGENT = "zapada-model-download"

ProgressCallback = Callable[[int, int], None]


@dataclass(frozen=True)
class ModelFile:
    """Un archivo de un modelo: nombre local, sha256 y tamaño publicados, y las URL del origen en orden de
    preferencia."""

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

    @property
    def weights(self) -> ModelFile:
        """El archivo de pesos: el más grande del modelo (el otro es su configuración)."""
        return max(self.files, key=lambda model_file: model_file.size)


@cache
def load_models() -> dict[str, Model]:
    """Todos los modelos del manifiesto por id."""
    document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    models = {}
    for entry in document["models"]:
        files = tuple(ModelFile(item["name"], item["sha256"], int(item["size"]), tuple(item["urls"]))
                      for item in entry["files"])
        models[entry["id"]] = Model(entry["id"], entry["name"], entry["role"], entry["author"], entry["origin"],
                                    entry["license"], entry["note"], files)
    return models


def model_files(*model_ids: str) -> list[ModelFile]:
    models = load_models()
    return [model_file for model_id in model_ids for model_file in models[model_id].files]


def models_directory() -> Path:
    """Carpeta de los pesos: la ubicación `models` de zapada.runtime.locations."""
    return locations.models_dir()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def origin_of(model_file: ModelFile) -> str:
    """Página del modelo que ofrece ese archivo (la que se muestra en el error y en los créditos)."""
    for model in load_models().values():
        if model_file in model.files:
            return model.origin
    return model_file.urls[0]


def verify_model_file(path: Path, model_file: ModelFile) -> None:
    """Falla con código si el archivo falta o su sha256 no es el publicado."""
    if not path.is_file():
        raise CodedError("model-missing", path=str(path), origin=origin_of(model_file))
    if path.stat().st_size != model_file.size or file_sha256(path) != model_file.sha256:
        raise CodedError("model-hash", path=str(path), origin=origin_of(model_file))


def is_present(directory: Path, model_file: ModelFile) -> bool:
    return (directory / model_file.name).is_file()


class _SourceFailure(Exception):
    """Un origen no entregó el archivo (red, HTTP, tamaño o sha256); se prueba la URL siguiente."""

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
    """Tamaño total del archivo y si el servidor acepta rangos (pide el primer byte)."""
    def ask() -> tuple[int, bool]:
        with _open(url, (0, 0)) as response:
            if response.status == 206:
                return int(response.headers["Content-Range"].rsplit("/", 1)[1]), True
            return int(response.headers.get("Content-Length") or 0), False
    return _retrying(ask, f"consulta de {url}")


class _Progress:
    """Suma los bytes de varias conexiones y avisa `on_bytes(hechos, total)` bajo un candado."""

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
    """Trozos ya bajados del `.part` anterior; vacío si no hay estado o es de otro tamaño o trozo."""
    try:
        state = json.loads(_state_path(partial).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    is_same = state.get("size") == size and state.get("chunk") == CHUNK_BYTES
    return {int(index) for index in state.get("done", [])} if is_same and partial.is_file() else set()


def _write_state(partial: Path, size: int, completed: set[int]) -> None:
    write_json_atomically(_state_path(partial), {"size": size, "chunk": CHUNK_BYTES, "done": sorted(completed)})


def _download_chunk(url: str, partial: Path, start: int, end: int, progress: _Progress) -> None:
    """Baja los bytes [start, end] y los escribe en su lugar (cada trozo abre su propio archivo: os.pwrite no existe en
    Windows); un reintento descuenta lo que ya había contado."""
    counted = 0

    def fetch() -> None:
        nonlocal counted
        if counted:
            progress.add(-counted)
            counted = 0
        position = start
        with _open(url, (start, end)) as response, partial.open("r+b") as target:
            if response.status != 206:
                raise urllib.error.URLError(f"el servidor no respondió el rango {start}-{end}")
            target.seek(start)
            for block in iter(lambda: response.read(BLOCK_BYTES), b""):
                target.write(block)
                position += len(block)
                counted += len(block)
                progress.add(len(block))
        if position != end + 1:
            raise urllib.error.URLError(f"el rango {start}-{end} llegó incompleto")

    _retrying(fetch, f"trozo {start}-{end}")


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
    """Una sola conexión. Si el servidor acepta rangos retoma desde lo que ya hay en el `.part`."""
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

    _retrying(fetch, f"descarga de {url}")


def _download_from(url: str, model_file: ModelFile, partial: Path, progress: ProgressCallback,
                   connections: int) -> None:
    size, is_ranged = _probe(url)
    if size and size != model_file.size:
        raise _SourceFailure(f"{url} mide {size} bytes y se esperaban {model_file.size}")
    if is_ranged and model_file.size >= PARALLEL_MIN_BYTES and connections > 1:
        _download_parallel(url, partial, model_file.size, progress, connections)
    else:
        _download_sequential(url, partial, model_file.size, is_ranged, progress)
    if partial.stat().st_size != model_file.size:
        raise _SourceFailure(f"{url} entregó {partial.stat().st_size} bytes y se esperaban {model_file.size}")
    if file_sha256(partial) != model_file.sha256:
        partial.unlink()
        _state_path(partial).unlink(missing_ok=True)
        raise _SourceFailure(f"{url} no entregó el archivo oficial (sha256 distinto)", is_hash_mismatch=True)


def download_model_file(model_file: ModelFile, directory: Path, on_bytes: ProgressCallback,
                        connections: int = CONNECTIONS) -> Path:
    """Baja un archivo de su origen a `<archivo>.part`, lo verifica por sha256 y recién entonces lo renombra. Prueba
    cada URL en orden; si todas fallan sale `model-hash` (alguna entregó otro archivo) o `model-download` (ninguna
    respondió). Un corte deja el `.part` y su estado: la próxima llamada retoma sin repetir los trozos completos."""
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
    """Un solo proceso baja a la vez a una carpeta: el segundo espera y después encuentra los archivos listos."""
    directory.mkdir(parents=True, exist_ok=True)
    with FileLock(directory / LOCK_NAME):
        yield


def missing_model_files(directory: Path, files: list[ModelFile]) -> list[ModelFile]:
    return [model_file for model_file in files if not is_present(directory, model_file)]


def ensure_model_files(files: list[ModelFile], directory: Path, on_bytes: ProgressCallback | None = None,
                       connections: int = CONNECTIONS) -> list[Path]:
    """Deja `files` en `directory` verificados: baja los que faltan y comprueba por sha256 los que ya están (uno que
    está y no coincide no se pisa: sale `model-hash`). `on_bytes(hechos, total)` cuenta solo lo que se baja."""
    notify = on_bytes or (lambda done, total: None)
    with _directory_lock(directory):
        pending = missing_model_files(directory, files)
        needed = sum(model_file.size for model_file in pending)
        free = shutil.disk_usage(directory).free
        if needed and free < needed + FREE_SPACE_MARGIN_BYTES:
            raise CodedError("model-no-space", path=str(directory), needed_mb=needed >> 20, free_mb=free >> 20)
        finished = 0
        for model_file in pending:
            base = finished
            download_model_file(model_file, directory, lambda done, _total, base=base: notify(base + done, needed),
                                connections)
            finished += model_file.size
        for model_file in files:
            if model_file not in pending:
                verify_model_file(directory / model_file.name, model_file)
    return [directory / model_file.name for model_file in files]
