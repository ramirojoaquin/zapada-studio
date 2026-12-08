"""Parte una sección transcripta (coros, trompetas) en líneas: notas, MIDI, audio y entradas de tracks.json.

Formato en docs/formats.md ("Líneas de una sección"); reparto en zapada.transcription.section_lines y audio en zapada.transcription.line_audio.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError
from zapada.instruments.model import Instrument
from zapada.transcription.line_audio import is_clean_line, separate_lines
from zapada.transcription.notes_io import write_text_atomically
from zapada.transcription.section_lines import count_lines, measure_voices, split_lines
from zapada.transcription.section_polyphony import drop_high_overtones
from zapada.transcription.track_notes import (
    DRUM_TRACK,
    MONOPHONIC,
    SECTION_FAMILIES,
    TRACKS_MANIFEST_LOCK,
    UNIT_SEPARATOR,
    manifest_file,
    read_tracks_manifest,
    track_midi_file,
    track_notes_file,
    track_source,
    transcription_family,
    write_track_midi,
    write_track_notes,
)
from zapada.works.work import WorkPaths

LINE_SEPARATOR = "~"
ORIGIN_SECTION_LINE = "section-line"
LINES_DIR = "lines"
REST_FILE = "rest.flac"
STEP_ID = "split-lines"
# La voz cuenta como sección (los coros); la principal casi nunca pasa SECTION_SHARE y queda en 1 línea.
LINE_FAMILIES = SECTION_FAMILIES | {"voice"}


def line_track(section: str, line: int) -> str:
    return f"{section}{LINE_SEPARATOR}{line}"


def is_line_track(track: str) -> bool:
    return LINE_SEPARATOR in track


def section_of(track: str) -> str:
    return track.split(LINE_SEPARATOR, 1)[0]


def is_section_instrument(instrument: Instrument, track: str, has_children: bool = False) -> bool:
    """Si una pista con esa ficha puede partirse en líneas: voz, metales, maderas o cuerdas frotadas; nunca la batería,
    una línea ni una familia curada con hijas (Vientos se parte en sus cabezas, no en líneas)."""
    return (track != DRUM_TRACK and not is_line_track(track) and not has_children
            and transcription_family(instrument) in LINE_FAMILIES)


def lines_dir(paths: WorkPaths, section: str) -> Path:
    return paths.stems_dir / LINES_DIR / section.replace(UNIT_SEPARATOR, "-")


def line_audio_file(paths: WorkPaths, section: str, line: int) -> Path:
    return lines_dir(paths, section) / f"line-{line}.flac"


def _read_notes(path: Path) -> list[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))["notes"]
    except (OSError, ValueError, KeyError) as error:
        raise CodedError("notes-unreadable", str(error), path=str(path)) from error


def remove_lines(paths: WorkPaths, section: str) -> None:
    """Borra las líneas de una sección (sus notas, MIDI, audio y entradas) y `lines` y `voices` de la sección."""
    with TRACKS_MANIFEST_LOCK:
        manifest = read_tracks_manifest(paths)
        tracks = manifest["tracks"]
        old = [track for track in tracks if is_line_track(track) and section_of(track) == section]
        for track in old:
            del tracks[track]
            for path in (track_notes_file(paths, track), track_midi_file(paths, track)):
                path.unlink(missing_ok=True)
        if section in tracks:
            tracks[section].pop("lines", None)
            tracks[section].pop("voices", None)
        write_text_atomically(manifest_file(paths), json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    folder = lines_dir(paths, section)
    if folder.is_dir():
        for path in folder.glob("*.flac"):
            path.unlink()
        folder.rmdir()


def split_section(paths: WorkPaths, section: str) -> int:
    """Cuenta las líneas de la sección con sus notas activas y, con 2 o más, escribe cada línea; con 1 borra las que
    hubiera. Devuelve la cantidad de líneas."""
    started = time.monotonic()
    entry = read_tracks_manifest(paths)["tracks"].get(section)
    if not isinstance(entry, dict):
        raise CodedError("track-missing", track=section)
    raw = _read_notes(track_notes_file(paths, section))
    kept = drop_high_overtones([{**note, "amplitude": note.get("velocity", 64), "index": index}
                                for index, note in enumerate(raw)])
    notes = [raw[event["index"]] for event in kept]
    line_count = count_lines(notes)
    remove_lines(paths, section)
    if line_count < 2:
        return 1
    lines = split_lines(notes, line_count)
    audio_path = paths.root / entry["origin"]["files"][0]
    audio, sample_rate = soundfile.read(audio_path, dtype="float32", always_2d=True)
    separated = separate_lines(audio, sample_rate, notes, lines, line_count)
    folder = lines_dir(paths, section)
    folder.mkdir(parents=True, exist_ok=True)
    soundfile.write(folder / REST_FILE, np.asarray(separated.residual), sample_rate)
    created = datetime.now().replace(microsecond=0).isoformat()
    line_entries = {}
    for line in range(1, line_count + 1):
        track = line_track(section, line)
        line_notes = [note for note, assigned in zip(notes, lines, strict=True) if assigned == line]
        write_track_notes(track_notes_file(paths, track), track_source(track), line_notes, None)
        write_track_midi(track_midi_file(paths, track), line_notes, MONOPHONIC)
        audio_file = line_audio_file(paths, section, line)
        soundfile.write(audio_file, separated.lines[line - 1], sample_rate)
        share = separated.conflict_shares[line - 1]
        line_entries[track] = {
            "source": track_source(track), "file": str(track_notes_file(paths, track).relative_to(paths.root)),
            "instrument": entry["instrument"], "instrument_choice": entry.get("instrument_choice"),
            "mode": MONOPHONIC, "stems": [section],
            "origin": {"kind": ORIGIN_SECTION_LINE, "files": [str(audio_file.relative_to(paths.root))],
                       "section": section, "line": line},
            "engine": entry.get("engine"), "notes": len(line_notes), "conflict_share": share,
            "is_clean": is_clean_line(share), "seconds": round(time.monotonic() - started, 1), "created": created}
    with TRACKS_MANIFEST_LOCK:
        manifest = read_tracks_manifest(paths)
        manifest["tracks"][section] = {**manifest["tracks"][section], "lines": line_count,
                                       "voices": measure_voices(notes)}
        manifest["tracks"].update(line_entries)
        write_text_atomically(manifest_file(paths), json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    return line_count


def line_files(manifest: dict) -> dict[str, str]:
    """El audio de cada línea de tracks.json, relativo a la carpeta de la obra (para zapada.audio.mix_proxy)."""
    return {track: entry["origin"]["files"][0] for track, entry in manifest.get("tracks", {}).items()
            if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE}


def section_lines_of(manifest: dict) -> tuple[dict[str, str], frozenset[str]]:
    """Las líneas de tracks.json con su sección, y las que no son limpias (para zapada.audio.mix_state.CuratedMix)."""
    lines = {track: entry["origin"]["section"] for track, entry in manifest.get("tracks", {}).items()
             if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE}
    dirty = frozenset(track for track in lines if not manifest["tracks"][track].get("is_clean", False))
    return lines, dirty
