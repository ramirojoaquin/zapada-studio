"""yt-dlp searches and lists, with recorded yt-dlp outputs in tests/fixtures/ytdlp: no network."""
import subprocess
import sys
from pathlib import Path

import pytest

from zapada.works import media_listing
from zapada.works.media_convert import FetchError

FIXTURES = Path(__file__).parent / "fixtures" / "ytdlp"


def completed(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 0, stdout, "")


def test_search_output_gives_title_channel_duration_and_thumbnail():
    entries = media_listing.parse_search_output((FIXTURES / "search-bach.jsonl").read_text(encoding="utf-8"))
    assert len(entries) == 3
    first = entries[0]
    assert first.title == "J.S. Bach - Prelude in C Major"
    assert first.channel == "Canal de ejemplo"
    assert first.duration == 165.0
    assert first.url == "https://www.youtube.com/watch?v=abc123XYZ_0"
    assert first.thumbnail_url.startswith("https://i.ytimg.com/")
    assert all(entry.url.startswith("https://www.youtube.com/watch?v=") for entry in entries)


def test_search_command_asks_for_the_flat_listing_without_downloading():
    command = media_listing.build_search_command("bach prelude", 5)
    assert command[:3] == [sys.executable, "-m", "yt_dlp"]
    assert "--flat-playlist" in command
    assert command[-1] == "ytsearch5:bach prelude"
    assert "--download" not in command


def test_search_videos_runs_ytdlp_once_and_parses_it():
    calls = []

    def run(command, operation):
        calls.append((command, operation))
        return completed((FIXTURES / "search-bach.jsonl").read_text(encoding="utf-8"))

    entries = media_listing.search_videos("  bach  ", 3, run)
    assert len(entries) == 3
    assert calls[0][0][-1] == "ytsearch3:bach"
    assert calls[0][1] == "youtube-search"


def test_empty_search_does_not_call_ytdlp():
    def run(command, operation):
        raise AssertionError("must not call yt-dlp")

    assert media_listing.search_videos("   ", 5, run) == []


def test_playlist_listing_has_the_title_and_one_entry_per_song():
    listing = media_listing.parse_listing((FIXTURES / "playlist-soundcloud.json").read_text(encoding="utf-8"))
    assert listing.is_playlist
    assert listing.title == "Álbum de ejemplo"
    assert len(listing.entries) == 4
    assert listing.entries[0].url == "https://soundcloud.com/artista-ejemplo/pista-uno"


def test_flat_playlist_entries_without_a_title_take_it_from_the_url():
    listing = media_listing.parse_listing((FIXTURES / "playlist-soundcloud.json").read_text(encoding="utf-8"))
    assert listing.entries[0].title == "Pista uno"


def test_a_single_work_url_is_a_listing_of_one_that_is_not_a_playlist():
    listing = media_listing.parse_listing((FIXTURES / "info-youtube.json").read_text(encoding="utf-8"))
    assert not listing.is_playlist
    assert len(listing.entries) == 1
    assert listing.entries[0].title == "J.S. Bach - Prelude in C Major"


def test_listing_command_asks_for_the_whole_playlist():
    command = media_listing.build_listing_command("https://soundcloud.com/artista-ejemplo/sets/album-ejemplo")
    assert "--yes-playlist" in command
    assert "--no-playlist" not in command
    assert "--dump-single-json" in command


def test_thumbnail_download_only_accepts_http_and_https():
    for url in ("file:///etc/passwd", "ftp://example.com/a.jpg"):
        with pytest.raises(FetchError) as error:
            media_listing.download_thumbnail_bytes(url)
        assert error.value.info.code == "thumbnail-download-failed"
