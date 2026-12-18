"""The export-score request and the score-work path: the imported score copied whole or reduced to the chosen parts,
one file per part (in a folder, a zip, next to the full score or as the single file asked for) and their PDF engraved
by MuseScore (a stand-in program here); the command line of the request and the paper of each country."""
from __future__ import annotations

import json
import stat
import sys
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

import mido
import pytest

from zapada.errors import CodedError
from zapada.score.part_selection import indices_of_tracks, read_score_part_rows, select_parts
from zapada.works import score_export
from zapada.works.score_export import (
    CONTAINER_FLAT,
    CONTAINER_SINGLE,
    CONTAINER_ZIP,
    FORMAT_MIDI,
    FORMAT_MUSICXML,
    FORMAT_MXL,
    FORMAT_PDF,
    PAPER_A4,
    PAPER_LETTER,
    ScoreExportRequest,
    export_imported_score,
    paper_for_territory,
    score_files,
)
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
    paths.work_file.write_text(json.dumps({"title": "Band", "duration": 10.0, "kind": "score"}), encoding="utf-8")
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


def test_select_parts_drops_the_brace_of_a_piano_left_out(tmp_path):
    """Two other parts chosen without the piano: its brace goes too, or Verovio would write no time map."""
    source = tmp_path / "score.musicxml"
    source.write_text(SCORE.replace("</part-list>", '<score-part id="P4"><part-name>Guitar</part-name></score-part>'
                                                    "</part-list>")
                      .replace("</score-partwise>", '<part id="P4"><measure number="1"/></part></score-partwise>'),
                      encoding="utf-8")
    selected = ElementTree.fromstring(select_parts(source, (2, 3)))
    assert part_ids(select_parts(source, (2, 3))) == ["P3", "P4"]
    assert selected.find("part-list").find("part-group") is None
    assert ElementTree.fromstring(select_parts(source, (0, 1, 3))).find("part-list").find("part-group") is not None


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
    written = export_imported_score(ScoreExportRequest(work, out, "Band", (FORMAT_PDF, FORMAT_MUSICXML)))
    assert sorted(path.name for path in written) == ["Band.musicxml", "Band.pdf"]
    assert (out / "Band.pdf").read_bytes() == b"%PDF-whole"
    assert part_ids((out / "Band.musicxml").read_text(encoding="utf-8")) == ["P1", "P2", "P3"]


def test_the_full_score_of_the_chosen_parts_keeps_only_them(work, tmp_path):
    out = tmp_path / "out"
    written = export_imported_score(ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,), ("bass",)))
    assert [path.name for path in written] == ["Band.musicxml"] and part_ids(written[0].read_bytes()) == ["P3"]


def test_one_part_as_the_single_file_asked_for_has_the_name_given(work, tmp_path):
    out = tmp_path / "out"
    request = ScoreExportRequest(work, out, "Band - Bajo", (FORMAT_MUSICXML,), ("bass",), is_full_score=False,
                                 is_part_files=True, parts_container=CONTAINER_SINGLE, part_names={"bass": "Bajo"})
    written = export_imported_score(request)
    assert written == [out / "Band - Bajo.musicxml"] and part_ids(written[0].read_bytes()) == ["P3"]


def test_the_part_files_go_in_a_folder_named_with_the_parts_label(work, tmp_path):
    out = tmp_path / "out"
    request = ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,), is_full_score=False, is_part_files=True,
                                 labels={"parts": "Partes"})
    written = export_imported_score(request)
    assert sorted(path.relative_to(out).as_posix() for path in written) == [
        "Band - Partes/Band - Bass.musicxml", "Band - Partes/Band - Piano.musicxml"]
    assert part_ids((out / "Band - Partes" / "Band - Piano.musicxml").read_bytes()) == ["P1", "P2"]


def test_the_part_files_in_a_zip_next_to_the_full_score(work, tmp_path):
    out = tmp_path / "out"
    request = ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,), is_part_files=True,
                                 parts_container=CONTAINER_ZIP)
    written = export_imported_score(request)
    assert sorted(path.name for path in written) == ["Band - Parts.zip", "Band.musicxml"]
    with zipfile.ZipFile(out / "Band - Parts.zip") as archive:
        assert sorted(archive.namelist()) == ["Band - Bass.musicxml", "Band - Piano.musicxml"]
        assert part_ids(archive.read("Band - Bass.musicxml")) == ["P3"]
    assert not list(out.glob("*.part")) and not list(out.glob(".*"))


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for MuseScore is a shell script")
def test_each_part_gets_its_pdf_engraved_from_its_own_musicxml(work, tmp_path, fake_musescore):
    out = tmp_path / "out"
    request = ScoreExportRequest(work, out, "Band", (FORMAT_PDF, FORMAT_MUSICXML), ("piano", "bass"),
                                 is_full_score=False, is_part_files=True, parts_container=CONTAINER_FLAT)
    written = export_imported_score(request)
    assert sorted(path.name for path in written) == [
        "Band - Bass.musicxml", "Band - Bass.pdf", "Band - Piano.musicxml", "Band - Piano.pdf"]
    bass_pdf = (out / "Band - Bass.pdf").read_text(encoding="utf-8")
    assert bass_pdf.startswith("%PDF-") and part_ids(bass_pdf.removeprefix("%PDF-")) == ["P3"]
    assert part_ids((out / "Band - Piano.pdf").read_text(encoding="utf-8").removeprefix("%PDF-")) == ["P1", "P2"]
    assert not list(out.glob("*.part")) and not list(out.glob(".*"))


