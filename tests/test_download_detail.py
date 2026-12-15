"""What a download step has in flight: the parallel downloader reports it, the steps carry it as a `downloads` subject
and the interface names it."""
from __future__ import annotations

import contextlib
import hashlib
import threading

from zapada.app.tasks.step_labels import (
    MAX_NAMED_DOWNLOADS,
    download_name,
    format_download_progress,
    format_downloads,
    format_subject,
)
from zapada.runtime import first_start_downloads, model_downloads
from zapada.runtime.first_start_downloads import ADDON, MODEL, PendingDownload
from zapada.runtime.model_downloads import ModelFile

GB = 1_000_000_000
MB = 1_000_000


def test_parallel_downloads_report_the_files_in_flight_and_the_total(tmp_path, monkeypatch):
    contents = {f"f{index}.bin": bytes([index]) * 1000 for index in range(5)}
    files = [ModelFile(name, hashlib.sha256(body).hexdigest(), len(body), (f"http://127.0.0.1/{name}",))
             for name, body in contents.items()]
    barrier = threading.Barrier(3, timeout=5)

    def fake_download(model_file, directory, on_bytes, connections=model_downloads.CONNECTIONS):
        on_bytes(len(contents[model_file.name]), model_file.size)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return directory / model_file.name

    monkeypatch.setattr(model_downloads, "download_model_file", fake_download)
    active, totals = [], []
    model_downloads.download_model_files(files, tmp_path, lambda done, total: totals.append((done, total)),
                                         lambda names: active.append(sorted(names)), parallel_files=3)
    assert totals[-1] == (5000, 5000)
    assert max(len(names) for names in active) == 3 and active[-1] == []
    assert {name for names in active for name in names} == set(contents)


def test_one_failure_stops_the_rest_and_is_raised(tmp_path, monkeypatch):
    files = [ModelFile(f"f{index}", "0" * 64, 10 - index, ("http://127.0.0.1/x",)) for index in range(4)]

    def failing(model_file, directory, on_bytes, connections=model_downloads.CONNECTIONS):
        raise RuntimeError(model_file.name)

    monkeypatch.setattr(model_downloads, "download_model_file", failing)
    try:
        model_downloads.download_model_files(files, tmp_path, lambda done, total: None, parallel_files=1)
    except RuntimeError as error:
        assert str(error) == "f0"
    else:
        raise AssertionError("the failure was swallowed")


def test_first_start_items_report_which_ones_are_in_flight():
    def item(kind, name):
        return PendingDownload(kind, name, 10, lambda on_bytes: on_bytes(10, 10))

    active = []
    first_start_downloads.download_all([item(MODEL, "a"), item(ADDON, "musescore")], lambda done, total: None,
                                       lambda labels: active.append(sorted(labels)))
    assert active[-1] == [] and {label for labels in active for label in labels} == {"model:a", "addon:musescore"}


def test_the_names_are_readable_and_the_list_is_shortened():
    assert download_name("whisper:large-v3") == "Whisper large-v3"
    assert download_name("addon:musescore") != "addon:musescore"
    items = [f"whisper:size{index}" for index in range(MAX_NAMED_DOWNLOADS + 2)]
    text = format_downloads(items)
    assert text == "Whisper size0, Whisper size1, Whisper size2 +2"
    assert format_downloads(items[:2]) == "Whisper size0, Whisper size1"
    assert format_subject({"kind": "downloads", "items": items[:1]}) == "Whisper size0"


def test_the_packages_of_the_engine_have_no_name_for_a_person():
    wheels = [f"pkg{index}-1.0-py3-none-any.whl" for index in range(MAX_NAMED_DOWNLOADS + 2)]
    assert download_name(wheels[0]) == ""
    assert format_subject({"kind": "downloads", "items": wheels}) == ""
    assert format_downloads([*wheels, "whisper:large-v3"]) == "Whisper large-v3"


def test_the_download_progress_says_the_amount_of_the_total_and_the_speed():
    assert format_download_progress(1.2 * GB, 3.3 * GB, 4.8 * MB) == "Downloading 1.2 of 3.3 GB  ·  4.8 MB/s"
    assert format_download_progress(300 * MB, 3.3 * GB, None) == "Downloading 0.3 of 3.3 GB"
    assert format_download_progress(1.5 * MB, None, None) == "Downloading 1.5 MB"
    assert format_download_progress(12, 800, 0.0) == "Downloading 12 of 800 B"
