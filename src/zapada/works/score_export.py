"""The `export-score` job: the score of a work as PDF, MusicXML, compressed MusicXML (.mxl) and/or MIDI, the full score
of the chosen parts and/or one score per part.

    zapada-studio export-score <work-folder> --output-dir <folder> --name <name> [--format pdf|musicxml|mxl|midi]...
        [--track <track>]... [--no-full-score] [--part-files] [--parts-container folder|zip|flat|single]
        [--part-name <track>=<name>]... [--target <track>=<instrument>]... [--tablature <track>]...
        [--paper a4|letter] [--label <key>=<text>]...

A work transcribed from audio or MIDI is engraved again from its notes by the score engine (engines/omr,
`omr_tools.export_cli`): one meter, the work's key, each part for its instrument (or for the `--target` instrument),
in orchestral order, with the instruments and sounds a notation program needs. A score work (an imported PDF or
MusicXML) keeps its score: the full score is a copy (or the chosen parts of it) and each part sheet is that part's
`<part>` elements, engraved by MuseScore.

Files: the full score is `<name>.<extension>`; the part scores are `<name> - <part>.<extension>`, inside a folder or a
zip named `<name> - <parts label>` (`folder`, `zip`), next to the full score (`flat`), or, for a single part, the file
`<name>.<extension>` itself (`single`). This module holds the request, its command line and the score work path;
it does not import music21.

Every MusicXML written (`musicxml`, `mxl` and the MIDI made from it) is MusicXML 3.0, the version Sibelius and the other
notation programs open (`zapada.score.musicxml_compat`); the MIDI file has the extension `.mid`.
"""
from __future__ import annotations

import argparse
import logging
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from zapada.audio.track_tree import TrackNode, find_node
from zapada.errors import CodedError
from zapada.files import atomic_destination
from zapada.progress import ProgressReporter
from zapada.runtime.musescore import engrave_pdf
from zapada.score.musicxml_compat import musicxml_package, to_musicxml_3_0
from zapada.score.musicxml_midi import musicxml_to_midi_bytes
from zapada.score.part_selection import indices_of_tracks, read_score_part_rows, select_parts
from zapada.score.score_parts import select_score_parts
from zapada.transcription.glides import Glide
from zapada.works import pipeline
from zapada.works.audio_export import parse_track_name, safe_name
from zapada.works.media import MediaKind, work_kind
from zapada.works.midi_export import MidiTracks, midi_tracks
from zapada.works.stages import EXPORT_SCORE_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

FORMAT_PDF = "pdf"
FORMAT_MUSICXML = "musicxml"
FORMAT_MXL = "mxl"
FORMAT_MIDI = "midi"
FORMATS = (FORMAT_PDF, FORMAT_MUSICXML, FORMAT_MXL, FORMAT_MIDI)
FORMAT_EXTENSIONS = {FORMAT_PDF: "pdf", FORMAT_MUSICXML: "musicxml", FORMAT_MXL: "mxl", FORMAT_MIDI: "mid"}
CONTAINER_FOLDER = "folder"
CONTAINER_ZIP = "zip"
CONTAINER_FLAT = "flat"
CONTAINER_SINGLE = "single"
CONTAINERS = (CONTAINER_FOLDER, CONTAINER_ZIP, CONTAINER_FLAT, CONTAINER_SINGLE)
PAPER_A4 = "a4"
PAPER_LETTER = "letter"
PAPERS = (PAPER_A4, PAPER_LETTER)
WRITE_STEP = "write-score"
PART_NAME_SEPARATOR = " - "  # between the name of the export and the name of the part
# The texts the app passes in the person's language (English when run by hand).
LABEL_SUBTITLE = "full-score"
LABEL_CREDIT = "credit"
LABEL_PARTS = "parts"
LANE_LABEL_PREFIX = "lane:"
SECTION_LABEL_PREFIX = "section:"
# Territories whose paper is US Letter (CLDR measurement data); the rest of the world uses A4.
LETTER_TERRITORIES = frozenset({"BZ", "CA", "CL", "CO", "CR", "GT", "MX", "NI", "PA", "PH", "PR", "SV", "US", "VE"})
DEFAULT_LABELS = {LABEL_SUBTITLE: "Full score", LABEL_CREDIT: "Transcribed with Zapada Studio",
                  LABEL_PARTS: "Parts"}


