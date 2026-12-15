"""Splits a transcribed section (choirs, trumpets) into lines: notes, MIDI, audio and tracks.json entries.

Format in docs/formats.md ("Lines of a section"); split in zapada.transcription.section_lines and audio in
zapada.transcription.line_audio.
"""
from __future__ import annotations

import time
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError
from zapada.instruments.model import Instrument
from zapada.transcription.line_audio import is_clean_line, separate_lines
from zapada.transcription.notes_io import read_notes_file
from zapada.transcription.section_lines import count_lines, measure_voices, split_lines
from zapada.transcription.section_polyphony import drop_high_overtones
from zapada.transcription.track_notes import (
    DRUM_TRACK,
    MONOPHONIC,
    SECTION_FAMILIES,
    UNIT_SEPARATOR,
    read_tracks_manifest,
    track_midi_file,
    track_notes_file,
    track_source,
    transcription_family,
    update_tracks_manifest,
    write_track_midi,
    write_track_notes,
)
from zapada.works.work import WorkPaths, relative_work_path, resolve_work_path

LINE_SEPARATOR = "~"
ORIGIN_SECTION_LINE = "section-line"
LINES_DIR = "lines"
REST_FILE = "rest.flac"
STEP_ID = "split-lines"
# The voice counts as a section (the choirs); the lead almost never passes SECTION_SHARE and stays at 1 line.
LINE_FAMILIES = SECTION_FAMILIES | {"voice"}


def line_track(section: str, line: int) -> str:
    return f"{section}{LINE_SEPARATOR}{line}"


def is_line_track(track: str) -> bool:
    return LINE_SEPARATOR in track


def section_of(track: str) -> str:
    return track.split(LINE_SEPARATOR, 1)[0]


def is_section_instrument(instrument: Instrument, track: str, has_children: bool = False) -> bool:
    """Whether a track with that sheet can be split into lines: voice, brass, woodwinds or bowed strings; never the
    drums, a single line nor a curated family with children (Winds is split into its heads, not into lines)."""
    return (track != DRUM_TRACK and not is_line_track(track) and not has_children
            and transcription_family(instrument) in LINE_FAMILIES)


def lines_dir(paths: WorkPaths, section: str) -> Path:
    return paths.stems_dir / LINES_DIR / section.replace(UNIT_SEPARATOR, "-")


def line_audio_file(paths: WorkPaths, section: str, line: int) -> Path:
    return lines_dir(paths, section) / f"line-{line}.flac"


def remove_lines(paths: WorkPaths, section: str) -> None:
    """Deletes the lines of a section (their notes, MIDI, audio and entries) and the section's `lines` and `voices`."""
    def drop_lines(manifest: dict) -> None:
        tracks = manifest["tracks"]
        old = [track for track in tracks if is_line_track(track) and section_of(track) == section]
        for track in old:
            del tracks[track]
            for path in (track_notes_file(paths, track), track_midi_file(paths, track)):
                path.unlink(missing_ok=True)
        if section in tracks:
            tracks[section].pop("lines", None)
            tracks[section].pop("voices", None)

    update_tracks_manifest(paths, drop_lines)
    folder = lines_dir(paths, section)
    if folder.is_dir():
        for path in folder.glob("*.flac"):
            path.unlink()
        folder.rmdir()


def split_section(paths: WorkPaths, section: str) -> int:
    """Counts the section's lines with their active notes and, with 2 or more, writes each line; with 1 it deletes any
    there were. Returns the number of lines."""
    started = time.monotonic()
    entry = read_tracks_manifest(paths)["tracks"].get(section)
    if not isinstance(entry, dict):
        raise CodedError("track-missing", track=section)
    raw, _ = read_notes_file(track_notes_file(paths, section))
    kept = drop_high_overtones([{**note, "amplitude": note.get("velocity", 64), "index": index}
                                for index, note in enumerate(raw)])
    notes = [raw[event["index"]] for event in kept]
    line_count = count_lines(notes)
    remove_lines(paths, section)
    if line_count < 2:
        return 1
    lines = split_lines(notes, line_count)
    audio_path = resolve_work_path(paths.root, entry["origin"]["files"][0])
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
            "source": track_source(track), "file": relative_work_path(paths.root, track_notes_file(paths, track)),
            "instrument": entry["instrument"], "instrument_choice": entry.get("instrument_choice"),
            "mode": MONOPHONIC, "stems": [section],
            "origin": {"kind": ORIGIN_SECTION_LINE, "files": [relative_work_path(paths.root, audio_file)],
                       "section": section, "line": line},
            "engine": entry.get("engine"), "notes": len(line_notes), "conflict_share": share,
            "is_clean": is_clean_line(share), "seconds": round(time.monotonic() - started, 1), "created": created}
    def add_lines(manifest: dict) -> None:
        manifest["tracks"][section] = {**manifest["tracks"][section], "lines": line_count,
                                       "voices": measure_voices(notes)}
        manifest["tracks"].update(line_entries)

    update_tracks_manifest(paths, add_lines)
    return line_count


def _line_entries(manifest: dict, sections: Collection[str]) -> dict[str, dict]:
    return {track: entry for track, entry in manifest.get("tracks", {}).items()
            if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE
            and entry["origin"].get("section") in sections}


def line_files(manifest: dict, sections: Collection[str]) -> dict[str, str]:
    """The audio of each line of `sections` (those the user split into lines, a section stays as one track until
    then) from tracks.json, relative to the work folder (for zapada.audio.mix_proxy)."""
    return {track: entry["origin"]["files"][0] for track, entry in _line_entries(manifest, sections).items()}


def section_lines_of(manifest: dict, sections: Collection[str]) -> tuple[dict[str, str], frozenset[str]]:
    """The lines of `sections` in tracks.json with their section, and those that are not clean (for
    zapada.audio.mix_state.CuratedMix)."""
    lines = {track: entry["origin"]["section"] for track, entry in _line_entries(manifest, sections).items()}
    dirty = frozenset(track for track in lines if not manifest["tracks"][track].get("is_clean", False))
    return lines, dirty
