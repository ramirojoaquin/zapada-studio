"""Exportar una obra como DAWproject (COMP-20), el formato abierto de Bitwig (MIT): un zip con `project.xml`,
`metadata.xml` y el audio.

Lleva las pistas separadas como pistas de audio (si la obra las tiene y se piden), las notas de cada parte como pista de
notas, el tempo y los marcadores. El tiempo del arreglo va en pulsos (negras) con el tempo constante de
`midi_export.estimate_tempo`; el audio, en segundos de su archivo. `project.xml` valida contra el `Project.xsd`
publicado (tests/fixtures/dawproject).
"""
from __future__ import annotations

import logging
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import soundfile

from zapada.errors import CodedError
from zapada.files import atomic_destination
from zapada.project import read_version
from zapada.separation import stems
from zapada.transcription.notes_io import DEFAULT_VELOCITY
from zapada.works.midi_export import ExportError, PartNotes, collect_part_notes, estimate_tempo, read_marker_times
from zapada.works.work import WorkPaths, read_work_document

logger = logging.getLogger(__name__)

DAWPROJECT_VERSION = "1.0"
APPLICATION_NAME = "Zapada Studio"
MASTER_ID = "master-channel"
AUDIO_FOLDER = "audio"
BEATS_PRECISION = 6


def format_beats(value: float) -> str:
    return f"{value:.{BEATS_PRECISION}f}".rstrip("0").rstrip(".") or "0"


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _add_track(structure: ElementTree.Element, index: int, name: str, content_type: str) -> str:
    """Una pista con su canal, que sale por el canal maestro; devuelve el id de la pista."""
    track_id = f"track-{index}"
    track = ElementTree.SubElement(structure, "Track", id=track_id, name=name, contentType=content_type,
                                   loaded="true")
    ElementTree.SubElement(track, "Channel", id=f"channel-{index}", role="regular", audioChannels="2",
                           destination=MASTER_ID)
    return track_id


def _audio_clip(lanes: ElementTree.Element, track_id: str, stem_id: str, stem_name: str, archive_path: str,
                audio_path: Path, bpm: float) -> None:
    info = soundfile.info(str(audio_path))
    duration = info.frames / info.samplerate
    track_lanes = ElementTree.SubElement(lanes, "Lanes", id=f"lanes-{stem_id}", track=track_id)
    clips = ElementTree.SubElement(track_lanes, "Clips", id=f"clips-{stem_id}")
    clip = ElementTree.SubElement(clips, "Clip", time="0", duration=format_beats(duration * bpm / 60),
                                  contentTimeUnit="seconds", playStart="0", playStop=f"{duration:.6f}", name=stem_name)
    audio = ElementTree.SubElement(clip, "Audio", id=f"audio-{stem_id}", timeUnit="seconds",
                                   duration=f"{duration:.6f}", channels=str(info.channels),
                                   sampleRate=str(info.samplerate))
    ElementTree.SubElement(audio, "File", path=archive_path)


def _notes_clip(lanes: ElementTree.Element, track_id: str, index: int, entry: PartNotes, bpm: float) -> None:
    track_lanes = ElementTree.SubElement(lanes, "Lanes", id=f"lanes-notes-{index}", track=track_id)
    clips = ElementTree.SubElement(track_lanes, "Clips", id=f"clips-notes-{index}")
    end = max(note["end"] for note in entry.notes)
    clip = ElementTree.SubElement(clips, "Clip", time="0", duration=format_beats(end * bpm / 60), name=entry.name)
    notes = ElementTree.SubElement(clip, "Notes", id=f"notes-{index}", timeUnit="beats")
    for note in entry.notes:
        start = note["start"] * bpm / 60
        length = max(note["end"] - note["start"], 0.0) * bpm / 60
        velocity = (note.get("velocity") or DEFAULT_VELOCITY) / 127
        ElementTree.SubElement(notes, "Note", time=format_beats(start), duration=format_beats(length),
                               channel=str(entry.channel), key=str(note["pitch"]), vel=f"{velocity:.4f}")