@dataclass
class ScoreExportRequest:
    """What the person (or the CLI) asks for. `tracks` are the parts the scores carry (empty: all of them);
    `is_full_score` writes the score of all of them and `is_part_files` one score per part, placed as
    `parts_container` says. `part_names` names each track in the person's language, `targets` writes a track for
    another catalog instrument, `tablature` adds a tablature staff to those fretted tracks and `labels` are the
    texts of the score (LABEL_*, `lane:<id>` for the name of a percussion instrument and `section:<label>` for
    the name of a song section)."""

    work_root: Path
    output_dir: Path
    name: str
    formats: tuple[str, ...] = (FORMAT_PDF,)
    tracks: tuple[str, ...] = ()
    is_full_score: bool = True
    is_part_files: bool = False
    parts_container: str = CONTAINER_FOLDER
    part_names: dict[str, str] | None = None
    targets: dict[str, str] | None = None
    tablature: tuple[str, ...] = ()
    paper: str = PAPER_A4
    labels: dict[str, str] = field(default_factory=dict)

    def label(self, key: str) -> str:
        return self.labels.get(key) or DEFAULT_LABELS.get(key, "")

    def prefixed_labels(self, prefix: str) -> dict[str, str]:
        """The labels of a kind (LANE_LABEL_PREFIX, SECTION_LABEL_PREFIX) by the id after the prefix."""
        return {key.removeprefix(prefix): text for key, text in self.labels.items() if key.startswith(prefix)}


@dataclass(frozen=True)
class ScoreFiles:
    """The files of the full score of a work."""

    musicxml: Path
    pdf: Path
    parts: Path


def score_files(paths: WorkPaths) -> ScoreFiles:
    """The score the work shows: the imported one in a score work, otherwise the one built from the notes."""
    source = pipeline.imported_score_source(paths) if is_score_work(paths) else pipeline.default_score_source(paths)
    return ScoreFiles(paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.parts_file(source))


def is_score_work(paths: WorkPaths) -> bool:
    return work_kind(pipeline.read_work_document(paths)) == MediaKind.SCORE


def paper_for_territory(territory: str) -> str:
    """The paper of a country (ISO 3166 code): Letter in the Americas that use it, A4 elsewhere."""
    return PAPER_LETTER if territory.upper() in LETTER_TERRITORIES else PAPER_A4


def score_tracks(work_root: Path) -> MidiTracks:
    """The parts a score of the work can carry, in score order and without families (a percussion part is one staff
    group, not its lanes): what the Export score checklist offers. A score work offers the track tree, as its
    parts.json names them."""
    paths = WorkPaths(work_root)
    tracks = midi_tracks(paths.root)
    if is_score_work(paths):
        return tracks
    nodes = []
    for part in select_score_parts(paths):
        node = find_node(tracks.tree, part.track) or TrackNode(part.track)
        nodes.append(replace(node, children=(), parent=None, ancestors=()))
    return MidiTracks(tuple(nodes), frozenset(node.id for node in nodes))


def full_score_file(request: ScoreExportRequest, score_format: str) -> Path:
    return request.output_dir / f"{safe_name(request.name)}.{FORMAT_EXTENSIONS[score_format]}"


def part_file_name(request: ScoreExportRequest, part_name: str, score_format: str) -> str:
    extension = FORMAT_EXTENSIONS[score_format]
    if request.parts_container == CONTAINER_SINGLE:
        return f"{safe_name(request.name)}.{extension}"
    return f"{safe_name(f'{request.name}{PART_NAME_SEPARATOR}{part_name}')}.{extension}"


def parts_container_path(request: ScoreExportRequest) -> Path:
    """The folder (or the zip, with its extension) the part scores go in; the output folder itself when flat."""
    if request.parts_container in (CONTAINER_FLAT, CONTAINER_SINGLE):
        return request.output_dir
    stem = safe_name(f"{request.name}{PART_NAME_SEPARATOR}{request.label(LABEL_PARTS)}")
    return request.output_dir / (f"{stem}.zip" if request.parts_container == CONTAINER_ZIP else stem)


