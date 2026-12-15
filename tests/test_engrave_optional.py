"""MuseScore is an optional add-on: without it the engrave step is skipped, with no PDF and with exit code 0; any other
MuseScore failure keeps failing the step."""
from __future__ import annotations

import io
import json
import shutil
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools import import_score, score_cli

from zapada.progress import PREFIX, ProgressReporter
from zapada.runtime import musescore as engrave
from zapada.works.work import PIANO_STEM_SOURCE

FIXTURES = Path(__file__).parent / "fixtures"
WORK = FIXTURES / "score_work" / "Transcription"


def read_events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines()
            if line.startswith(PREFIX)]


def engrave_events(events: list[dict]) -> list[str]:
    return [event["event"] for event in events if event.get("step") == "engrave"]


@pytest.fixture
def missing_musescore(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ZAPADA_MUSESCORE_BIN", str(tmp_path / "no-musescore"))


@pytest.fixture
def broken_musescore(tmp_path, monkeypatch) -> None:
    # A program that fails, in the form each system runs directly.
    if sys.platform == "win32":
        program = tmp_path / "broken-musescore.cmd"
        program.write_text("@exit /b 3\r\n")
    else:
        program = tmp_path / "broken-musescore"
        program.write_text("#!/bin/sh\nexit 3\n")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("ZAPADA_MUSESCORE_BIN", str(program))


def test_without_musescore_the_pdf_is_not_made_and_it_is_said(tmp_path, missing_musescore):
    pdf = tmp_path / "score.pdf"
    assert engrave.engrave_pdf_if_available(FIXTURES / "two-hands.musicxml", pdf) is False
    assert not pdf.exists()


def test_with_a_failing_musescore_the_error_is_raised(tmp_path, broken_musescore):
    with pytest.raises(engrave.CodedError) as error:
        engrave.engrave_pdf_if_available(FIXTURES / "two-hands.musicxml", tmp_path / "score.pdf")
    assert error.value.info.code == "musescore-failed"


def test_importing_a_score_without_musescore_skips_the_engraving_and_succeeds(tmp_path, missing_musescore, monkeypatch):
    stream = io.StringIO()
    summary = import_score.convert_score(FIXTURES / "two-hands.musicxml", tmp_path, ProgressReporter(stream))
    assert engrave_events(read_events(stream)) == ["start", "skip"]
    assert Path(summary["musicxml"]).is_file()
    assert "pdf" not in summary and "pdf_error" not in summary
    assert not list(tmp_path.glob("*.pdf"))
    monkeypatch.setattr(sys, "argv", ["import-score", str(FIXTURES / "two-hands.musicxml"), str(tmp_path / "again")])
    assert import_score.main() == 0


def test_importing_a_score_with_a_failing_musescore_still_exits_2(tmp_path, broken_musescore, monkeypatch):
    stream = io.StringIO()
    summary = import_score.convert_score(FIXTURES / "two-hands.musicxml", tmp_path, ProgressReporter(stream))
    assert engrave_events(read_events(stream)) == ["start", "fail"]
    assert "pdf_error" in summary and "pdf" not in summary
    monkeypatch.setattr(sys, "argv", ["import-score", str(FIXTURES / "two-hands.musicxml"), str(tmp_path / "again")])
    assert import_score.main() == 2


def draft_in(tmp_path: Path):
    work = tmp_path / "Transcription"
    shutil.copytree(WORK, work)
    stream = io.StringIO()
    parts = score_cli.parts_for(tmp_path, PIANO_STEM_SOURCE, PIANO_STEM_SOURCE)
    return score_cli.draft_score(work, PIANO_STEM_SOURCE, parts, "Draft", ProgressReporter(stream)), stream


def test_the_draft_score_without_musescore_skips_the_engraving(tmp_path, missing_musescore):
    (musicxml, pdf, _summary), stream = draft_in(tmp_path)
    assert engrave_events(read_events(stream)) == ["start", "skip"]
    assert musicxml.is_file() and not pdf.exists()


def test_the_draft_score_with_a_failing_musescore_raises(tmp_path, broken_musescore):
    with pytest.raises(engrave.CodedError):
        draft_in(tmp_path)


def test_musescore_runs_offscreen_except_on_windows_where_its_build_has_no_offscreen_plugin():
    inherited = {"PATH": "x", "QT_QPA_PLATFORM": "offscreen"}
    assert "QT_QPA_PLATFORM" not in engrave.musescore_environment(inherited, "win32")
    assert engrave.musescore_environment(inherited, "win32")["PATH"] == "x"
    assert engrave.musescore_environment({"PATH": "x"}, "linux")["QT_QPA_PLATFORM"] == "offscreen"
    assert engrave.musescore_environment({}, "darwin")["QT_QPA_PLATFORM"] == "offscreen"
