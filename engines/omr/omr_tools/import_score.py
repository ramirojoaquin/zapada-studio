"""Partitura a MusicXML, MIDI, notes.json y PDF grabado: reconocimiento óptico o notación digital.

Dos familias, por la extensión del archivo (listas en zapada.media):
- Impresa o escaneada (PDF, png, jpg, tif): Audiveris reconoce las notas; fuente de notas "omr".
- Notación digital (MusicXML, mxl, MuseScore, MEI, ABC, Humdrum): trae las notas exactas, no hay reconocimiento;
  fuente de notas "notation". MusicXML se copia tal cual, MuseScore convierte sus propios formatos y music21 lee el resto.

El avance sale por el protocolo de zapada.progress. MuseScore no informa avance y sus pasos son indeterminados.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from omr_tools.engrave import engrave_pdf, run_musescore
from omr_tools.musicxml_repair import RepairReport, repair_musicxml
from omr_tools.paths import resolve_omr_outputs
from omr_tools.pdf2midi import extract_musicxml, run_audiveris, write_midi_and_notes
from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.media import SCORE_NOTATION_SUFFIXES, SCORE_OPTICAL_SUFFIXES
from zapada.progress import PlannedStep, ProgressReporter
from zapada.score_report import report_path, write_report

OPTICAL_SOURCE = "omr"
NOTATION_SOURCE = "notation"
OPTICAL_PLAN = (PlannedStep("audiveris", 30), PlannedStep("extract", 1), PlannedStep("repair", 2),
                PlannedStep("write-midi", 2), PlannedStep("engrave", 6))
NOTATION_PLAN = (PlannedStep("convert-score", 2), PlannedStep("write-midi", 2), PlannedStep("engrave", 6))
MUSICXML_ROOTS = ("score-partwise", "score-timewise")
MUSESCORE_SUFFIXES = (".mscz", ".mscx")
CONTAINER_PATH = "META-INF/container.xml"


def xml_root_name(path: Path) -> str:
    """Nombre de la etiqueta raíz sin espacio de nombres; vacío si el archivo no es un XML legible."""
    try:
        for _, element in ET.iterparse(path, events=("start",)):
            return element.tag.rsplit("}", 1)[-1]
    except ET.ParseError:
        return ""
    return ""


def extract_main_musicxml(compressed_path: Path, target: Path) -> None:
    """Descomprime el .mxl: el MusicXML principal es el que nombra META-INF/container.xml (puede haber más archivos)."""
    try:
        with zipfile.ZipFile(compressed_path) as archive:
            container = ET.fromstring(archive.read(CONTAINER_PATH))
            rootfile = next((element.get("full-path") for element in container.iter() if element.tag.endswith("rootfile")),
                            None)
            if not rootfile:
                raise CodedError("score-unreadable", "container.xml sin rootfile", name=compressed_path.name)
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
    """Lee MEI, ABC, Humdrum u otro XML con music21 y lo escribe como MusicXML."""
    from music21 import converter

    try:
        parsed = converter.parse(str(score_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        parsed.write("musicxml", fp=str(target))
    except Exception as error:  # music21 lanza muchos tipos de excepción propios ante un archivo que no entiende
        raise CodedError("score-unreadable", str(error), name=score_path.name) from error


def digital_score_to_musicxml(score_path: Path, target: Path) -> None:
    """MusicXML (comprimido o no) se conserva sin tocar; MuseScore y music21 convierten el resto."""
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
    """Graba el PDF junto al MusicXML; si MuseScore falla informa el paso y devuelve el error (las notas ya están)."""
    reporter.start("engrave")
    try:
        engrave_pdf(musicxml, musicxml.with_suffix(".pdf"))
    except CodedError as error:
        reporter.fail("engrave", error.info)
        return error.info
    reporter.done("engrave")
    return None


def convert_optical(score_path: Path, output_dir: Path, reporter: ProgressReporter, is_work_folder: bool) -> dict:
    outputs = resolve_omr_outputs(output_dir, OPTICAL_SOURCE, is_work_folder)
    scratch_root = Path(os.environ.get("ZAPADA_SCRATCH") or Path.home() / "scratch" / "zapada-c")
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix="omr-") as work_name:
        with reporter.step("audiveris"):
            exported = run_audiveris(score_path, Path(work_name), reporter)
        raw_musicxml = Path(work_name) / "raw.musicxml"
        with reporter.step("extract"):
            extract_musicxml(exported, raw_musicxml)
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
    """Lo que la lectura óptica corrigió, para el informe que ve la app; None en la notación digital."""
    if repair is None:
        return None
    return {"measures_repaired": repair.measures_repaired, "tuplets_inferred": repair.tuplets_inferred,
            "tuplets_completed": repair.tuplets_completed, "notes_cut": repair.events_dropped}


def convert_score(score_path: Path, output_dir: Path, reporter: ProgressReporter, is_work_folder: bool = False) -> dict:
    """Convierte la partitura y graba su PDF. Si MuseScore falla al grabar, `pdf_error` lleva el motivo."""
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
        summary["pdf"] = str(outputs.musicxml.with_suffix(".pdf"))
    else:
        summary["pdf_error"] = str(pdf_error)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(prog="import-score", description="Partitura (imagen, PDF o notación digital) a "
                                     "MusicXML, MIDI, notes.json y PDF")
    parser.add_argument("score", type=Path, help="Archivo de la partitura")
    parser.add_argument("output_dir", type=Path, help="Carpeta de salida (o la carpeta Transcripcion de una obra)")
    parser.add_argument("--work-folder", action="store_true",
                        help="la carpeta de salida es la Transcripcion de una obra aunque todavía no tenga obra.json")
    arguments = parser.parse_args()
    if not arguments.score.is_file():
        print(f"No existe la partitura: {arguments.score}", file=sys.stderr)
        return 1
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    summary = convert_score(arguments.score.resolve(), arguments.output_dir.resolve(), ProgressReporter(),
                            arguments.work_folder)
    print(f"Partitura lista: {summary['measures']} compases, {summary['notes']} notas, {summary['staves']} pentagramas",
          file=sys.stderr)
    print(f"  MusicXML: {summary['musicxml']}", file=sys.stderr)
    print(f"  MIDI:     {summary['midi']}", file=sys.stderr)
    tempo = summary["tempo"]
    print(f"  Tempo:    {tempo.bpm:g} negras por minuto ({tempo.source}{': ' + tempo.word if tempo.word else ''})",
          file=sys.stderr)
    repair: RepairReport | None = summary["repair"]
    if repair is not None:
        print(f"  Reparación: {repair.time_signatures_set} cambios de compás, {repair.tuplets_inferred} tresillos "
              f"inferidos, {repair.tuplets_completed} completados, {repair.events_dropped} notas descartadas, "
              f"{repair.measures_repaired} compases reparados", file=sys.stderr)
    if "pdf_error" in summary:
        print(f"  PDF: falló. {summary['pdf_error']}", file=sys.stderr)
        return 2
    print(f"  PDF:      {summary['pdf']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(main))
