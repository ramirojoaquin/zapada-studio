"""Reading and writing of notes.json and .mid according to docs/formats.md."""
from __future__ import annotations

import bisect
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import mido

from zapada.errors import CodedError, run_cli
from zapada.files import atomic_destination, write_text_atomically
from zapada.formats import NOTES_VERSION, check_format
from zapada.transcription.glides import GLIDE_KEY, MAX_INTERVAL, bend_points, parse_glide
from zapada.transcription.hand_overrides import HandOverride, HandOverrideSet

TICKS_PER_BEAT = 480
DEFAULT_BEATS_PER_MINUTE = 120.0
SUSTAIN_CONTROLLER = 64
DEFAULT_VELOCITY = 80
MIN_PITCH = 21
MAX_PITCH = 108
# General MIDI percussion channel (10, counting from 1).
PERCUSSION_CHANNEL = 9
# Glides go as pitch bend with a range of +-12 semitones (the widest glide, glides.MAX_INTERVAL), set at the start of
# the track with the registered parameter 0 (pitch bend sensitivity): controllers 101 and 100 select it, 6 and 38 give
# the semitones and the cents, and 101 and 100 at 127 close it so no later data entry changes it.
BEND_RANGE_SEMITONES = MAX_INTERVAL
BEND_LIMIT = 8191
RPN_MSB, RPN_LSB, DATA_ENTRY_MSB, DATA_ENTRY_LSB = 101, 100, 6, 38
RPN_PITCH_BEND_SENSITIVITY = (0, 0)
RPN_NULL = (127, 127)


def pieces_of(note: dict) -> int:
    """How many engine notes a note was joined from (zapada.transcription.held_notes): its `pieces`, 1 without it."""
    pieces = note.get("pieces")
    return pieces if isinstance(pieces, int) and not isinstance(pieces, bool) and pieces > 1 else 1


def sort_notes(notes: list[dict]) -> list[dict]:
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def note_entry(note: dict) -> dict:
    """A note as it goes in notes.json; `score_id` (the Verovio element id) is only in those of a score, `pieces`
    (how many engine notes a held note was joined from) only when there are 2 or more and `glide` only in the note a
    glide leaves from (zapada.transcription.glides)."""
    entry = {
        "pitch": int(note["pitch"]),
        "start": round(float(note["start"]), 4),
        "end": round(float(note["end"]), 4),
        "velocity": None if note.get("velocity") is None else int(note["velocity"]),
        "hand": note.get("hand"),
    }
    if note.get("score_id"):
        entry["score_id"] = note["score_id"]
    if pieces_of(note) > 1:
        entry["pieces"] = pieces_of(note)
    glide = parse_glide(note.get(GLIDE_KEY))
    if glide is not None:
        entry[GLIDE_KEY] = glide.to_dict()
    return entry


