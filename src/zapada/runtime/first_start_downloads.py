"""Everything the first start downloads besides the engine's wheels, so the first song never waits for a download:

- every model of `separation_models.json` (the registry is the list), each in the folder its engine reads it from;
- Whisper large-v3 as the lyrics engine loads it (`zapada.runtime.whisper_model`);
- the lyrics alignment models of the interface language and English (any other language downloads on its first use);
- the MuseScore and Audiveris add-ons of this system, installed as the one-click install does;
- the sound packs the person chose in the first start window (`sound_downloads`), so every instrument sounds as itself
  and not as General MIDI; with none chosen the packs come down on demand.

The models and Whisper are required: without them the first import would download. The alignment models, the add-ons
and the sound packs are optional: a failure of theirs is recorded and reported, the engine stays usable, and the next
start downloads them again. Each item is idempotent (a file only takes its name once its sha256 matched), so what is
already there is skipped and an interrupted run continues. Standard library plus the runtime modules.
"""
from __future__ import annotations

import io
import logging
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo
from zapada.lyrics import align_models
from zapada.progress import ProgressReporter
from zapada.runtime import addons, locations, model_downloads, sound_downloads, whisper_model

logger = logging.getLogger(__name__)

MODEL = "model"
WHISPER = "whisper"
ALIGN = "align"
ADDON = "addon"
SOUND = "sound"
OPTIONAL_KINDS = frozenset({ALIGN, ADDON, SOUND})
PARALLEL_ITEMS = 3

ByteCallback = Callable[[int, int], None]


@dataclass(frozen=True)
class PendingDownload:
    """One thing the first start still has to download: what it is (`kind`, `name`), the bytes left and how to do it
    (`download` reports `(done, total)` of its own bytes)."""

    kind: str
    name: str
    size: int
    download: Callable[[ByteCallback], None]

    @property
    def is_optional(self) -> bool:
        return self.kind in OPTIONAL_KINDS


@dataclass(frozen=True)
class FailedDownload:
    """An optional item that could not be downloaded: it is recorded in the engine state for the window to report."""

    kind: str
    name: str
    code: str

    def to_payload(self) -> dict:
        return {"kind": self.kind, "name": self.name, "code": self.code}


def _files_download(files: Sequence[model_downloads.ModelFile], directory: Path) -> Callable[[ByteCallback], None]:
    return lambda on_bytes: model_downloads.ensure_model_files(list(files), directory, on_bytes)


def model_downloads_pending(environ: Mapping[str, str] | None = None) -> list[PendingDownload]:
    pending = []
    for model_id, model in model_downloads.load_models().items():
        if model.is_on_demand:
            continue
        directory = model_downloads.model_directory(model_id, environ)
        missing = model_downloads.missing_model_files(directory, list(model.files))
        if missing:
            pending.append(PendingDownload(MODEL, model_id, sum(file.size for file in missing),
                                           _files_download(model.files, directory)))
    return pending


def whisper_pending(environ: Mapping[str, str] | None = None) -> list[PendingDownload]:
    missing = whisper_model.pending_files(environ)
    if not missing:
        return []
    return [PendingDownload(WHISPER, "large-v3", sum(file.size for file in missing),
                            lambda on_bytes: whisper_model.ensure_whisper_model(on_bytes, environ))]


def align_pending(languages: Iterable[str], environ: Mapping[str, str] | None = None) -> list[PendingDownload]:
    directory = locations.align_models_dir(environ)
    return [PendingDownload(ALIGN, model.language, model.weights_bytes,
                            lambda on_bytes, model=model: align_models.download_align_model(model, directory, on_bytes))
            for model in align_models.models_for_interface(languages)
            if not align_models.is_downloaded(model, directory)]


def addons_pending(platform: str | None = None, environ: Mapping[str, str] | None = None) -> list[PendingDownload]:
    pending = []
    for addon in addons.ADDONS:
        try:
            size = addons.pending_bytes(addon, platform, environ)
        except CodedError as error:
            if error.info.code != "addon-unsupported":
                raise
            continue
        if size:
            pending.append(PendingDownload(ADDON, addon, size, lambda on_bytes, addon=addon: addons.install_addon(
                addon, ProgressReporter(io.StringIO()), platform, environ, on_bytes)))
    return pending


def sounds_pending(pack_ids: Iterable[str] = (), environ: Mapping[str, str] | None = None) -> list[PendingDownload]:
    """The chosen sound packs that are not complete yet, in the order of the manifest."""
    chosen = set(pack_ids)
    pending = []
    for pack in sound_downloads.load_packs().values():
        missing = sound_downloads.missing_files(pack, environ) if pack.id in chosen else []
        if missing:
            pending.append(PendingDownload(SOUND, pack.id, sum(file.size for file in missing),
                                           lambda on_bytes, pack=pack: sound_downloads.ensure_pack(
                                               pack.id, on_bytes, environ)))
    return pending


def pending_downloads(languages: Iterable[str] = (), environ: Mapping[str, str] | None = None,
                      platform: str | None = None, sounds: Iterable[str] = ()) -> list[PendingDownload]:
    """What is still missing of the whole set, required items first. `languages` are the interface languages (or
    system ones) whose alignment model is wanted besides English's; `sounds` the ids of the sound packs chosen."""
    return [*model_downloads_pending(environ), *whisper_pending(environ), *align_pending(languages, environ),
            *addons_pending(platform, environ), *sounds_pending(sounds, environ)]


def download_all(items: Sequence[PendingDownload], on_bytes: ByteCallback,
                 on_active: Callable[[list[str]], None] | None = None) -> list[FailedDownload]:
    """Downloads the items PARALLEL_ITEMS at a time and reports `(done, total)` of the sum. A required item that fails
    stops the run with its error; an optional one is logged and returned, and the rest goes on. `on_active` gets
    the `kind:name` of the items being downloaded each time one starts or ends."""
    total = sum(item.size for item in items)
    lock = threading.Lock()
    done = dict.fromkeys(range(len(items)), 0)
    active: list[str] = []

    def announce(label: str, is_start: bool) -> None:
        with lock:
            if is_start:
                active.append(label)
            else:
                active.remove(label)
            labels = list(active)
        if on_active is not None:
            on_active(labels)

    def run(index: int) -> FailedDownload | None:
        item = items[index]

        def report(item_done: int, _item_total: int) -> None:
            with lock:
                done[index] = min(item_done, item.size)
                current = sum(done.values())
            on_bytes(current, total)

        label = f"{item.kind}:{item.name}"
        announce(label, True)
        try:
            item.download(report)
        except CodedError as error:
            if not item.is_optional:
                raise
            logger.warning("The %s %s could not be downloaded: %s", item.kind, item.name,
                           ErrorInfo.from_exception(error))
            return FailedDownload(item.kind, item.name, error.info.code)
        finally:
            announce(label, False)
        report(item.size, item.size)
        return None

    with ThreadPoolExecutor(PARALLEL_ITEMS) as pool:
        futures = [pool.submit(run, index) for index in range(len(items))]
        try:
            outcomes = [future.result() for future in futures]
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    return [outcome for outcome in outcomes if outcome is not None]
