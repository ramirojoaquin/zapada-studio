"""Score to MusicXML, MIDI, notes.json and engraved PDF: optical recognition or digital notation.

Two families, by file extension (lists in zapada.works.media):
- Printed or scanned (PDF, png, jpg, tif): Audiveris recognizes the notes; notes source "omr".
- Digital notation (MusicXML, mxl, MuseScore, MEI, ABC, Humdrum): it carries the exact notes, there is no recognition;
  notes source "notation". MusicXML is copied as is, MuseScore converts its own formats and music21 reads the rest.

Progress goes out through the zapada.progress protocol. MuseScore reports no progress and its steps are indeterminate.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from omr_tools.musicxml_repair import RepairReport, repair_musicxml
from omr_tools.paths import resolve_omr_outputs
from omr_tools.pdf2midi import run_audiveris, write_midi_and_notes
from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.progress import CPU_DEVICE, PHASE_LOADING_MODEL, PlannedStep, ProgressReporter
from zapada.runtime import locations
from zapada.runtime.musescore import engrave_pdf_if_available, run_musescore
from zapada.score.score_report import report_path, write_report
from zapada.works.media import SCORE_NOTATION_SUFFIXES, SCORE_OPTICAL_SUFFIXES

OPTICAL_SOURCE = "omr"
NOTATION_SOURCE = "notation"
OPTICAL_PLAN = (PlannedStep("audiveris", 30), PlannedStep("extract", 1), PlannedStep("repair", 2),
                PlannedStep("write-midi", 2), PlannedStep("engrave", 6))
NOTATION_PLAN = (PlannedStep("convert-score", 2), PlannedStep("write-midi", 2), PlannedStep("engrave", 6))
MUSICXML_ROOTS = ("score-partwise", "score-timewise")
MUSESCORE_SUFFIXES = (".mscz", ".mscx")
CONTAINER_PATH = "META-INF/container.xml"


def xml_root_name(path: Path) -> str:
    """Name of the root tag without namespace; empty if the file is not readable XML."""
    try:
        for _, element in ET.iterparse(path, events=("start",)):
            return element.tag.rsplit("}", 1)[-1]
    except ET.ParseError:
        return ""
    return ""


def extract_main_musicxml(compressed_path: Path, target: Path) -> None:
    """Unzips the .mxl: the main MusicXML is the one META-INF/container.xml names (there may be more files)."""
    try:
        with zipfile.ZipFile(compressed_path) as archive:
            container = ET.fromstring(archive.read(CONTAINER_PATH))
            rootfile = next((element.get("full-path") for element in container.iter()
                             if element.tag.endswith("rootfile")),
                            None)
            if not rootfile:
                raise CodedError("score-unreadable", "container.xml has no rootfile", name=compressed_path.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(rootfile))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as error:
        raise CodedError("score-unreadable", str(error), name=compressed_path.name) from error


def convert_with_musescore(score_path: Path, target: Path) -> None:
    try:
        run_musescore(score_path, target)
    except CodedError as error:
        if error.info.code == "musescore-missing":
            raise
        raise CodedError("score-unreadable", error.info.detail or str(error.info), name=score_path.name) from error


def convert_with_music21(score_path: Path, target: Path) -> None:
    """Reads MEI, ABC, Humdrum or other XML with music21 and writes it as MusicXML."""
    from music21 import converter

    try:
        parsed = converter.parse(str(score_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        parsed.write("musicxml", fp=str(target))
    except Exception as error:  # music21 raises many exception types of its own on a file it does not understand
        raise CodedError("score-unreadable", str(error), name=score_path.name) from error


def digital_score_to_musicxml(score_path: Path, target: Path) -> None:
    """MusicXML (compressed or not) is kept untouched; MuseScore and music21 convert the rest."""
    suffix = score_path.suffix.lower()
    if suffix == ".mxl":
        extract_main_musicxml(score_path, target)
    elif suffix in (".musicxml", ".xml") and xml_root_name(score_path) in MUSICXML_ROOTS:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(score_path, target)
    elif suffix in MUSESCORE_SUFFIXES:
        convert_with_musescore(score_path, target)
    else:
        convert_with_music21(score_path, target)


def engrave_reporting(reporter: ProgressReporter, musicxml: Path) -> ErrorInfo | None:
    """Engraves the PDF next to the MusicXML. Without MuseScore (an optional add-on) the step is skipped and there is no
    PDF; if MuseScore fails it reports the step and returns the error (the notes are already there)."""
    reporter.start("engrave")
    try:
        is_engraved = engrave_pdf_if_available(musicxml, musicxml.with_suffix(".pdf"))
    except CodedError as error:
        reporter.fail("engrave", error.info)
        return error.info
    if is_engraved:
        reporter.done("engrave")
    else:
        reporter.skip("engrave")
    return None


def convert_optical(score_path: Path, output_dir: Path, reporter: ProgressReporter, is_work_folder: bool) -> dict:
    outputs = resolve_omr_outputs(output_dir, OPTICAL_SOURCE, is_work_folder)
    scratch_root = locations.omr_work_dir()
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix="omr-") as work_name:
        with reporter.step("audiveris"):
            reporter.phase("audiveris", PHASE_LOADING_MODEL, model="engine:audiveris", device=CPU_DEVICE)
            exported = run_audiveris(score_path, Path(work_name), reporter)
        raw_musicxml = Path(work_name) / "raw.musicxml"
        with reporter.step("extract"):
            extract_main_musicxml(exported, raw_musicxml)
        with reporter.step("repair"):
            repair = repair_musicxml(raw_musicxml, outputs.musicxml)
        with reporter.step("write-midi"):
            summary = write_midi_and_notes(outputs.musicxml, outputs, OPTICAL_SOURCE)
        for log_file in Path(work_name).glob("*.log"):
            shutil.copy(log_file, outputs.musicxml.with_suffix(".log"))
    return summary | {"outputs": outputs, "repair": repair}


def convert_notation(score_path: Path, output_dir: Path, reporter: ProgressReporter, is_work_folder: bool) -> dict:
    outputs = resolve_omr_outputs(output_dir, NOTATION_SOURCE, is_work_folder)
    with reporter.step("convert-score"):
        digital_score_to_musicxml(score_path, outputs.musicxml)
    with reporter.step("write-midi"):
        summary = write_midi_and_notes(outputs.musicxml, outputs, NOTATION_SOURCE)
    return summary | {"outputs": outputs, "repair": None}


def repair_report(repair: RepairReport | None) -> dict | None:
    """What the optical reading corrected, for the report the app shows; None for digital notation."""
    if repair is None:
        return None
    return {"measures_repaired": repair.measures_repaired, "tuplets_inferred": repair.tuplets_inferred,
            "tuplets_completed": repair.tuplets_completed, "notes_cut": repair.events_dropped}


def convert_score(score_path: Path, output_dir: Path, reporter: ProgressReporter, is_work_folder: bool = False) -> dict:
    """Converts the score and engraves its PDF. If MuseScore fails while engraving, `pdf_error` carries the reason."""
    suffix = score_path.suffix.lower()
    if suffix in SCORE_OPTICAL_SUFFIXES:
        reporter.plan(OPTICAL_PLAN)
        summary = convert_optical(score_path, output_dir, reporter, is_work_folder)
    elif suffix in SCORE_NOTATION_SUFFIXES:
        reporter.plan(NOTATION_PLAN)
        summary = convert_notation(score_path, output_dir, reporter, is_work_folder)
    else:
        raise CodedError("score-format-unsupported", suffix=suffix or score_path.name)
    outputs = summary["outputs"]
    write_report(report_path(outputs.musicxml), {"tempo": summary["tempo"].to_report(),
                                                 "repair": repair_report(summary["repair"])})
    pdf_error = engrave_reporting(reporter, outputs.musicxml)
    summary["midi"], summary["musicxml"] = str(outputs.midi), str(outputs.musicxml)
    if pdf_error is None:
        pdf_path = outputs.musicxml.with_suffix(".pdf")
        if pdf_path.is_file():
            summary["pdf"] = str(pdf_path)
    else:
        summary["pdf_error"] = str(pdf_error)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(prog="import-score", description="Score (image, PDF or digital notation) to "
                                     "MusicXML, MIDI, notes.json and PDF")
    parser.add_argument("score", type=Path, help="Score file")
    parser.add_argument("output_dir", type=Path, help="Output folder (or the Transcription folder of a work)")
    parser.add_argument("--work-folder", action="store_true",
                        help="the output folder is the Transcription of a work even if it has no work.json yet")
    arguments = parser.parse_args()
    if not arguments.score.is_file():
        print(f"The score does not exist: {arguments.score}", file=sys.stderr)
        return 1
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    summary = convert_score(arguments.score.resolve(), arguments.output_dir.resolve(), ProgressReporter(),
                            arguments.work_folder)
    print(f"Score ready: {summary['measures']} measures, {summary['notes']} notes, {summary['staves']} staves",
          file=sys.stderr)
    print(f"  MusicXML: {summary['musicxml']}", file=sys.stderr)
    print(f"  MIDI:     {summary['midi']}", file=sys.stderr)
    tempo = summary["tempo"]
    print(f"  Tempo:    {tempo.bpm:g} quarter notes per minute "
          f"({tempo.source}{': ' + tempo.word if tempo.word else ''})",
          file=sys.stderr)
    repair: RepairReport | None = summary["repair"]
    if repair is not None:
        print(f"  Repair: {repair.time_signatures_set} time signature changes, {repair.tuplets_inferred} tuplets "
              f"inferred, {repair.tuplets_completed} completed, {repair.events_dropped} notes dropped, "
              f"{repair.measures_repaired} measures repaired", file=sys.stderr)
    if "pdf_error" in summary:
        print(f"  PDF: failed. {summary['pdf_error']}", file=sys.stderr)
        return 2
    print(f"  PDF:      {summary.get('pdf', 'not made (MuseScore is not installed)')}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