def write_part_files(request: ScoreExportRequest, files: dict[str, bytes | Path]) -> list[Path]:
    """Places the part scores (`files`: file name to its bytes or to a file to copy) as the request says; returns
    what was written (the zip itself, when zipped)."""
    target = parts_container_path(request)
    if request.parts_container == CONTAINER_ZIP:
        with atomic_destination(target) as temporary, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                if isinstance(content, Path):
                    archive.write(content, name)
                else:
                    archive.writestr(name, content)
        return [target]
    written = []
    for name, content in files.items():
        path = target / name
        with atomic_destination(path) as temporary:
            if isinstance(content, Path):
                shutil.copyfile(content, temporary)
            else:
                temporary.write_bytes(content)
        written.append(path)
    return written


def write_file(path: Path, content: bytes | Path) -> Path:
    with atomic_destination(path) as temporary:
        if isinstance(content, Path):
            shutil.copyfile(content, temporary)
        else:
            temporary.write_bytes(content)
    return path


def export_imported_score(request: ScoreExportRequest, reporter: ProgressReporter | None = None,
                          engrave: Callable[[Path, Path], None] = engrave_pdf) -> list[Path]:
    """A score work: its imported score (or the chosen parts of it) and the sheet of each part, engraved by MuseScore.
    A missing score or PDF is an error with a code: the app makes them first."""
    files = score_files(WorkPaths(request.work_root))
    if not files.musicxml.is_file():
        raise CodedError("score-export-no-score", path=str(files.musicxml))
    rows = read_score_part_rows(files.parts)
    chosen = indices_of_tracks(rows, request.tracks) if request.tracks else {row.track: row for row in rows}
    is_whole = not request.tracks or len(chosen) == len(rows)
    if FORMAT_PDF in request.formats and request.is_full_score and is_whole and not files.pdf.is_file():
        raise CodedError("score-export-no-pdf", path=str(files.pdf))
    written: list[Path] = []
    try:
        with tempfile.TemporaryDirectory() as folder:
            if request.is_full_score:
                musicxml = files.musicxml if is_whole else select_parts(
                    files.musicxml, tuple(index for row in chosen.values() for index in row.indices))
                written += _write_formats(request, musicxml, files.pdf if is_whole else None, Path(folder) / "full",
                                          engrave, lambda score_format: full_score_file(request, score_format))
            if request.is_part_files:
                part_files: dict[str, bytes | Path] = {}
                for number, (track, row) in enumerate(chosen.items(), 1):
                    name = (request.part_names or {}).get(track) or row.name
                    musicxml = select_parts(files.musicxml, row.indices)
                    for score_format in request.formats:
                        file_name = part_file_name(request, name, score_format)
                        part_files[file_name] = _part_content(
                            musicxml, score_format, Path(folder) / f"part-{number}", engrave, Path(file_name).stem)
                    if reporter is not None:
                        reporter.update(WRITE_STEP, number, len(chosen), "tracks")
                written += write_part_files(request, part_files)
    except OSError as error:
        raise CodedError("export-unwritable", str(error), path=str(request.output_dir)) from error
    return written


def score_text_content(musicxml: bytes, score_format: str, stem: str,
                       glides: Sequence[Sequence[Glide]] = ()) -> bytes:
    """A score of the formats made from the MusicXML itself, as it is handed to other programs: MusicXML 3.0
    (`musicxml`), the same compressed with `<stem>.musicxml` as its root file (`mxl`) or the MIDI of its notes
    (`midi`, whose glissandos follow the real curves `glides` of each part when given); the last step before
    writing, whatever version the MusicXML came in."""
    musicxml_3 = to_musicxml_3_0(musicxml)
    if score_format == FORMAT_MXL:
        return musicxml_package(musicxml_3, f"{stem}.{FORMAT_EXTENSIONS[FORMAT_MUSICXML]}")
    if score_format == FORMAT_MIDI:
        return musicxml_to_midi_bytes(musicxml_3, glides)
    return musicxml_3