def separated_stem_files(paths: WorkPaths) -> list[tuple[str, Path]]:
    """(nombre, archivo) de las pistas separadas de la obra que existen en disco; vacío sin separación."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return []
    return [(entry.name, paths.stems_dir / entry.file) for entry in manifest.stems
            if (paths.stems_dir / entry.file).is_file()]


def build_project_xml(work_root: Path, title: str, parts: list[PartNotes], stem_files: list[tuple[str, str, Path]],
                      bpm: float) -> ElementTree.Element:
    """Arma `project.xml`. `stem_files` son (nombre, ruta dentro del zip, archivo en disco)."""
    project = ElementTree.Element("Project", version=DAWPROJECT_VERSION)
    ElementTree.SubElement(project, "Application", name=APPLICATION_NAME, version=read_version())
    transport = ElementTree.SubElement(project, "Transport")
    ElementTree.SubElement(transport, "Tempo", id="tempo", unit="bpm", value=f"{bpm:g}", min="20", max="999")
    ElementTree.SubElement(transport, "TimeSignature", id="time-signature", numerator="4", denominator="4")
    structure = ElementTree.SubElement(project, "Structure")
    track_ids: list[tuple[str, str]] = []
    index = 1
    for name, _archive_path, _audio_path in stem_files:
        track_ids.append((_add_track(structure, index, name, "audio"), name))
        index += 1
    note_track_ids = []
    for entry in parts:
        note_track_ids.append(_add_track(structure, index, entry.name, "notes"))
        index += 1
    master = ElementTree.SubElement(structure, "Track", id="master-track", name=title, contentType="audio",
                                    loaded="true")
    ElementTree.SubElement(master, "Channel", id=MASTER_ID, role="master", audioChannels="2")
    arrangement = ElementTree.SubElement(project, "Arrangement", id="arrangement")
    lanes = ElementTree.SubElement(arrangement, "Lanes", id="lanes", timeUnit="beats")
    for position, ((track_id, name), (_name, archive_path, audio_path)) in enumerate(
            zip(track_ids, stem_files, strict=True)):
        _audio_clip(lanes, track_id, f"stem-{position}", name, archive_path, audio_path, bpm)
    for position, (track_id, entry) in enumerate(zip(note_track_ids, parts, strict=True)):
        _notes_clip(lanes, track_id, position, entry, bpm)
    markers = read_marker_times(work_root)
    if markers:
        marker_list = ElementTree.SubElement(arrangement, "Markers", id="markers", timeUnit="beats")
        for at_seconds, label in markers:
            ElementTree.SubElement(marker_list, "Marker", time=format_beats(at_seconds * bpm / 60),
                                   name=label or "marker")
    return project


def build_metadata_xml(title: str, artist: str) -> ElementTree.Element:
    metadata = ElementTree.Element("MetaData")
    ElementTree.SubElement(metadata, "Title").text = title
    if artist:
        ElementTree.SubElement(metadata, "Artist").text = artist
    return metadata


def _to_bytes(root: ElementTree.Element) -> bytes:
    ElementTree.indent(root)
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def read_title_and_artist(paths: WorkPaths) -> tuple[str, str]:
    """Title and artist from obra.json; the folder name and no artist if it cannot be read (logged)."""
    try:
        document = read_work_document(paths)
    except CodedError as error:
        logger.warning("Exporting %s without its title: %s", paths.root, error)
        return paths.root.name, ""
    return str(document.get("title") or paths.root.name), str(document.get("artist") or "")


def export_dawproject(work_root: Path, destination: Path, include_stems: bool = True) -> int:
    """Escribe el DAWproject (atómico) y devuelve cuántas pistas lleva (de audio y de notas)."""
    paths = WorkPaths(Path(work_root))
    heading, artist = read_title_and_artist(paths)
    parts = collect_part_notes(paths.root)
    bpm = estimate_tempo(paths.root, parts[0].part.notes_source)
    stem_files = [(name, f"{AUDIO_FOLDER}/{file.name}", file)
                  for name, file in (separated_stem_files(paths) if include_stems else [])]
    project = build_project_xml(paths.root, heading, parts, stem_files, bpm)
    try:
        with atomic_destination(destination) as temporary, zipfile.ZipFile(temporary, "w") as archive:
            archive.writestr("metadata.xml", _to_bytes(build_metadata_xml(heading, artist)),
                             compress_type=zipfile.ZIP_DEFLATED)
            archive.writestr("project.xml", _to_bytes(project), compress_type=zipfile.ZIP_DEFLATED)
            for _name, archive_path, audio_path in stem_files:
                archive.write(audio_path, archive_path, compress_type=zipfile.ZIP_STORED)
    except OSError as error:
        raise ExportError("export-unwritable", str(error), path=str(destination)) from error
    return len(stem_files) + len(parts)
