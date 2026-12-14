"""work.json has a single owner (zapada.works.work): validated reads, and updates under an inter-process lock."""
import json
import multiprocessing

import pytest
from work_factory import create_work

from zapada.errors import CodedError
from zapada.works.work import (
    WORK_FILE_UNREADABLE,
    WorkPaths,
    declared_proxy,
    load_work,
    playback_video,
    read_work_document,
    require_work_document,
    resolve_work_path,
    update_work_document,
)


def make_work(root, document) -> WorkPaths:
    """A work whose work.json is exactly `document` (text for the broken ones)."""
    paths = create_work(root)
    paths.work_file.write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    return paths


def test_a_work_without_work_json_reads_as_empty_but_is_required_elsewhere(tmp_path):
    paths = WorkPaths(tmp_path)
    assert read_work_document(paths) == {}
    with pytest.raises(CodedError) as caught:
        require_work_document(paths)
    assert caught.value.info.code == "work-file-missing"


@pytest.mark.parametrize("content", ["{broken", "[]", "3", "\"text\""])
def test_an_work_json_that_is_not_an_object_is_a_coded_error(tmp_path, content):
    paths = make_work(tmp_path, content)
    with pytest.raises(CodedError) as caught:
        load_work(tmp_path)
    assert caught.value.info.code == WORK_FILE_UNREADABLE
    assert caught.value.info.params["path"] == str(paths.work_file)


def test_update_keeps_the_rest_of_the_document(tmp_path):
    paths = make_work(tmp_path, {"title": "Nocturne", "lyrics_language": "es"})
    written = update_work_document(paths, lambda document: document.update(title="Sample ballad"))
    assert written == read_work_document(paths) == {"title": "Sample ballad", "lyrics_language": "es"}
    assert sorted(entry.name for entry in paths.transcription_dir.iterdir() if not entry.name.startswith(".")) == [
        "work.json"]


def test_update_needs_the_file_unless_creating_it(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.transcription_dir.mkdir(parents=True)
    with pytest.raises(CodedError):
        update_work_document(paths, lambda document: document.update(title="x"))
    update_work_document(paths, lambda document: document.update(title="x"), is_creation_allowed=True)
    assert read_work_document(paths) == {"title": "x"}


def add_keys(root: str, prefix: str, count: int) -> None:
    paths = WorkPaths(__import__("pathlib").Path(root))
    for index in range(count):
        update_work_document(paths, lambda document, key=f"{prefix}{index}": document.update({key: index}))


def test_concurrent_updates_from_several_processes_never_lose_a_change(tmp_path):
    paths = make_work(tmp_path, {"title": "Nocturne"})
    context = multiprocessing.get_context("spawn")
    workers = [context.Process(target=add_keys, args=(str(tmp_path), prefix, 40)) for prefix in ("app-", "fetch-",
                                                                                                   "mode-")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0
    document = read_work_document(paths)
    assert len(document) == 1 + 3 * 40


def test_the_playback_video_is_the_proxy_then_the_original_and_none_without_video(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.video_dir.mkdir(parents=True)
    original = paths.video_dir / "original.mkv"
    proxy = tmp_path / "proxies" / "work.mkv"
    proxy.parent.mkdir()
    document = {"kind": "video", "original": "Video/original.mkv", "proxy": str(proxy)}
    assert playback_video(paths, document) is None
    original.write_bytes(b"video")
    assert playback_video(paths, document) == original and declared_proxy(document) is None
    proxy.write_bytes(b"proxy")
    assert playback_video(paths, document) == proxy == declared_proxy(document)
    assert playback_video(paths, {**document, "kind": "audio"}) is None
    assert playback_video(paths, {"kind": "video"}) == original


@pytest.mark.parametrize("stored", ["Transcription\\midi\\a.json", "Transcription/midi/a.json"])
def test_a_stored_path_resolves_whatever_system_wrote_it(tmp_path, stored):
    assert resolve_work_path(tmp_path, stored) == tmp_path / "Transcription" / "midi" / "a.json"