def _write_formats(request: ScoreExportRequest, musicxml: Path | bytes, pdf: Path | None, folder: Path,
                   engrave: Callable[[Path, Path], None], target: Callable[[str], Path]) -> list[Path]:
    written = []
    for score_format in request.formats:
        if score_format != FORMAT_PDF:
            content = musicxml.read_bytes() if isinstance(musicxml, Path) else musicxml
            written.append(write_file(target(score_format),
                                      score_text_content(content, score_format, target(score_format).stem)))
        elif pdf is not None:
            written.append(write_file(target(score_format), pdf))
        else:
            written.append(write_file(target(score_format), _part_content(musicxml, FORMAT_PDF, folder, engrave)))
    return written


def _part_content(musicxml: Path | bytes, score_format: str, folder: Path,
                  engrave: Callable[[Path, Path], None], stem: str = "score") -> bytes | Path:
    content = musicxml.read_bytes() if isinstance(musicxml, Path) else musicxml
    if score_format != FORMAT_PDF:
        return score_text_content(content, score_format, stem)
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "score.musicxml"
    source.write_bytes(content)
    engraved = folder / "score.pdf"
    engrave(source, engraved)
    return engraved


def parse_pair(text: str) -> tuple[str, str]:
    return parse_track_name(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zapada-studio export-score", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--format", dest="formats", action="append", choices=FORMATS, default=None,
                        help="pdf, musicxml, mxl or midi (repeatable); without any, pdf")
    parser.add_argument("--track", action="append", default=[],
                        help="a part the scores carry (repeatable); without any, all of them")
    parser.add_argument("--no-full-score", action="store_true", help="do not write the full score")
    parser.add_argument("--part-files", action="store_true", help="write one score per part")
    parser.add_argument("--parts-container", choices=CONTAINERS, default=CONTAINER_FOLDER,
                        help="where the part scores go: a folder, a zip, next to the full score or, for one part, "
                             "the file <name> itself")
    parser.add_argument("--part-name", action="append", default=[], type=parse_pair,
                        help="track=name: the name of a part in the score and in its file name")
    parser.add_argument("--target", action="append", default=[], type=parse_pair,
                        help="track=instrument: write the part for another catalog instrument")
    parser.add_argument("--tablature", action="append", default=[], help="a fretted part that adds a tablature staff")
    parser.add_argument("--paper", choices=PAPERS, default=PAPER_A4)
    parser.add_argument("--label", action="append", default=[], type=parse_pair,
                        help="key=text: a text of the score in the person's language (full-score, credit, drum-set, "
                             "parts, lane:<id>, section:<label>)")
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> ScoreExportRequest:
    options = build_parser().parse_args(arguments)
    return ScoreExportRequest(
        options.work_root, options.output_dir.expanduser(), options.name, tuple(options.formats or (FORMAT_PDF,)),
        tuple(options.track), not options.no_full_score, options.part_files, options.parts_container,
        dict(options.part_name) or None, dict(options.target) or None, tuple(options.tablature), options.paper,
        dict(options.label))


def build_arguments(request: ScoreExportRequest) -> list[str]:
    """CLI arguments to queue the export (the inverse of `request_from_arguments`)."""
    arguments = [EXPORT_SCORE_STAGE, str(request.work_root), "--output-dir", str(request.output_dir),
                 "--name", request.name, "--paper", request.paper, "--parts-container", request.parts_container]
    for score_format in request.formats:
        arguments += ["--format", score_format]
    for track in request.tracks:
        arguments += ["--track", track]
    if not request.is_full_score:
        arguments.append("--no-full-score")
    if request.is_part_files:
        arguments.append("--part-files")
    for option, pairs in (("--part-name", request.part_names), ("--target", request.targets),
                          ("--label", request.labels)):
        for key, value in (pairs or {}).items():
            arguments += [option, f"{key}={value}"]
    for track in request.tablature:
        arguments += ["--tablature", track]
    return arguments