def test_a_name_with_separators_stays_a_single_file(work, tmp_path):
    out = tmp_path / "out"
    written = export_imported_score(ScoreExportRequest(work, out, "a/b", (FORMAT_MUSICXML,)))
    assert [path.parent for path in written] == [out] and written[0].name == "a b.musicxml"


def test_a_work_without_a_score_or_a_pdf_is_a_coded_error(work, tmp_path):
    files = score_files(WorkPaths(work))
    files.pdf.unlink()
    with pytest.raises(CodedError) as error:
        export_imported_score(ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_PDF,)))
    assert error.value.info.code == "score-export-no-pdf"
    files.musicxml.unlink()
    with pytest.raises(CodedError) as error:
        export_imported_score(ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_MUSICXML,)))
    assert error.value.info.code == "score-export-no-score"


def test_the_arguments_of_a_request_read_back_as_the_same_request(work, tmp_path):
    request = ScoreExportRequest(work, tmp_path / "out", "Band", (FORMAT_PDF, FORMAT_MUSICXML), ("bass", "piano"),
                                 is_full_score=False, is_part_files=True, parts_container=CONTAINER_ZIP,
                                 part_names={"bass": "Bajo"}, targets={"piano": "guitar"}, tablature=("piano",),
                                 paper=PAPER_LETTER, labels={"credit": "Transcripto", "lane:congas": "Congas"})
    arguments = score_export.build_arguments(request)
    assert arguments[0] == "export-score"
    assert score_export.request_from_arguments(arguments[1:]) == request


def test_a_request_without_options_writes_the_full_score_as_pdf_on_a4(work, tmp_path):
    request = score_export.request_from_arguments([str(work), "--output-dir", str(tmp_path), "--name", "Band"])
    assert request.formats == (FORMAT_PDF,) and request.is_full_score and not request.is_part_files
    assert request.paper == PAPER_A4 and request.tracks == () and request.label("credit")


@pytest.mark.parametrize("territory, paper", [("US", PAPER_LETTER), ("mx", PAPER_LETTER), ("AR", PAPER_A4),
                                              ("ES", PAPER_A4), ("", PAPER_A4)])
def test_the_paper_follows_the_country(territory, paper):
    assert paper_for_territory(territory) == paper


def test_the_labels_carry_the_names_of_lanes_and_sections(work, tmp_path):
    labels = {"lane:congas": "Tumbadoras", "section:verse": "Estrofa", "credit": "Hecho"}
    request = ScoreExportRequest(work, tmp_path, "Band", labels=labels)
    assert request.prefixed_labels("lane:") == {"congas": "Tumbadoras"}
    assert request.prefixed_labels("section:") == {"verse": "Estrofa"}
    assert request.label("credit") == "Hecho" and request.label("parts") == "Parts"


def test_the_engraving_style_hides_empty_staves_in_the_full_score_and_joins_rests_in_parts():
    from zapada.runtime.musescore import engraving_style

    full = ElementTree.fromstring(engraving_style((210.0, 297.0), 5.6, is_full_score=True)).find("Style")
    part = ElementTree.fromstring(engraving_style((215.9, 279.4), 7.0, is_full_score=False)).find("Style")
    assert full.findtext("hideEmptyStaves") == "1" and full.findtext("createMultiMeasureRests") == "0"
    assert part.findtext("hideEmptyStaves") == "0" and part.findtext("createMultiMeasureRests") == "1"
    assert full.findtext("pageWidth") == "8.2677" and part.findtext("pageHeight") == "11.0000"


def test_an_imported_score_is_exported_as_musicxml_3_0_whatever_version_it_came_in(work, tmp_path):
    out = tmp_path / "out"
    written, = export_imported_score(ScoreExportRequest(work, out, "Band", (FORMAT_MUSICXML,)))
    text = written.read_text(encoding="utf-8")
    assert "MusicXML 3.0 Partwise//EN" in text
    assert ElementTree.fromstring(text.split("\n", 2)[2]).get("version") == "3.0"


def test_an_imported_score_is_also_written_as_mxl_and_midi(work, tmp_path):
    notes = SCORE.replace('<part id="P1"><measure number="1"/></part>',
                          '<part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>'
                          '<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>'
                          '</measure></part>')
    score_files(WorkPaths(work)).musicxml.write_text(notes, encoding="utf-8")
    out = tmp_path / "out"
    written = export_imported_score(ScoreExportRequest(work, out, "Band", (FORMAT_MXL, FORMAT_MIDI)))
    assert sorted(path.name for path in written) == ["Band.mid", "Band.mxl"]
    with zipfile.ZipFile(out / "Band.mxl") as archive:
        assert archive.namelist()[0] == "mimetype" and "Band.musicxml" in archive.namelist()
    assert mido.MidiFile(out / "Band.mid").tracks
