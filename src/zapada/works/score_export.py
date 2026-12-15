"""The `export-score` job: the score of a work as PDF and/or MusicXML, whole or the sheet of each chosen part.

    python -m zapada export-score <work-folder> --output-dir <folder> --name <name> [--format pdf|musicxml]...
        [--track <track>]... [--part-name <track>=<name>]...

The whole score is a copy of the files the `score` step made (`<name>.pdf`, `<name>.musicxml`). With `--track` each
track gets its own score, `<name> - <part name>.<extension>`: the MusicXML with only its `<part>` elements and its PDF
engraved from that MusicXML by MuseScore, the same program (a separate process) that engraves the whole one.
"""
from __future__ import annotations

import argparse
import logging
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError, ErrorInfo
from zapada.files import atomic_destination
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.runtime.musescore import engrave_pdf
from zapada.score.part_selection import indices_of_tracks, read_score_part_rows, select_parts
from zapada.works import pipeline
from zapada.works.audio_export import parse_track_name, safe_name
from zapada.works.media import MediaKind, work_kind
from zapada.works.stages import EXPORT_SCORE_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

FORMAT_PDF = "pdf"
FORMAT_MUSICXML = "musicxml"
FORMATS = (FORMAT_PDF, FORMAT_MUSICXML)
WRITE_STEP = "write-score"
PART_NAME_SEPARATOR = " - "  # between the name of the export and the name of the part


@dataclass
class ScoreExportRequest:
    """What the person (or the CLI) asks for. Without `tracks` it is the whole score; `part_names` is the name of each
    track in its file name, in the person's language (without one, the name of parts.json)."""

    work_root: Path
    output_dir: Path
    name: str
    formats: tuple[str, ...] = (FORMAT_PDF,)
    tracks: tuple[str, ...] = ()
    part_names: dict[str, str] | None = None


@dataclass(frozen=True)
class ScoreFiles:
    """The files of the full score of a work."""

    musicxml: Path
    pdf: Path
    parts: Path


def score_files(paths: WorkPaths) -> ScoreFiles:
    """The score the work shows: the imported one in a score work, otherwise the one built from the notes."""
    is_score_work = work_kind(pipeline.read_work_document(paths)) == MediaKind.SCORE
    source = pipeline.imported_score_source(paths) if is_score_work else pipeline.default_score_source(paths)
    return ScoreFiles(paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.parts_file(source))


def target_file(request: ScoreExportRequest, score_format: str, part_name: str | None = None) -> Path:
    stem = request.name if part_name is None else f"{request.name}{PART_NAME_SEPARATOR}{part_name}"
    return request.output_dir / f"{safe_name(stem)}.{score_format}"


def export_score(request: ScoreExportRequest, reporter: ProgressReporter | None = None) -> list[Path]:
    """Writes the files and returns them. A missing score or PDF is an error with a code: the app makes them first."""
    files = score_files(WorkPaths(request.work_root))
    if not files.musicxml.is_file():
        raise CodedError("score-export-no-score", path=str(files.musicxml))
    if FORMAT_PDF in request.formats and not request.tracks and not files.pdf.is_file():
        raise CodedError("score-export-no-pdf", path=str(files.pdf))
    try:
        if not request.tracks:
            return _copy_whole_score(request, files)
        return _write_part_scores(request, files, reporter)
    except OSError as error:
        raise CodedError("export-unwritable", str(error), path=str(request.output_dir)) from error


def _copy_whole_score(request: ScoreExportRequest, files: ScoreFiles) -> list[Path]:
    written = []
    for score_format, source in ((FORMAT_PDF, files.pdf), (FORMAT_MUSICXML, files.musicxml)):
        if score_format in request.formats:
            target = target_file(request, score_format)
            with atomic_destination(target) as temporary:
                shutil.copyfile(source, temporary)
            written.append(target)
    return written


def _write_part_scores(request: ScoreExportRequest, files: ScoreFiles, reporter: ProgressReporter | None) -> list[Path]:
    rows = indices_of_tracks(read_score_part_rows(files.parts), request.tracks)
    written = []
    for number, (track, row) in enumerate(rows.items(), 1):
        name = (request.part_names or {}).get(track) or row.name
        musicxml = select_parts(files.musicxml, row.indices)
        if FORMAT_MUSICXML in request.formats:
            target = target_file(request, FORMAT_MUSICXML, name)
            with atomic_destination(target) as temporary:
                temporary.write_bytes(musicxml)
            written.append(target)
        if FORMAT_PDF in request.formats:
            target = target_file(request, FORMAT_PDF, name)
            _engrave_part(musicxml, target)
            written.append(target)
        if reporter is not None:
            reporter.update(WRITE_STEP, number, len(rows), "tracks")
    return written


def _engrave_part(musicxml: bytes, target: Path) -> None:
    with tempfile.TemporaryDirectory() as folder, atomic_destination(target) as temporary:
        source = Path(folder) / "part.musicxml"
        source.write_bytes(musicxml)
        engraved = Path(folder) / "part.pdf"
        engrave_pdf(source, engraved)
        shutil.copyfile(engraved, temporary)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zapada-studio export-score", description=__doc__)
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--format", dest="formats", action="append", choices=FORMATS, default=None,
                        help="pdf or musicxml (repeatable); without any, pdf")
    parser.add_argument("--track", action="append", default=[],
                        help="a part to export on its own (repeatable); without any, the whole score")
    parser.add_argument("--part-name", action="append", default=[], type=parse_track_name,
                        help="track=name: the name of a part in its file name")
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> ScoreExportRequest:
    options = build_parser().parse_args(arguments)
    return ScoreExportRequest(options.work_root, options.output_dir.expanduser(), options.name,
                              tuple(options.formats or (FORMAT_PDF,)), tuple(options.track),
                              dict(options.part_name) or None)


def build_arguments(request: ScoreExportRequest) -> list[str]:
    """CLI arguments to queue the export (the inverse of `request_from_arguments`)."""
    arguments = [EXPORT_SCORE_STAGE, str(request.work_root), "--output-dir", str(request.output_dir),
                 "--name", request.name]
    for score_format in request.formats:
        arguments += ["--format", score_format]
    for track in request.tracks:
        arguments += ["--track", track]
        name = (request.part_names or {}).get(track)
        if name:
            arguments += ["--part-name", f"{track}={name}"]
    return arguments


def main(arguments: list[str] | None = None) -> int:
    request = request_from_arguments(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(WRITE_STEP)])

    def export() -> None:
        reporter.start(WRITE_STEP)
        written = export_score(request, reporter)
        reporter.done(WRITE_STEP)
        logger.info("Score exported: %s", ", ".join(str(path) for path in written))

    return run_cancellable_job(export, reporter, lambda: WRITE_STEP, f"the score export to {request.output_dir}",
                               lambda error: ErrorInfo("export-unwritable", {"path": str(request.output_dir)},
                                                       str(error)))


if __name__ == "__main__":
    sys.exit(main())
