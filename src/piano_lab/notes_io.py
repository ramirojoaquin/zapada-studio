"""Lectura y escritura de notes.json y .mid segun docs/formats.md."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import mido

from piano_lab.errors import CodedError, run_cli
from piano_lab.hand_overrides import HandOverride, HandOverrideSet

TICKS_PER_BEAT = 480
DEFAULT_BEATS_PER_MINUTE = 120.0
TICKS_PER_SECOND = TICKS_PER_BEAT * 2
SUSTAIN_CONTROLLER = 64
DEFAULT_VELOCITY = 80
MIN_PITCH = 21
MAX_PITCH = 108


def sort_notes(notes: list[dict]) -> list[dict]:
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def write_text_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def note_entry(note: dict) -> dict:
    """Una nota como va en notes.json; `score_id` (id del elemento de Verovio) solo está en las de una partitura."""
    entry = {
        "pitch": int(note["pitch"]),
        "start": round(float(note["start"]), 4),
        "end": round(float(note["end"]), 4),
        "velocity": None if note.get("velocity") is None else int(note["velocity"]),
        "hand": note.get("hand"),
    }
    if note.get("score_id"):
        entry["score_id"] = note["score_id"]
    return entry


def write_notes_file(path: Path, source: str, notes: list[dict], pedal: list[dict]) -> None:
    payload = {
        "version": 1,
        "source": source,
        "notes": [note_entry(note) for note in sort_notes(notes)],
        "pedal": [
            {"start": round(float(span["start"]), 4), "end": round(float(span["end"]), 4)}
            for span in sorted(pedal, key=lambda span: span["start"])
        ],
    }
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def read_notes_file(path: Path) -> tuple[list[dict], list[dict]]:
    with Path(path).open(encoding="utf-8") as notes_file:
        payload = json.load(notes_file)
    if payload.get("version") != 1:
        raise CodedError("notes-version-unsupported", path=str(path), version=str(payload.get("version")))
    return payload["notes"], payload.get("pedal", [])


def seconds_to_ticks(seconds: float, beats_per_minute: float = DEFAULT_BEATS_PER_MINUTE) -> int:
    return round(seconds * TICKS_PER_BEAT * beats_per_minute / 60)


def ticks_to_seconds(ticks: int) -> float:
    return ticks / TICKS_PER_SECOND


def build_note_track(notes: list[dict], pedal: list[dict],
                     beats_per_minute: float = DEFAULT_BEATS_PER_MINUTE) -> mido.MidiTrack:
    events: list[tuple[int, int, mido.Message]] = []
    for note in notes:
        start_tick = seconds_to_ticks(note["start"], beats_per_minute)
        end_tick = max(seconds_to_ticks(note["end"], beats_per_minute), start_tick + 1)
        velocity = note.get("velocity") or DEFAULT_VELOCITY
        events.append((start_tick, 1, mido.Message("note_on", note=note["pitch"], velocity=velocity)))
        events.append((end_tick, 0, mido.Message("note_off", note=note["pitch"], velocity=0)))
    for span in pedal:
        start_tick = seconds_to_ticks(span["start"], beats_per_minute)
        end_tick = max(seconds_to_ticks(span["end"], beats_per_minute), start_tick + 1)
        events.append((start_tick, 1, mido.Message("control_change", control=SUSTAIN_CONTROLLER, value=127)))
        events.append((end_tick, 0, mido.Message("control_change", control=SUSTAIN_CONTROLLER, value=0)))
    events.sort(key=lambda event: (event[0], event[1]))
    track = mido.MidiTrack()
    previous_tick = 0
    for tick, _, message in events:
        track.append(message.copy(time=tick - previous_tick))
        previous_tick = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def write_midi_file(path: Path, notes: list[dict], pedal: list[dict],
                    beats_per_minute: float = DEFAULT_BEATS_PER_MINUTE) -> None:
    """MIDI tipo 1, PPQ 480, 120 BPM salvo que se pida otro (las partituras llevan su tempo). Pista 1: derecha o todo;
    pista 2: izquierda si existe."""
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    tempo_track = mido.MidiTrack([
        mido.MetaMessage("set_tempo", tempo=round(60_000_000 / beats_per_minute), time=0),
        mido.MetaMessage("end_of_track", time=0),
    ])
    left_notes = [note for note in notes if note.get("hand") == "L"]
    main_notes = [note for note in notes if note.get("hand") != "L"]
    midi.tracks.append(tempo_track)
    midi.tracks.append(build_note_track(main_notes, pedal, beats_per_minute))
    if left_notes:
        midi.tracks.append(build_note_track(left_notes, [], beats_per_minute))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    midi.save(str(temporary))
    os.replace(temporary, path)


def read_midi_file(path: Path) -> tuple[list[dict], list[dict]]:
    """Lee notas y pedal de un .mid escrito segun el contrato (tempo fijo 120 BPM)."""
    midi = mido.MidiFile(str(path))
    if midi.ticks_per_beat != TICKS_PER_BEAT:
        raise CodedError("midi-ppq-unexpected", path=str(path), found=midi.ticks_per_beat, expected=TICKS_PER_BEAT)
    notes: list[dict] = []
    pedal: list[dict] = []
    for track_index, track in enumerate(midi.tracks):
        hand = "L" if track_index == 2 else None
        open_notes: dict[int, tuple[int, int]] = {}
        pedal_start: int | None = None
        tick = 0
        for message in track:
            tick += message.time
            if message.type == "note_on" and message.velocity > 0:
                open_notes[message.note] = (tick, message.velocity)
            elif message.type in ("note_off", "note_on") and message.note in open_notes:
                start_tick, velocity = open_notes.pop(message.note)
                notes.append({
                    "pitch": message.note,
                    "start": ticks_to_seconds(start_tick),
                    "end": ticks_to_seconds(tick),
                    "velocity": velocity,
                    "hand": hand,
                })
            elif message.type == "control_change" and message.control == SUSTAIN_CONTROLLER:
                if message.value >= 64 and pedal_start is None:
                    pedal_start = tick
                elif message.value < 64 and pedal_start is not None:
                    pedal.append({"start": ticks_to_seconds(pedal_start), "end": ticks_to_seconds(tick)})
                    pedal_start = None
    return sort_notes(notes), sorted(pedal, key=lambda span: span["start"])


def _source_stem(notes_path: Path) -> str:
    name = Path(notes_path).name
    return name[: -len(".notes.json")] if name.endswith(".notes.json") else Path(name).stem


def hands_file_for(notes_path: Path) -> Path:
    """`<fuente>.notes.json` -> `<fuente>.hands.json`, en la misma carpeta."""
    return Path(notes_path).with_name(f"{_source_stem(notes_path)}.hands.json")


def midi_file_for(notes_path: Path) -> Path:
    return Path(notes_path).with_name(f"{_source_stem(notes_path)}.mid")


def read_hand_overrides(path: Path) -> HandOverrideSet:
    """Las correcciones guardadas; vacías si el archivo no existe. Un archivo ilegible es un CodedError."""
    path = Path(path)
    if not path.is_file():
        return HandOverrideSet()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != 1:
            raise CodedError("hands-version-unsupported", path=str(path), version=str(payload.get("version")))
        return HandOverrideSet([
            HandOverride(int(entry["pitch"]), float(entry["start"]), entry["hand"]) for entry in payload["overrides"]
        ])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise CodedError("hands-unreadable", str(error), path=str(path)) from error


def write_hand_overrides(path: Path, overrides: HandOverrideSet) -> None:
    """Guarda las correcciones; sin ninguna, borra el archivo."""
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
    """Guarda las correcciones y reescribe el .mid de la fuente con las manos corregidas (pista 2 = izquierda).

    `notes` ya trae las manos finales. Pasar una nota de mano no cambia el sonido, así que el .mid conserva su
    fecha de modificación: si no, el audio ya renderizado (que depende de esa fecha) se volvería a generar."""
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
        print("Uso: python -m piano_lab.notes_io notes-to-midi <notes.json> <salida.mid>", file=sys.stderr)
        return 2
    convert_notes_file_to_midi(Path(arguments[1]), Path(arguments[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
