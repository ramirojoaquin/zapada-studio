"""Artist and cover of the site (COMP-24), with yt-dlp `info.json` profiles from 3 sites (SoundCloud and YouTube
recorded,
Bandcamp trimmed by hand with the same shape) and without network."""
import io
import json
import subprocess
from pathlib import Path

import pytest

from zapada.progress import ProgressReporter
from zapada.works import fetch, library, media_listing
from zapada.works.work import WorkPaths

FIXTURES = Path(__file__).parent / "fixtures" / "ytdlp"


def read_info(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize(("name", "artist", "title"), [
    ("info-soundcloud.json", "Artista de ejemplo", "Obra de ejemplo"),
    ("info-bandcamp.json", "Ejemplo Cuarteto", "Largo"),
    ("info-youtube.json", "", "J.S. Bach - Prelude in C Major"),
], ids=["soundcloud", "bandcamp", "youtube"])
def test_identity_takes_artist_and_title_from_the_site_metadata(name, artist, title):
    metadata = read_info(name)
    identity = fetch.identity_from_metadata("https://example.com/x", metadata, None)
    assert identity["artist"] == artist
    assert identity["title"] == title


def test_a_video_site_without_artist_does_not_take_the_channel_as_the_artist():
    identity = fetch.identity_from_metadata("https://example.com/x", read_info("info-youtube.json"), None)
    assert identity["artist"] == ""
    assert identity["uploader"] == "Canal de ejemplo"


def test_the_name_typed_by_the_user_wins_over_the_site_title():
    identity = fetch.identity_from_metadata("https://example.com/x", read_info("info-soundcloud.json"), "Mi nombre")
    assert identity["title"] == "Mi nombre"
    assert identity["artist"] == "Artista de ejemplo"


def test_the_artists_list_is_used_when_there_is_no_single_artist():
    identity = fetch.identity_from_metadata("https://example.com/x", {"id": "1", "title": "T", "artists": ["A", "B"]},
                                            None)
    assert identity["artist"] == "A, B"


def test_work_document_records_the_artist():
    summary = {"duration": 1.0, "fps": 0, "width": 0, "height": 0}
    document = fetch.build_work_document("1", "Largo", "https://example.com/x", "Ejemplo", summary, None,
                                         artist="Ejemplo Cuarteto")
    assert document["artist"] == "Ejemplo Cuarteto"


def test_rename_work_edits_the_artist_and_keeps_it_when_not_given(tmp_path):
    root = tmp_path / "obra"
    paths = WorkPaths(root)
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Largo", "artist": "Ejemplo"}), encoding="utf-8")
    library.rename_work(root, "Largo II", "Otra persona")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert (document["title"], document["artist"]) == ("Largo II", "Otra persona")
    library.rename_work(root, "Largo III")
    assert json.loads(paths.work_file.read_text(encoding="utf-8"))["artist"] == "Otra persona"


def make_cover(path: Path) -> bytes:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=300x300:rate=1:duration=1",
                    "-frames:v", "1", str(path)], check=True)
    return path.read_bytes()


def test_the_site_cover_becomes_the_thumbnail_when_there_is_no_video(tmp_path, monkeypatch):
    cover = make_cover(tmp_path / "cover.jpg")
    requested = []
    monkeypatch.setattr(fetch, "download_thumbnail_bytes", lambda url: requested.append(url) or cover)
    info_file = tmp_path / ".info.json"
    info_file.write_text((FIXTURES / "info-soundcloud.json").read_text(encoding="utf-8"), encoding="utf-8")
    target = tmp_path / "analysis" / "thumb.jpg"
    fetch.make_site_thumbnail(info_file, target, False, ProgressReporter(io.StringIO()))
    assert requested == [read_info("info-soundcloud.json")["thumbnail"]]
    assert target.is_file()
    assert target.stat().st_size > 0


def test_a_failed_cover_download_does_not_fail_the_import(tmp_path, monkeypatch):
    def fail(url):
        raise media_listing.FetchError("thumbnail-download-failed", "no network", url=url)

    monkeypatch.setattr(fetch, "download_thumbnail_bytes", fail)
    info_file = tmp_path / ".info.json"
    info_file.write_text((FIXTURES / "info-bandcamp.json").read_text(encoding="utf-8"), encoding="utf-8")
    target = tmp_path / "analysis" / "thumb.jpg"
    fetch.make_site_thumbnail(info_file, target, False, ProgressReporter(io.StringIO()))
    assert not target.exists()


def test_an_existing_thumbnail_is_not_downloaded_again(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "download_thumbnail_bytes", lambda url: pytest.fail("must not download anything"))
    info_file = tmp_path / ".info.json"
    info_file.write_text((FIXTURES / "info-soundcloud.json").read_text(encoding="utf-8"), encoding="utf-8")
    target = tmp_path / "thumb.jpg"
    target.write_bytes(b"x")
    fetch.make_site_thumbnail(info_file, target, False, ProgressReporter(io.StringIO()))
    assert target.read_bytes() == b"x"
