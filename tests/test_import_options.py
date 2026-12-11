"""Opciones del cuadro de obra nueva en el pipeline: video o solo audio y letra opcional (obra.json
`is_video_wanted` y `is_lyrics_wanted`), lo que se encola y el fetch de solo audio sobre un video local."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from zapada.works import fetch, pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, MODE_DETECT, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice
from zapada.works.work import WorkPaths

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="hace falta ffmpeg")


def make_paths(root: Path, document: dict | None = None) -> WorkPaths:
    paths = WorkPaths(root)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Obra", "kind": "audio", **(document or {})}),
                               encoding="utf-8")
    return paths


def test_the_flags_default_to_wanted_when_absent():
    assert pipeline.is_video_wanted({}) and pipeline.is_lyrics_wanted({})
    assert not pipeline.is_video_wanted({"is_video_wanted": False})
    assert not pipeline.is_lyrics_wanted({"is_lyrics_wanted": False})
    assert pipeline.is_lyrics_wanted({"is_lyrics_wanted": True})


def test_separation_steps_drop_only_the_lyrics_when_declined():
    assert pipeline.separation_steps() == list(pipeline.SEPARATION_STEPS)
    declined = pipeline.separation_steps(wants_lyrics=False)
    assert "lyrics" not in declined
    assert declined == [stage for stage in pipeline.SEPARATION_STEPS if stage != "lyrics"]


def test_announced_steps_of_a_band_follow_the_lyrics_choice():
    assert "lyrics" in pipeline.announced_steps(MODE_BAND)
    assert "lyrics" not in pipeline.announced_steps(MODE_BAND, wants_lyrics=False)
    assert "lyrics" not in pipeline.announced_steps(MODE_PIANO_SOLO)
    assert "lyrics" not in pipeline.announced_steps(MODE_ORCHESTRA)
    assert "lyrics" not in pipeline.announced_steps(MODE_DETECT, wants_lyrics=False)


def test_steps_after_separation_skip_the_lyrics_when_declined(tmp_path):
    paths = make_paths(tmp_path / "work", {"mode": ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()})
    assert "lyrics" in pipeline.steps_after_separation(paths)
    declined = pipeline.steps_after_separation(paths, wants_lyrics=False)
    assert "lyrics" not in declined and "separate-vocals" in declined


def test_run_what_is_missing_skips_a_declined_lyrics_but_keeps_it_available(tmp_path):
    band = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    declined = make_paths(tmp_path / "declined", {"mode": band, "is_lyrics_wanted": False})
    assert pipeline.derive_stage_state(declined, "lyrics", MediaKind.AUDIO).is_declined
    states = pipeline.derive_stage_states(declined, MediaKind.AUDIO)
    assert "lyrics" not in pipeline.plan_remaining(states, {"fetch", "separate-stems", "separate-vocals"}).steps
    wanted = make_paths(tmp_path / "wanted", {"mode": band})
    assert not pipeline.derive_stage_state(wanted, "lyrics", MediaKind.AUDIO).is_declined


def test_fetch_arguments_carry_the_choices(tmp_path):
    paths = make_paths(tmp_path / "a", {"source_url": "https://example.com/v", "is_video_wanted": False,
                                        "is_lyrics_wanted": False})
    arguments = pipeline.stage_arguments("fetch", paths, pipeline.read_work_document(paths), False)
    assert "--audio-only" in arguments and "--no-lyrics" in arguments
    plain = make_paths(tmp_path / "b", {"source_url": "https://example.com/v"})
    arguments = pipeline.stage_arguments("fetch", plain, pipeline.read_work_document(plain), False)
    assert "--audio-only" not in arguments and "--no-lyrics" not in arguments


def make_video(path: Path) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest", "-pix_fmt", "yuv420p",
                    str(path)], check=True)


@needs_ffmpeg
def test_a_local_video_imported_as_audio_only_has_no_video_or_proxy(tmp_path):
    source = tmp_path / "clip.mp4"
    make_video(source)
    root = tmp_path / "work"
    fetch.main([str(source), str(root), "--title", "Clip", "--audio-only", "--no-lyrics"])
    paths = WorkPaths(root)
    document = pipeline.read_work_document(paths)
    assert document["kind"] == "audio" and document["proxy"] == ""
    assert document["is_video_wanted"] is False and document["is_lyrics_wanted"] is False
    assert (root / "Video" / fetch.AUDIO_TRACK_ORIGINAL).is_file()
    assert not list(root.rglob("*.mp4"))
    assert paths.audio_file.is_file()


@needs_ffmpeg
def test_the_default_fetch_writes_no_choice_keys(tmp_path):
    source = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(source)],
                   check=True)
    root = tmp_path / "work"
    fetch.main([str(source), str(root), "--title", "Tone"])
    document = pipeline.read_work_document(WorkPaths(root))
    assert "is_video_wanted" not in document and "is_lyrics_wanted" not in document
