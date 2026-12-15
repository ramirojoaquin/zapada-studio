"""The export-score job: the whole score copied, the MusicXML of the chosen parts and their PDF engraved by MuseScore
(a stand-in program here), and the filtering of the parts it is made from."""
from __future__ import annotations

import json
import stat
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.score.part_selection import indices_of_tracks, read_score_part_rows, select_parts
from zapada.works import score_export
from zapada.works.score_export import FORMAT_MUSICXML, FORMAT_PDF, ScoreExportRequest, export_score, score_files
from zapada.works.work import WorkPaths

SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <part-group type="start" number="1"/>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Piano left</part-name></score-part>
    <part-group type="stop" number="1"/>
    <score-part id="P3"><part-name>Bass</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"/></part>
  <part id="P2"><measure number="1"/></part>
  <part id="P3"><measure number="1"/></part>
</score-partwise>
"""
ROWS = [{"track": "piano", "name": "Piano", "parts": [0, 1]}, {"track": "bass", "name": "Bass", "parts": [2]}]


@pytest.fixture
def work(tmp_path) -> Path:
    root = tmp_path / "work"
    paths = WorkPaths(root)
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Band", "duration": 10.0}), encoding="utf-8")
    files = score_files(paths)
    files.musicxml.parent.mkdir(parents=True, exist_ok=True)
    files.musicxml.write_text(SCORE, encoding="utf-8")
    files.pdf.write_bytes(b"%PDF-whole")
    files.parts.write_text(json.dumps({"version": 1, "parts": ROWS}), encoding="utf-8")
    return root


@pytest.fixture
def fake_musescore(tmp_path, monkeypatch):
    """A MuseScore that writes a PDF holding the MusicXML it was given, so the test sees which parts were engraved."""
    program = tmp_path / "fake-musescore"
    program.write_text('#!/bin/sh\n{ printf "%%PDF-"; cat "$3"; } > "$2"\n')
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("ZAPADA_MUSESCORE_BIN", str(program))


def part_ids(musicxml: bytes | str) -> list[str]:
    root = ElementTree.fromstring(musicxml)
    return [part.get("id") for part in root.findall("part")]


def test_select_parts_keeps_only_those_parts_and_their_entries(tmp_path):
    source = tmp_path / "score.musicxml"
    source.write_text(SCORE, encoding="utf-8")
    bass = ElementTree.fromstring(select_parts(source, (2,)))
    assert part_ids(select_parts(source, (2,))) == ["P3"]
    assert [entry.get("id") for entry in bass.find("part-list").findall("score-part")] == ["P3"]
    assert bass.find("part-list").find("part-group") is None


def test_select_parts_keeps_the_brace_only_when_both_staves_remain(tmp_path):
    source = tmp_path / "score.musicxml"
    source.write_text(SCORE, encoding="utf-8")
    both = ElementTree.fromstring(select_parts(source, (0, 1)))
    assert part_ids(select_parts(source, (0, 1))) == ["P1", "P2"]
    assert both.find("part-list").find("part-group") is not None
    assert part_ids(select_parts(source, (0, 1, 2))) == ["P1", "P2", "P3"]


def test_the_rows_of_the_parts_file_map_each_track_to_its_parts(work):
    rows = read_score_part_rows(score_files(WorkPaths(work)).parts)
    assert [(row.track, row.indices) for row in rows] == [("piano", (0, 1)), ("bass", (2,))]
    chosen = indices_of_tracks(rows, ("bass", "piano"))
    assert list(chosen) == ["bass", "piano"]
    with pytest.raises(CodedError) as error:
        indices_of_tracks(rows, ("bass", "drums"))
    assert error.value.info.code == "score-export-part-missing"
    assert error.value.info.params == {"track": "drums"}


def test_a_missing_parts_file_has_no_rows_and_a_broken_one_is_an_error(tmp_path):
    assert read_score_part_rows(tmp_path / "none.json") == []
    broken = tmp_path / "broken.json"
    broken.write_text("[1]", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        read_score_part_rows(broken)
    assert error.value.info.code == "score-parts-unreadable"


def test_the_whole_score_is_copied_in_each_chosen_format(work, tmp_path):
    out = tmp_path / "out"
    written = export_score(ScoreExportRequest(work, out, "Band", (FORMAT_PDF, FORMAT_MUSICXML)))
    assert sorted(path.name for path in written) == ["Band.musicxml", "Band.pdf"]
    assert (out / "Band.pdf").read_bytes() == b"%PDF-whole"
    assert part_ids((out / "Band.musicxml").read_text(encoding="utf-8")) == ["P1", "P2", "P3"]


def test_a_part_as_musicxml_is_its_own_score_with_the_name_the_app_gives(work, tmp_path):
    out = tmp_path / "out"
    written = export_score(ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,), ("bass",), {"bass": "Bajo"}))
    assert [path.name for path in written] == ["Band - Bajo.musicxml"]
    assert part_ids(written[0].read_bytes()) == ["P3"]
    assert not (out / "Band.musicxml").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for MuseScore is a shell script")
def test_each_part_gets_its_pdf_engraved_from_its_own_musicxml(work, tmp_path, fake_musescore):
    out = tmp_path / "out"
    written = export_score(ScoreExportRequest(work, out, "Band", (FORMAT_PDF, FORMAT_MUSICXML), ("piano", "bass")))
    assert sorted(path.name for path in written) == [
        "Band - Bass.musicxml", "Band - Bass.pdf", "Band - Piano.musicxml", "Band - Piano.pdf"]
    bass_pdf = (out / "Band - Bass.pdf").read_text(encoding="utf-8")
    assert bass_pdf.startswith("%PDF-") and part_ids(bass_pdf.removeprefix("%PDF-")) == ["P3"]
    assert part_ids((out / "Band - Piano.pdf").read_text(encoding="utf-8").removeprefix("%PDF-")) == ["P1", "P2"]
    assert not list(out.glob("*.part")) and not list(out.glob(".*"))


def test_a_name_with_separators_stays_a_single_file(work, tmp_path):
    out = tmp_path / "out"
    written = export_score(ScoreExportRequest(work, out, "a/b", (FORMAT_MUSICXML,)))
    assert [path.parent for path in written] == [out] and written[0].name == "a b.musicxml"


def test_a_work_without_a_score_or_a_pdf_is_a_coded_error(work, tmp_path):
    files = score_files(WorkPaths(work))
    files.pdf.unlink()
    with pytest.raises(CodedError) as error:
        export_score(ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_PDF,)))
    assert error.value.info.code == "score-export-no-pdf"
    files.musicxml.unlink()
    with pytest.raises(CodedError) as error:
        export_score(ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_MUSICXML,)))
    assert error.value.info.code == "score-export-no-score"


def test_the_arguments_of_a_request_read_back_as_the_same_request(work, tmp_path):
    request = ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_PDF, FORMAT_MUSICXML), ("bass",),
                                 {"bass": "Bajo"})
    arguments = score_export.build_arguments(request)
    assert arguments[0] == "export-score"
    assert score_export.request_from_arguments(arguments[1:]) == request


def test_the_job_runs_from_the_command_line_arguments(work, tmp_path):
    out = tmp_path / "out"
    request = ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,), ("bass",))
    assert score_export.main(score_export.build_arguments(request)[1:]) == 0
    assert (out / "Band - Bass.musicxml").is_file()