def write_notes_file(path: Path, source: str, notes: list[dict], pedal: list[dict]) -> None:
    payload = {
        "version": NOTES_VERSION,
        "source": source,
        "notes": [note_entry(note) for note in sort_notes(notes)],
        "pedal": [
            {"start": round(float(span["start"]), 4), "end": round(float(span["end"]), 4)}
            for span in sorted(pedal, key=lambda span: span["start"])
        ],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def read_notes_file(path: Path) -> tuple[list[dict], list[dict]]:
    """(notes, pedal) of a notes.json. Raises CodedError: "notes-unreadable" if it cannot be read or does not have the
    shape of the contract (an object with a list of notes), "outdated-format" for another version."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CodedError("notes-unreadable", str(error), path=str(path)) from error
    if not isinstance(payload, dict):
        raise CodedError("notes-unreadable", f"not an object: {type(payload).__name__}", path=str(path))
    check_format(payload, NOTES_VERSION, path)
    notes, pedal = payload.get("notes"), payload.get("pedal", [])
    if not isinstance(notes, list) or not isinstance(pedal, list):
        raise CodedError("notes-unreadable", "notes and pedal must be lists", path=str(path))
    return notes, pedal


class TempoMap:
    """Piecewise tempo in quarter notes: each point (quarter note, quarter notes per minute) rules until the next one.
    It converts from quarter notes to seconds and from seconds to MIDI ticks (480 per quarter note)."""

    def __init__(self, points: Sequence[tuple[float, float]]) -> None:
        ordered = sorted(points)
        self.points: list[tuple[float, float]] = [(0.0, ordered[0][1])]
        for quarter, bpm in ordered:
            if quarter > 0 and bpm != self.points[-1][1]:
                self.points.append((quarter, bpm))
        self._quarters = [quarter for quarter, _ in self.points]
        self._seconds = [0.0]
        for index in range(1, len(self.points)):
            span = self._quarters[index] - self._quarters[index - 1]
            self._seconds.append(self._seconds[-1] + span * 60.0 / self.points[index - 1][1])

    def scaled(self, factor: float) -> TempoMap:
        return TempoMap([(quarter, bpm * factor) for quarter, bpm in self.points])

    def seconds_at(self, quarter: float) -> float:
        index = bisect.bisect_right(self._quarters, quarter) - 1
        return self._seconds[index] + (quarter - self._quarters[index]) * 60.0 / self.points[index][1]

    def quarter_at(self, seconds: float) -> float:
        index = bisect.bisect_right(self._seconds, seconds) - 1
        return self._quarters[index] + (seconds - self._seconds[index]) * self.points[index][1] / 60.0


def seconds_to_ticks(seconds: float, tempo_map: TempoMap | None = None) -> int:
    quarters = tempo_map.quarter_at(seconds) if tempo_map else seconds * DEFAULT_BEATS_PER_MINUTE / 60
    return round(quarters * TICKS_PER_BEAT)


def bend_value(semitones: float) -> int:
    """The pitch wheel value of a bend in semitones, with the range BEND_RANGE_SEMITONES."""
    return max(-BEND_LIMIT - 1, min(BEND_LIMIT, round(semitones / BEND_RANGE_SEMITONES * (BEND_LIMIT + 1))))


def bend_range_messages(channel: int) -> list[mido.Message]:
    """The registered parameter that sets the pitch bend range to BEND_RANGE_SEMITONES."""
    values = ((RPN_MSB, RPN_PITCH_BEND_SENSITIVITY[0]), (RPN_LSB, RPN_PITCH_BEND_SENSITIVITY[1]),
              (DATA_ENTRY_MSB, BEND_RANGE_SEMITONES), (DATA_ENTRY_LSB, 0), (RPN_MSB, RPN_NULL[0]),
              (RPN_LSB, RPN_NULL[1]))
    return [mido.Message("control_change", channel=channel, control=control, value=value) for control, value in values]


def build_note_track(notes: list[dict], pedal: list[dict], tempo_map: TempoMap | None = None,
                     channel: int = 0) -> mido.MidiTrack:
    """The notes and the sustain pedal; with glides, the pitch bend range at the start and their bends (a bend at the
    same tick as a note goes after its release and before its attack)."""
    events: list[tuple[int, float, mido.Message]] = []
    for note in notes:
        start_tick = seconds_to_ticks(note["start"], tempo_map)
        end_tick = max(seconds_to_ticks(note["end"], tempo_map), start_tick + 1)
        velocity = note.get("velocity") or DEFAULT_VELOCITY
        events.append((start_tick, 1, mido.Message("note_on", channel=channel, note=note["pitch"], velocity=velocity)))
        events.append((end_tick, 0, mido.Message("note_off", channel=channel, note=note["pitch"], velocity=0)))
    for span in pedal:
        start_tick = seconds_to_ticks(span["start"], tempo_map)
        end_tick = max(seconds_to_ticks(span["end"], tempo_map), start_tick + 1)
        events.append((start_tick, 1, mido.Message("control_change", control=SUSTAIN_CONTROLLER, value=127)))
        events.append((end_tick, 0, mido.Message("control_change", control=SUSTAIN_CONTROLLER, value=0)))
    bends = bend_points(notes)
    for seconds, semitones in bends:
        events.append((seconds_to_ticks(seconds, tempo_map), 0.5,
                       mido.Message("pitchwheel", channel=channel, pitch=bend_value(semitones))))
    events.sort(key=lambda event: (event[0], event[1]))
    track = mido.MidiTrack()
    if bends:
        track.extend(bend_range_messages(channel))
    previous_tick = 0
    for tick, _, message in events:
        track.append(message.copy(time=tick - previous_tick))
        previous_tick = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def build_tempo_track(tempo_map: TempoMap | None) -> mido.MidiTrack:
    points = tempo_map.points if tempo_map else [(0.0, DEFAULT_BEATS_PER_MINUTE)]
    track = mido.MidiTrack()
    previous_tick = 0
    for quarter, bpm in points:
        tick = round(quarter * TICKS_PER_BEAT)
        track.append(mido.MetaMessage("set_tempo", tempo=round(60_000_000 / bpm), time=tick - previous_tick))
        previous_tick = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def write_midi_file(path: Path, notes: list[dict], pedal: list[dict], tempo_map: TempoMap | None = None,
                    channel: int = 0) -> None:
    """Type 1 MIDI, PPQ 480, 120 BPM unless a tempo map is requested (scores carry their own). Track 1: right hand or
    everything; track 2: left hand if it exists. `channel` is the notes' channel (PERCUSSION_CHANNEL for the drums)."""
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    tempo_track = build_tempo_track(tempo_map)
    left_notes = [note for note in notes if note.get("hand") == "L"]
    main_notes = [note for note in notes if note.get("hand") != "L"]
    midi.tracks.append(tempo_track)
    midi.tracks.append(build_note_track(main_notes, pedal, tempo_map, channel))
    if left_notes:
        midi.tracks.append(build_note_track(left_notes, [], tempo_map, channel))
    with atomic_destination(path) as temporary:
        midi.save(str(temporary))


def _source_stem(notes_path: Path) -> str:
    name = Path(notes_path).name
    return name[: -len(".notes.json")] if name.endswith(".notes.json") else Path(name).stem


def hands_file_for(notes_path: Path) -> Path:
    """`<source>.notes.json` -> `<source>.hands.json`, in the same folder."""
    return Path(notes_path).with_name(f"{_source_stem(notes_path)}.hands.json")


def midi_file_for(notes_path: Path) -> Path:
    return Path(notes_path).with_name(f"{_source_stem(notes_path)}.mid")


def read_hand_overrides(path: Path) -> HandOverrideSet:
    """The saved corrections; empty if the file does not exist. An unreadable file is a CodedError."""
    path = Path(path)
    if not path.is_file():
        return HandOverrideSet()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TypeError(f"not an object: {type(payload).__name__}")
        if payload.get("version") != 1:
            raise CodedError("hands-version-unsupported", path=str(path), version=str(payload.get("version")))
        return HandOverrideSet([
            HandOverride(int(entry["pitch"]), float(entry["start"]), entry["hand"]) for entry in payload["overrides"]
        ])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("hands-unreadable", str(error), path=str(path)) from error


def write_hand_overrides(path: Path, overrides: HandOverrideSet) -> None:
    """Saves the corrections; with none, it deletes the file."""
    path = Path(path)
    if not len(overrides):
        path.unlink(missing_ok=True)
        return
    payload = {
        "version": 1,
        "overrides": [{"pitch": entry.pitch, "start": entry.start, "hand": entry.hand}
                      for entry in overrides.entries()],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def apply_saved_hands(notes_path: Path, notes: list[dict]) -> list[dict]:
    return read_hand_overrides(hands_file_for(notes_path)).apply(notes)


def convert_notes_file_to_midi(notes_path: Path, midi_path: Path) -> None:
    notes, pedal = read_notes_file(notes_path)
    write_midi_file(midi_path, apply_saved_hands(notes_path, notes), pedal)


def save_hand_overrides(notes_path: Path, overrides: HandOverrideSet, notes: list[dict]) -> None:
    """Saves the corrections and rewrites the source's .mid with the corrected hands (track 2 = left).

    `notes` already carries the final hands. Moving a note to another hand does not change the sound, so the .mid
    keeps its modification date: otherwise the already rendered audio (which depends on that date) would be generated
    again."""
    write_hand_overrides(hands_file_for(notes_path), overrides)
    midi_path = midi_file_for(notes_path)
    if not midi_path.is_file():
        return
    original = midi_path.stat()
    _, pedal = read_notes_file(notes_path)
    write_midi_file(midi_path, notes, pedal)
    os.utime(midi_path, ns=(original.st_atime_ns, original.st_mtime_ns))


def main(arguments: list[str]) -> int:
    if len(arguments) != 3 or arguments[0] != "notes-to-midi":
        print("Usage: python -m zapada.transcription.notes_io notes-to-midi <notes.json> <output.mid>", file=sys.stderr)
        return 2
    convert_notes_file_to_midi(Path(arguments[1]), Path(arguments[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
