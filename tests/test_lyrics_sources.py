"""Fuentes de la letra (COMP-16): lectura de .lrc, texto pegado, archivo provided.json y respuestas grabadas de
LRCLIB."""
import io
import json
import urllib.error
from email.message import Message

import pytest

from zapada.errors import CodedError
from zapada.lyrics import lrclib
from zapada.lyrics.lrclib import LrclibClient, parse_results, user_agent
from zapada.lyrics.sources import (
    SOURCE_LRC,
    SOURCE_PASTED,
    ProvidedLine,
    ProvidedLyrics,
    parse_lrc,
    provided_from_text,
    read_lrc_file,
    read_provided,
    write_provided,
)

RECORDED_SEARCH = [
    {"id": 7, "trackName": "Canción", "artistName": "Ana", "albumName": "Uno", "duration": 200.0,
     "instrumental": False, "plainLyrics": "hola\nmundo", "syncedLyrics": "[00:01.00] hola\n[00:03.50] mundo"},
    {"id": 3, "trackName": "Canción", "artistName": "Ana", "albumName": "Dos", "duration": 400.0,
     "instrumental": True, "plainLyrics": "", "syncedLyrics": ""},
    {"id": 9, "trackName": "Canción", "artistName": "Ana", "albumName": "Tres", "duration": 215.0,
     "instrumental": False, "plainLyrics": "solo plana", "syncedLyrics": None},
    "no es un objeto",
]


def test_parse_lrc_reads_stamps_offset_and_drops_word_tags():
    lines = parse_lrc("[ar:x]\n[offset:500]\n[00:01.50]Hola <00:01.80>mundo\n[01:02.5][00:03]coro\n[00:05.00]\n")
    assert [(line.text, line.start) for line in lines] == [("Hola mundo", 1.0), ("coro", 2.5), ("coro", 62.0)]


def test_plain_text_has_no_times_and_empty_text_is_an_error():
    provided = provided_from_text("uno\n\n dos  tres \n", SOURCE_PASTED)
    assert [line.text for line in provided.lines] == ["uno", "dos tres"] and not provided.is_synced
    with pytest.raises(CodedError) as error:
        provided_from_text("  \n", SOURCE_PASTED)
    assert error.value.info.code == "lyrics-text-empty"


def test_lrc_file_and_provided_round_trip(tmp_path):
    lrc = tmp_path / "song.lrc"
    lrc.write_text("[00:02.00]uno\n[00:04.00]dos\n", encoding="utf-8")
    provided = read_lrc_file(lrc)
    assert provided.source == SOURCE_LRC and provided.is_synced
    target = tmp_path / "lyrics" / "provided.json"
    write_provided(target, provided)
    assert read_provided(target) == provided
    with pytest.raises(CodedError) as error:
        read_lrc_file(tmp_path / "missing.lrc")
    assert error.value.info.code == "lyrics-file-unreadable"
    with pytest.raises(CodedError) as missing:
        read_provided(tmp_path / "nope.json")
    assert missing.value.info.code == "lyrics-provided-missing"


def test_parse_results_orders_lyrics_first_then_by_duration():
    results = parse_results(RECORDED_SEARCH, duration=210.0)
    assert [result.lrclib_id for result in results] == [9, 7, 3]
    assert results[0].lyrics_text == "solo plana" and not results[2].has_lyrics
    with pytest.raises(CodedError):
        parse_results({"error": 1})


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False


def test_client_sends_identified_user_agent_and_only_title_and_artist():
    requests = []

    def opener(request, timeout):
        requests.append(request)
        return FakeResponse(json.dumps(RECORDED_SEARCH).encode())

    results = LrclibClient("http://lrclib.test", opener).search("Canción", "Ana", 200.0)
    assert len(results) == 3
    request = requests[0]
    assert request.full_url == "http://lrclib.test/api/search?track_name=Canci%C3%B3n&artist_name=Ana"
    assert request.get_header("User-agent") == user_agent()
    assert user_agent().startswith("Zapada Studio/") and user_agent().endswith("(https://zapada.com.ar)")


def test_client_waits_after_429_and_reports_unreachable():
    calls = []

    def opener(request, timeout):
        calls.append(request)
        headers = Message()
        headers["Retry-After"] = "30"
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many", headers, None)

    client = LrclibClient("http://lrclib.test", opener, clock=lambda: 100.0)
    with pytest.raises(CodedError) as first:
        client.search("x")
    assert first.value.info.code == "lyrics-lrclib-busy"
    with pytest.raises(CodedError) as second:
        client.search("x")
    assert second.value.info.code == "lyrics-lrclib-busy" and len(calls) == 1

    def broken(request, timeout):
        raise urllib.error.URLError("sin red")

    with pytest.raises(CodedError) as unreachable:
        LrclibClient("http://lrclib.test", broken).search("x")
    assert unreachable.value.info.code == "lyrics-lrclib-unreachable"
    assert LrclibClient("http://lrclib.test", broken).search("  ") == []


def test_url_comes_from_environment(monkeypatch):
    monkeypatch.setenv(lrclib.URL_VARIABLE, "http://127.0.0.1:9/")
    assert lrclib.lrclib_url() == "http://127.0.0.1:9"
    assert ProvidedLyrics(SOURCE_LRC, (ProvidedLine("a", 1.0),)).to_payload()["lines"][0] == {"text": "a", "start": 1.0}


def test_provided_lyrics_of_another_version_are_not_read(tmp_path):
    target = tmp_path / "provided.json"
    target.write_text(json.dumps({"version": 9, "source": "pasted", "lines": [{"text": "la"}]}), encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        read_provided(target)
    assert caught.value.info.code == "lyrics-provided-missing"
