"""Sources of a work: URL classification, Spotify without network, file type and fetch of local audio and MIDI."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import mido
import pytest

from zapada.works import fetch, pipeline, spotify
from zapada.works.media import (
    MediaError,
    MediaKind,
    UrlKind,
    classify_url,
    detect_media_kind,
    guess_media_kind,
    has_media_suffix,
    kind_from_streams,
    parse_spotify_reference,
    work_kind,
)
from zapada.works.spotify import SearchCandidate, SpotifyTrack
from zapada.works.work import WorkPaths

FIXTURE = Path(__file__).parent / "fixtures" / "spotify-embed-track.html"
TRACK_ID = "abc123XYZ0abc123XYZ0ab"

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="needs ffmpeg")


@pytest.mark.parametrize("text, expected", [
    ("https://www.youtube.com/watch?v=abc", UrlKind.WEB),
    ("https://youtu.be/abc", UrlKind.WEB),
    ("https://soundcloud.com/artist/track", UrlKind.WEB),
    ("https://vimeo.com/12345", UrlKind.WEB),
    (f"https://open.spotify.com/track/{TRACK_ID}", UrlKind.SPOTIFY_TRACK),
    (f"https://open.spotify.com/intl-es/track/{TRACK_ID}?si=x", UrlKind.SPOTIFY_TRACK),
    (f"spotify:track:{TRACK_ID}", UrlKind.SPOTIFY_TRACK),
    (f"https://open.spotify.com/album/{TRACK_ID}", UrlKind.COLLECTION),
    (f"https://open.spotify.com/playlist/{TRACK_ID}", UrlKind.COLLECTION),
    (f"spotify:playlist:{TRACK_ID}", UrlKind.COLLECTION),
    ("https://spotify.link/abcdef", UrlKind.COLLECTION),
    ("https://www.youtube.com/playlist?list=PLabc", UrlKind.COLLECTION),
    ("https://music.youtube.com/playlist?list=OLAK5uy", UrlKind.COLLECTION),
    ("https://www.youtube.com/watch?list=PLabc", UrlKind.COLLECTION),
    ("https://www.youtube.com/watch?v=abc&list=PLabc", UrlKind.WEB),
    ("https://youtu.be/abc?list=PLabc", UrlKind.WEB),
    ("https://www.youtube.com/watch?v=abc", UrlKind.WEB),
    ("not a url", UrlKind.INVALID),
    ("", UrlKind.INVALID),
])
def test_classify_url(text, expected):
    assert classify_url(text) == expected


def test_parse_spotify_reference_returns_kind_and_id():
    assert parse_spotify_reference(f"https://open.spotify.com/album/{TRACK_ID}") == ("album", TRACK_ID)
    assert parse_spotify_reference(f"spotify:track:{TRACK_ID}") == ("track", TRACK_ID)
    assert parse_spotify_reference("https://www.youtube.com/watch?v=abc") is None


def test_parse_embed_page_reads_the_saved_fixture():
    track = spotify.parse_embed_page(FIXTURE.read_text(encoding="utf-8"), TRACK_ID)
    assert track.title == "Example work"
    assert track.artists == ("Example artist",)
    assert track.duration == pytest.approx(213.573)
    assert track.display_name == "Example artist - Example work"


def test_fetch_track_uses_the_embed_page_and_falls_back_to_oembed():
    html = FIXTURE.read_text(encoding="utf-8")
    assert spotify.fetch_track(TRACK_ID, download=lambda _url: html).artists == ("Example artist",)

    def only_oembed(url: str) -> str:
        if "oembed" in url:
            return json.dumps({"title": "Una song"})
        return "<html></html>"

    fallback = spotify.fetch_track(TRACK_ID, download=only_oembed)
    assert (fallback.title, fallback.artists, fallback.duration) == ("Una song", (), None)


def test_fetch_track_fails_clearly_when_nothing_answers():
    with pytest.raises(MediaError):
        spotify.fetch_track(TRACK_ID, download=lambda _url: "<html></html>")


def test_pick_best_candidate_prefers_the_matching_duration_and_skips_variants():
    track = SpotifyTrack(TRACK_ID, "Song", ("Band",), 200.0)
    live = SearchCandidate("live", "Band - Song (Live)", 200.0)
    short = SearchCandidate("short", "Band - Song", 230.0)
    exact = SearchCandidate("exact", "Band - Song (Official Audio)", 201.5)
    assert spotify.pick_best_candidate(track, [live, short, exact]).url == "exact"
    assert spotify.pick_best_candidate(track, [short]) is None
    close = SearchCandidate("close", "Band - Song", 208.0)
    assert spotify.pick_best_candidate(track, [short, close]).url == "close"


def test_pick_best_candidate_without_duration_takes_the_first_non_variant():
    track = SpotifyTrack(TRACK_ID, "Song", (), None)
    candidates = [SearchCandidate("a", "Song remix", None), SearchCandidate("b", "Song", None)]
    assert spotify.pick_best_candidate(track, candidates).url == "b"


def test_kind_from_streams_ignores_cover_art():
    cover = {"codec_type": "video", "disposition": {"attached_pic": 1}}
    audio = {"codec_type": "audio", "disposition": {}}
    video = {"codec_type": "video", "disposition": {"attached_pic": 0}}
    assert kind_from_streams({"streams": [audio, cover]}) == MediaKind.AUDIO
    assert kind_from_streams({"streams": [video, audio]}) == MediaKind.VIDEO
    with pytest.raises(MediaError):
        kind_from_streams({"streams": []})


def test_guess_media_kind_from_the_text_of_the_source():
    assert guess_media_kind(f"https://open.spotify.com/track/{TRACK_ID}", is_url=True) == MediaKind.AUDIO
    assert guess_media_kind("https://vimeo.com/1", is_url=True) == MediaKind.VIDEO
    assert guess_media_kind("/music/piece.FLAC", is_url=False) == MediaKind.AUDIO
    assert guess_media_kind("/music/piece.mid", is_url=False) == MediaKind.MIDI
    assert guess_media_kind("/videos/piece.mkv", is_url=False) == MediaKind.VIDEO


def test_has_media_suffix_covers_video_audio_and_midi():
    for name in ("a.mp4", "a.MP3", "a.flac", "a.opus", "a.aiff", "a.mid", "a.midi"):
        assert has_media_suffix(name)
    assert not has_media_suffix("a.txt")


def test_work_kind_defaults_to_video_for_old_works():
    assert work_kind({}) == MediaKind.VIDEO
    assert work_kind({"kind": "audio"}) == MediaKind.AUDIO
    assert work_kind({"kind": "odd"}) == MediaKind.VIDEO


def make_sine(path: Path) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(path)],
                   check=True)
    return path


def make_midi(path: Path) -> Path:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    for pitch in (60, 64, 67):
        track.append(mido.Message("note_on", note=pitch, velocity=80, time=0))
        track.append(mido.Message("note_off", note=pitch, velocity=0, time=480))
    drum = mido.MidiTrack()
    midi.tracks.append(drum)
    drum.append(mido.Message("note_on", channel=9, note=36, velocity=90, time=0))
    drum.append(mido.Message("note_off", channel=9, note=36, velocity=0, time=240))
    midi.save(str(path))
    return path


@needs_ffmpeg
def test_detect_media_kind_by_suffix_and_ffprobe(tmp_path):
    assert detect_media_kind(make_sine(tmp_path / "tone.mp3")) == MediaKind.AUDIO
    assert detect_media_kind(make_midi(tmp_path / "piece.mid")) == MediaKind.MIDI
    video = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", str(video)], check=True)
    assert detect_media_kind(video) == MediaKind.VIDEO
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not audio")
    with pytest.raises(MediaError):
        detect_media_kind(broken)


@needs_ffmpeg
def test_fetch_local_audio_makes_an_audio_work_without_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    source = make_sine(tmp_path / "tone.mp3")
    paths = fetch.fetch_work(str(source), tmp_path / "work")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert document["kind"] == "audio"
    assert document["proxy"] == ""
    assert document["original"] == "Video/original.mp3"
    assert paths.audio_file.is_file()
    assert paths.find_original().name == "original.mp3"
    assert document["duration"] == pytest.approx(2.0, abs=0.2)
    assert not (tmp_path / "proxies").exists()


@needs_ffmpeg
def test_fetch_local_midi_imports_the_notes_and_renders_audio_when_possible(tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    source = make_midi(tmp_path / "piece.mid")
    paths = fetch.fetch_work(str(source), tmp_path / "work")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert document["kind"] == "midi"
    assert paths.notes_file("midi").is_file()
    assert paths.midi_file("midi").is_file()
    notes = json.loads(paths.notes_file("midi").read_text(encoding="utf-8"))["notes"]
    assert sorted(note["pitch"] for note in notes) == [60, 64, 67]
    assert document["duration"] == pytest.approx(1.5, abs=0.1)


def test_the_import_of_a_video_or_audio_work_separates_analyzes_and_detects_the_beat():
    for kind in (MediaKind.VIDEO, MediaKind.AUDIO):
        assert pipeline.import_steps(kind) == ["separate-stems", "curate-stems", "analyze", "beats"]
    # The score is made on demand, also for a MIDI work.
    assert pipeline.import_steps(MediaKind.MIDI) == ["analyze"]
    assert pipeline.import_steps(MediaKind.SCORE) == ["analyze"]


def test_derive_stage_states_marks_the_stages_a_midi_work_cannot_run(tmp_path):
    paths = WorkPaths(tmp_path)
    by_id = pipeline.derive_stage_states(paths, kind=MediaKind.MIDI)
    # A MIDI work has its notes from the file: no note transcription runs.
    assert by_id["transcribe-tracks"].reason == pipeline.REASON_MIDI_NOTES
    assert by_id["transcribe-piano-stem"].reason == pipeline.REASON_MIDI_NOTES
    assert by_id["analyze"].reason == pipeline.REASON_MIDI_NO_AUDIO
    # An audio work reads its notes from its separated tracks.
    audio = pipeline.derive_stage_states(paths, kind=MediaKind.AUDIO)
    assert audio["separate-stems"].reason == "" and audio["transcribe-tracks"].reason == ""


def test_the_plan_of_a_video_work_is_fetch_separate_analyze_transcribe_and_score():
    assert [stage.id for stage in pipeline.STAGES] == [
        "fetch", "separate-stems", "analyze", "beats", "curate-stems", "separate-vocals",
        "lyrics", "separate-drums", "separate-others", "analyze-tracks", "transcribe-tracks", "transcribe-piano-stem",
        "score", "import-score", "chords", "structure", "sing-lyrics"]
    assert pipeline.STAGES_BY_ID["score"].requires == ("transcribe-tracks",)
