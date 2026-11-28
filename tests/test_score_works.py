"""Obras cuya fuente es una partitura: clasificación por extensión, plan del pipeline y fetch de punta a punta."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from piano_lab import fetch, pipeline
from piano_lab.media import (
    SCORE_NOTATION_SUFFIXES, SCORE_OPTICAL_SUFFIXES, MediaKind, detect_media_kind, guess_media_kind,
    has_media_suffix, is_optical_score,
)
from piano_lab.work import WorkPaths

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"
ENGINE_PYTHON = ROOT / "engines" / "omr" / ".venv" / "bin" / "python"
AUDIVERIS = ROOT / "engines" / "omr" / "vendor" / "audiveris" / "bin" / "Audiveris"
MUSESCORE = Path("~/.local/bin/MuseScore4.AppImage")
FIXTURE_PITCHES = [41, 48, 52, 55, 55, 72, 74, 76, 77, 79, 81, 84, 86]
RIGHT_HAND_PITCHES = [72, 74, 76, 77, 79, 81, 84, 86]

needs_engine = pytest.mark.skipif(not ENGINE_PYTHON.is_file(), reason="hace falta el entorno de engines/omr")
needs_audiveris = pytest.mark.skipif(not (ENGINE_PYTHON.is_file() and AUDIVERIS.exists() and MUSESCORE.is_file()),
                                     reason="hacen falta Audiveris y MuseScore")


@pytest.mark.parametrize("suffix", SCORE_OPTICAL_SUFFIXES + SCORE_NOTATION_SUFFIXES)
def test_every_score_suffix_is_classified_as_a_score(suffix):
    assert guess_media_kind(f"obra{suffix.upper()}", False) == MediaKind.SCORE
    assert has_media_suffix(f"obra{suffix}")


def test_detect_media_kind_reads_the_suffix_of_a_score_without_probing(tmp_path):
    file = tmp_path / "a.png"
    file.write_bytes(b"no es una imagen")
    assert detect_media_kind(file) == MediaKind.SCORE


def test_only_images_and_pdf_are_optical_scores():
    assert all(is_optical_score(f"a{suffix}") for suffix in SCORE_OPTICAL_SUFFIXES)
    assert not any(is_optical_score(f"a{suffix}") for suffix in SCORE_NOTATION_SUFFIXES)


def test_a_score_work_runs_only_analyze_and_cannot_transcribe_audio(tmp_path):
    assert pipeline.pipeline_steps(MediaKind.SCORE) == ["analyze"]
    states = pipeline.derive_stage_states(WorkPaths(tmp_path), kind=MediaKind.SCORE)
    assert states["transcribe-audio"].reason == pipeline.REASON_SCORE_NOTES
    assert states["analyze"].reason == pipeline.REASON_SCORE_NO_AUDIO


def test_the_plan_of_a_score_names_the_engine_steps_of_its_family():
    optical = fetch.plan_for(Path("a.png"), None, MediaKind.SCORE)
    notation = fetch.plan_for(Path("a.musicxml"), None, MediaKind.SCORE)
    assert "audiveris" in [step.id for step in optical]
    assert "convert-score" in [step.id for step in notation]
    assert {step.group for step in optical if step.id in ("audiveris", "write-midi")} == {"read-score"}


def read_notes(paths: WorkPaths, source: str) -> list[dict]:
    return json.loads(paths.notes_file(source).read_text(encoding="utf-8"))["notes"]


@needs_engine
def test_fetch_of_a_musicxml_gives_exact_notes_in_both_hands(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PROXY_ROOT", tmp_path / "proxies")
    paths = fetch.fetch_work(str(FIXTURE), tmp_path / "obra")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert document["kind"] == "score"
    assert (paths.video_dir / "original.musicxml").is_file()
    assert (paths.score_dir / "notation.musicxml").is_file()
    assert paths.midi_file("notation").is_file()
    notes = read_notes(paths, "notation")
    assert sorted(note["pitch"] for note in notes) == FIXTURE_PITCHES
    assert sorted(note["pitch"] for note in notes if note["hand"] == "R") == RIGHT_HAND_PITCHES
    assert {note["hand"] for note in notes} == {"R", "L"}
    assert document["duration"] == pytest.approx(4.0, abs=0.1)


@needs_engine
def test_a_second_fetch_of_the_same_score_work_skips_the_engine(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fetch, "PROXY_ROOT", tmp_path / "proxies")
    fetch.fetch_work(str(FIXTURE), tmp_path / "obra")
    capsys.readouterr()
    monkeypatch.setattr(fetch, "run_score_engine", lambda *arguments: pytest.fail("el motor no debía correr"))
    fetch.fetch_work(str(FIXTURE), tmp_path / "obra")


@needs_engine
def test_an_unreadable_score_fails_with_a_coded_error(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PROXY_ROOT", tmp_path / "proxies")
    broken = tmp_path / "roto.musicxml"
    broken.write_text("esto no es XML", encoding="utf-8")
    with pytest.raises(fetch.CodedError) as raised:
        fetch.fetch_work(str(broken), tmp_path / "obra")
    assert raised.value.info.code == "score-unreadable"


def render_png_from_fixture(target: Path) -> Path:
    """Imagen de la partitura de prueba, grabada por MuseScore (300 dpi, la resolución que Audiveris espera)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    engine_dir = ROOT / "engines" / "omr"
    # El entorno del motor mantiene lo que escriben Qt y MuseScore fuera de ~
    subprocess.run(["bash", "-c", 'ENGINE_DIR="$1"; source "$1/env.sh"; exec "$2" -r 300 -o "$3" "$4"', "_",
                    str(engine_dir), str(MUSESCORE), str(target), str(FIXTURE)],
                   check=True, capture_output=True, timeout=180)
    return next(target.parent.glob(f"{target.stem}*.png"))


@needs_audiveris
def test_fetch_of_a_scanned_png_recognizes_the_notes_with_audiveris(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "PROXY_ROOT", tmp_path / "proxies")
    image = render_png_from_fixture(tmp_path / "scan" / "score.png")
    paths = fetch.fetch_work(str(image), tmp_path / "obra")
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    assert document["kind"] == "score"
    notes = read_notes(paths, "omr")
    assert len(notes) >= 10
    assert {note["hand"] for note in notes} == {"R", "L"}
    assert set(note["pitch"] for note in notes) <= set(FIXTURE_PITCHES)
    assert shutil.which("fluidsynth") is None or paths.audio_file.is_file()
