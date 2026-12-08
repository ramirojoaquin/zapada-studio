"""Mide la transcripción por pista de la app (TRN-02, TRN-03) contra sets públicos con notas anotadas a mano.

Cada pista pasa por lo mismo que en `zapada-studio transcribe-track`: el motor de su ficha según la tabla de la app
(`track_notes.transcription_engine`: SwiftF0, Basic Pitch o YourMT3), por scripts/bench-pitch-worker.py, que usa las
funciones de cada motor, y después, en este proceso, las reglas de zapada.transcription.track_transcription (notas desde los
eventos, rango de la ficha y una sola voz en los monofónicos). La ficha es la que elegiría el usuario: la del
instrumento grabado o, si hay varias candidatas (voz, saxo), la que cubre más notas de la anotación.

Métricas de mir_eval (tolerancia de inicio 50 ms, altura 50 cents), promedio por pista:
- inicio: F1 de inicios de nota sin mirar la altura;
- nota: F1 de inicio más altura (la medida de TRN-02);
- nota con final: F1 de inicio, altura y final (20 % del largo o 50 ms).
En la guitarra mide además la cuerda y el traste que elige el visor Tablatura (VIS-11, `build_tab_notes`) sobre las
notas anotadas, contra la cuerda en la que se tocaron (Guitar-TECHS anota cada cuerda en su canal MIDI).

Los motores de CPU (SwiftF0 y Basic Pitch) corren en `--jobs` procesos con 1 hilo cada uno; Transkun (solo para comparar
en la guitarra) y YourMT3 (las cuerdas frotadas) en 1 solo proceso en la GPU, que toma el candado de `--gpu-lock` con
`flock` si se lo da. Cada proceso carga su
modelo una sola vez. Para comparar (no cambia la app): `--engine basic-pitch`, `swift-f0` (solo monofónicos) o
`transkun` (solo guitarra) o `yourmt3` (solo cuerdas frotadas) pasan todas las pistas por ese motor.

Uso: PYTHONPATH=src .venv/bin/python scripts/bench-transcription.py <carpeta-de-sets> <salida.json>
     [--jobs N] [--limit N] [--datasets urmp,vocadito,...] [--match texto] [--engine app|...] [--gpu-lock archivo]
Los sets van en <carpeta-de-sets>/<set>/ como los deja la descarga (docs/app.md, "Calidad de la transcripción").
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import mido
import mir_eval
import numpy as np

from zapada.instruments.catalog import load_catalog
from zapada.instruments.fretted import candidate_positions
from zapada.instruments.model import Instrument
from zapada.runtime.device import physical_core_count
from zapada.transcription.note_choices import reduce_to_one_voice
from zapada.transcription.track_notes import (
    BASIC_PITCH,
    ENGINE_RESOURCES,
    MONOPHONIC,
    SWIFT_F0,
    TRANSKUN,
    YOURMT3,
    transcription_engine,
    transcription_mode,
)
from zapada.transcription.track_transcription import events_to_notes, filter_range
from zapada.works.pipeline import Resource

REPOSITORY = Path(__file__).resolve().parents[1]
APP_ENGINES = "app"
ENGINE_PYTHONS = {BASIC_PITCH: REPOSITORY / "engines" / "pitch" / ".venv" / "bin" / "python",
                  SWIFT_F0: REPOSITORY / "engines" / "pitch" / ".venv" / "bin" / "python",
                  TRANSKUN: REPOSITORY / "engines" / "transkun" / ".venv" / "bin" / "python",
                  YOURMT3: REPOSITORY / "engines" / "yourmt3" / ".venv" / "bin" / "python"}
# La carpeta de cada motor, que va en el PYTHONPATH de su proceso (sus módulos se llaman igual: transcribe_events).
ENGINE_DIRECTORIES = {BASIC_PITCH: "pitch", SWIFT_F0: "pitch", TRANSKUN: "transkun", YOURMT3: "yourmt3"}
WORKER = REPOSITORY / "scripts" / "bench-pitch-worker.py"
FAMILY_NAMES = {"bass": "Bajo", "voice": "Voz", "woodwind": "Maderas", "brass": "Metales", "harmonica": "Armónica",
                "bowed": "Cuerdas frotadas", "guitar": "Guitarra"}


@dataclass
class Reference:
    """Notas anotadas: intervalos (inicio, final) en segundos, altura MIDI (puede tener decimales) y, en la guitarra,
    la cuerda (índice en la afinación de la ficha, 0 la más grave; -1 sin dato)."""

    intervals: np.ndarray
    pitches: np.ndarray
    strings: np.ndarray | None = None


@dataclass
class Track:
    key: str
    dataset: str
    family: str
    instrument: str
    candidates: tuple[str, ...]
    audio: Path
    load_reference: Callable[[], Reference]
    category: str = ""


@dataclass
class TrackResult:
    track: Track
    instrument_id: str
    engine: str
    audio_seconds: float
    engine_seconds: float
    scores: dict[str, float]
    raw_scores: dict[str, float]
    tab: dict[str, int] = field(default_factory=dict)


def hz_to_midi(hz: np.ndarray) -> np.ndarray:
    return 69.0 + 12.0 * np.log2(np.asarray(hz, dtype=np.float64) / 440.0)


def midi_to_hz(midi: np.ndarray) -> np.ndarray:
    return 440.0 * 2.0 ** ((np.asarray(midi, dtype=np.float64) - 69.0) / 12.0)


def reference_from_rows(rows: list[tuple[float, float, float]], strings: list[int] | None = None) -> Reference:
    """Filas (inicio, final, altura MIDI) a una referencia ordenada por inicio, sin notas de largo cero."""
    if not rows:
        return Reference(np.zeros((0, 2)), np.zeros(0), None if strings is None else np.zeros(0, dtype=int))
    table = np.asarray(rows, dtype=np.float64)
    keep = table[:, 1] > table[:, 0]
    order = np.argsort(table[keep, 0], kind="stable")
    kept_strings = None if strings is None else np.asarray(strings, dtype=int)[keep][order]
    return Reference(table[keep][order][:, :2], table[keep][order][:, 2], kept_strings)


# --- URMP: pistas separadas de cámara (cuerdas frotadas, maderas y metales) ---

URMP_INSTRUMENTS = {
    "vn": ("bowed", "Violín", ("violin",)),
    "va": ("bowed", "Viola", ("viola",)),
    "vc": ("bowed", "Violonchelo", ("cello",)),
    "db": ("bowed", "Contrabajo", ("double-bass",)),
    "fl": ("woodwind", "Flauta", ("flute",)),
    "ob": ("woodwind", "Oboe", ("oboe",)),
    "cl": ("woodwind", "Clarinete", ("clarinet-bb",)),
    "bn": ("woodwind", "Fagot", ("bassoon",)),
    "sax": ("woodwind", "Saxo", ("soprano-sax", "alto-sax", "tenor-sax", "baritone-sax")),
    "tpt": ("brass", "Trompeta", ("trumpet-bb", "trumpet-c")),
    "hn": ("brass", "Corno", ("french-horn",)),
    "tbn": ("brass", "Trombón", ("trombone-tenor", "bass-trombone")),
    "tba": ("brass", "Tuba", ("tuba",)),
}


def read_onset_hz_duration(path: Path, separator: str | None = None) -> Reference:
    """Notas en filas inicio (s), altura (Hz) y duración (s): URMP (tabuladores) y vocadito (comas)."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        values = line.split(separator)
        if len(values) == 3:
            onset, hz, duration = map(float, values)
            rows.append((onset, onset + duration, float(hz_to_midi(hz))))
    return reference_from_rows(rows)


def find_urmp(root: Path) -> Iterator[Track]:
    for audio in sorted(root.glob("*/AuSep_*.wav")):
        match = re.fullmatch(r"AuSep_(\d+)_([a-z]+)_(.+)\.wav", audio.name)
        if match is None or match.group(2) not in URMP_INSTRUMENTS:
            continue
        family, label, candidates = URMP_INSTRUMENTS[match.group(2)]
        notes = audio.with_name(f"Notes_{match.group(1)}_{match.group(2)}_{match.group(3)}.txt")
        yield Track(f"urmp/{audio.parent.name}/{match.group(1)}", "urmp", family, label, candidates, audio,
                    lambda notes=notes: read_onset_hz_duration(notes))


# --- Guitar-TECHS: guitarra eléctrica con una pista MIDI por cuerda (pastilla Fishman Triple Play) ---

# Nombre de la pista MIDI a índice de cuerda en la afinación de la ficha `guitar` (0 la sexta, Mi grave).
GUITAR_TECHS_STRINGS = {"E": 0, "A": 1, "D": 2, "G": 3, "B": 4, "e": 5}
# Las 2 señales de audio de cada toma: micrófono frente al amplificador y la línea directa.
GUITAR_TECHS_SIGNALS = ("micamp", "directinput")


def read_string_midi(path: Path) -> Reference:
    """Las notas de cada pista por cuerda. Cada archivo tiene un solo tempo (comprobado en los 5 tipos de toma)."""
    midi = mido.MidiFile(str(path))
    tempo = next((message.tempo for track in midi.tracks for message in track if message.type == "set_tempo"),
                 500000)
    rows, strings = [], []
    for track in midi.tracks:
        string = GUITAR_TECHS_STRINGS.get(track.name)
        if string is None:
            continue
        tick, sounding = 0, defaultdict(list)
        for message in track:
            tick += message.time
            if message.type not in ("note_on", "note_off"):
                continue
            seconds = mido.tick2second(tick, midi.ticks_per_beat, tempo)
            if message.type == "note_on" and message.velocity > 0:
                sounding[message.note].append(seconds)
            elif sounding[message.note]:
                rows.append((sounding[message.note].pop(0), seconds, float(message.note)))
                strings.append(string)
    return reference_from_rows(rows, strings)


def find_guitar_techs(root: Path) -> Iterator[Track]:
    for midi_path in sorted(root.glob("extracted/*/midi/midi_*.mid")):
        take = midi_path.parents[1].name  # P1_scales, P3_music...
        name = midi_path.stem.removeprefix("midi_")
        for signal in GUITAR_TECHS_SIGNALS:
            audio = midi_path.parents[1] / "audio" / signal / f"{signal}_{name}.wav"
            if audio.is_file():
                yield Track(f"guitar-techs/{take}/{name}/{signal}", "guitar-techs", "guitar", "Guitarra eléctrica",
                            ("guitar",), audio, lambda midi_path=midi_path: read_string_midi(midi_path),
                            category=f"{take.split('_', 1)[1]} {signal}")


# --- vocadito: voz sola, 2 anotadores (se mide contra el 1; el 2 contra el 1 da el techo humano) ---

VOICE_CANDIDATES = ("soprano", "mezzo-soprano", "contralto", "tenor", "baritone", "bass")


def vocadito_notes(root: Path, number: str, annotator: int) -> Path:
    return root / "Annotations" / "Notes" / f"vocadito_{number}_notesA{annotator}.csv"


def find_vocadito(root: Path) -> Iterator[Track]:
    for audio in sorted(root.glob("Audio/vocadito_*.wav"), key=lambda path: int(path.stem.split("_")[1])):
        number = audio.stem.split("_")[1]
        notes = vocadito_notes(root, number, 1)
        yield Track(f"vocadito/{number}", "vocadito", "voice", "Voz", VOICE_CANDIDATES, audio,
                    lambda notes=notes: read_onset_hz_duration(notes, ","))


def measure_annotator_agreement(root: Path) -> dict[str, float]:
    """El anotador 2 de vocadito medido contra el 1, con las mismas métricas: lo mejor que puede esperarse."""
    scores = []
    for track in find_vocadito(root):
        first = track.load_reference()
        second = read_onset_hz_duration(vocadito_notes(root, track.key.split("/")[1], 2), ",")
        notes = [{"start": start, "end": end, "pitch": pitch}
                 for (start, end), pitch in zip(second.intervals, second.pitches, strict=True)]
        scores.append(score_notes(first, notes))
    return {metric: round(float(np.mean([score[metric] for score in scores])), 3)
            for metric in ("onset_f1", "note_f1", "note_offset_f1")}


# --- IDMT-SMT-Bass-Single-Track: bajo eléctrico de 4 cuerdas con cuerda y traste anotados ---

def read_idmt_bass_notes(path: Path) -> Reference:
    """misc/notes_csv/*_note_parameters.csv: inicio, final, altura MIDI, cuerda (1 la más grave), traste y estilo."""
    rows, strings = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        values = line.split(",")
        if len(values) >= 5:
            rows.append((float(values[0]), float(values[1]), float(values[2])))
            strings.append(int(values[3]) - 1)
    return reference_from_rows(rows, strings)


def find_idmt_bass(root: Path) -> Iterator[Track]:
    for audio in sorted(root.glob("audio/*.wav")):
        notes = root / "misc" / "notes_csv" / f"{audio.stem}_note_parameters.csv"
        yield Track(f"idmt-bass/{audio.stem}", "idmt-smt-bass-single-track", "bass", "Bajo eléctrico",
                    ("bass-4-string",), audio, lambda notes=notes: read_idmt_bass_notes(notes))


DATASET_FINDERS: dict[str, Callable[[Path], Iterator[Track]]] = {
    "urmp": find_urmp,
    "vocadito": find_vocadito,
    "idmt-smt-bass-single-track": find_idmt_bass,
    "guitar-techs": find_guitar_techs,
}


# --- Lo que hace la app con los eventos del motor ---

def choose_instrument(track: Track, reference: Reference, catalog) -> Instrument:
    """La candidata que cubre más notas de la anotación (en empate, la primera)."""
    def covered(instrument: Instrument) -> int:
        pitches = np.round(reference.pitches)
        return int(np.sum((pitches >= instrument.range_low) & (pitches <= instrument.range_high)))
    instruments = [catalog.get(candidate) for candidate in track.candidates]
    return max(instruments, key=covered)


def apply_app_rules(events: list[dict], instrument: Instrument) -> list[dict]:
    """Lo mismo que zapada.transcription.track_transcription.transcribe_track hace con los eventos de una pista con altura."""
    notes, _ = filter_range(events_to_notes(events), instrument.range_low, instrument.range_high)
    return reduce_to_one_voice(notes) if transcription_mode(instrument) == MONOPHONIC else notes


def score_notes(reference: Reference, notes: list[dict]) -> dict[str, float]:
    if notes:
        intervals = np.asarray([[note["start"], note["end"]] for note in notes], dtype=np.float64)
        pitches = np.asarray([note["pitch"] for note in notes], dtype=np.float64)
    else:
        intervals, pitches = np.zeros((0, 2)), np.zeros(0)
    reference_hz, estimate_hz = midi_to_hz(reference.pitches), midi_to_hz(pitches)
    with warnings.catch_warnings():
        # mir_eval avisa cuando la estimación viene vacía; el puntaje 0 es el correcto.
        warnings.simplefilter("ignore")
        _, _, onset_f1 = mir_eval.transcription.onset_precision_recall_f1(reference.intervals, intervals)
        precision, recall, note_f1, _ = mir_eval.transcription.precision_recall_f1_overlap(
            reference.intervals, reference_hz, intervals, estimate_hz, offset_ratio=None)
        _, _, offset_f1, _ = mir_eval.transcription.precision_recall_f1_overlap(
            reference.intervals, reference_hz, intervals, estimate_hz)
    return {"onset_f1": onset_f1, "note_precision": precision, "note_recall": recall, "note_f1": note_f1,
            "note_offset_f1": offset_f1, "reference_notes": len(reference.pitches), "estimated_notes": len(notes)}


# --- Cuerda y traste (VIS-11) contra la cuerda anotada ---

def score_tablature(reference: Reference, instrument: Instrument) -> dict[str, int]:
    """Cuántas notas anotadas pone `build_tab_notes` en la cuerda en que se tocaron, y lo mismo con la regla ingenua
    del traste más bajo, para dar contexto. Solo cuentan las notas cuya cuerda anotada da un traste posible en la
    ficha (la pastilla a veces marca una nota más grave que la cuerda al aire: un error de seguimiento)."""
    # Importan Qt: solo cuando hay guitarra.
    from zapada.app.viewers.strings.string_viewer_controls import position_zone
    from zapada.app.viewers.strings.tablature import build_tab_notes, instrument_neck

    tuning = instrument.strings
    all_pitches = np.round(reference.pitches).astype(int)
    frets = all_pitches - np.asarray(tuning)[np.maximum(reference.strings, 0)]
    is_valid = (reference.strings >= 0) & (frets >= 0) & (frets <= instrument.frets)
    starts = reference.intervals[is_valid, 0]
    ends = reference.intervals[is_valid, 1]
    pitches = all_pitches[is_valid]
    strings = reference.strings[is_valid]
    automatic = place_strings(build_tab_notes(starts, ends, pitches, instrument), tuning)
    fretted = frets[is_valid][frets[is_valid] > 0]
    # La Posición que elegiría el usuario: la zona de 4 trastes (dedo 1 a 4) con más notas pisadas de la toma.
    best_position = max(range(1, instrument.frets - 2),
                        key=lambda position: int(np.sum((fretted >= position) & (fretted <= position + 3))))
    neck = instrument_neck(instrument, zone=position_zone(best_position))
    with_zone = place_strings(build_tab_notes(starts, ends, pitches, instrument, neck=neck), tuning)
    counts = {"tab_notes": len(pitches), "tab_compared": 0, "tab_right": 0, "tab_zone_right": 0,
              "tab_lowest_fret_right": 0}
    for start, pitch, string in zip(starts, pitches, strings, strict=True):
        key = (round(float(start), 4), int(pitch))
        if key not in automatic or key not in with_zone:
            continue
        counts["tab_compared"] += 1
        counts["tab_right"] += int(automatic[key] == string)
        counts["tab_zone_right"] += int(with_zone[key] == string)
        positions = candidate_positions(int(pitch), tuning, instrument.frets)
        lowest = min(positions, key=lambda position: (position.fret, -position.string))
        counts["tab_lowest_fret_right"] += int(lowest.string == string)
    return counts


def place_strings(tab, tuning: tuple[int, ...]) -> dict[tuple[float, int], int]:
    """(inicio, altura) de cada nota puesta en el mástil a su cuerda."""
    return {(round(float(start), 4), int(tuning[string]) + int(fret)): int(string)
            for start, string, fret in zip(tab.starts, tab.strings, tab.frets, strict=True)}


# --- Motor en procesos paralelos ---

@dataclass
class Prepared:
    """Una pista lista para el motor: su referencia, la ficha elegida y el motor que la transcribe."""

    track: Track
    reference: Reference
    instrument: Instrument
    engine: str = ""


def prepare(tracks: list[Track]) -> list[Prepared]:
    catalog = load_catalog()
    prepared = []
    for track in tracks:
        reference = track.load_reference()
        if len(reference.pitches):
            prepared.append(Prepared(track, reference, choose_instrument(track, reference, catalog)))
    return prepared


def run_engine(prepared: list[Prepared], jobs: int, engine: str, gpu_lock: Path | None) -> dict[str, dict]:
    """Los eventos del motor de cada pista, con `jobs` procesos de 1 hilo que cargan el modelo una vez cada uno; un
    motor de GPU corre en 1 proceso, dentro de `flock` con `gpu_lock` si se lo da."""
    pending: queue.Queue[Prepared] = queue.Queue()
    for item in sorted(prepared, key=lambda item: -item.track.audio.stat().st_size):
        pending.put(item)
    answers: dict[str, dict] = {}
    lock = threading.Lock()
    environment = {**os.environ, "PYTHONWARNINGS": "ignore", "PYTHONPATH": os.pathsep.join(
        (str(REPOSITORY / "src"), str(REPOSITORY / "engines" / ENGINE_DIRECTORIES[engine])))}
    errors: list[str] = []

    is_gpu = ENGINE_RESOURCES.get(engine) == Resource.GPU
    command = [str(ENGINE_PYTHONS[engine]), str(WORKER), "--engine", engine, "--threads", "1"]
    if is_gpu and gpu_lock is not None:
        command = ["flock", str(gpu_lock), *command]

    def serve() -> None:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              env=environment) as worker:
            while not errors:
                try:
                    item = pending.get_nowait()
                except queue.Empty:
                    break
                request = {"key": item.track.key, "audio": str(item.track.audio),
                           "low": item.instrument.range_low, "high": item.instrument.range_high}
                worker.stdin.write(json.dumps(request) + "\n")
                worker.stdin.flush()
                line = worker.stdout.readline()
                if not line:
                    errors.append(f"{item.track.key}: el proceso del motor terminó (código {worker.poll()})")
                    break
                with lock:
                    answers[item.track.key] = json.loads(line)
                    done = len(answers)
                if done % 50 == 0:
                    print(f"motor: {done} de {len(prepared)} pistas", file=sys.stderr, flush=True)
            worker.stdin.close()

    workers = 1 if is_gpu else max(1, min(jobs, len(prepared)))
    threads = [threading.Thread(target=serve) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise RuntimeError("; ".join(errors))
    return answers


def evaluate(prepared: list[Prepared], answers: dict[str, dict]) -> list[TrackResult]:
    results = []
    for item in prepared:
        answer = answers[item.track.key]
        notes = apply_app_rules(answer["events"], item.instrument)
        result = TrackResult(item.track, item.instrument.id, item.engine, answer["audio_seconds"], answer["seconds"],
                             score_notes(item.reference, notes),
                             score_notes(item.reference, events_to_notes(answer["events"])))
        if item.reference.strings is not None and item.instrument.strings:
            result.tab = score_tablature(item.reference, item.instrument)
        results.append(result)
    return results


# --- Resumen ---

def summarize(results: list[TrackResult], group: Callable[[TrackResult], tuple]) -> list[dict]:
    """Promedios por grupo; `engines` dice qué motores transcribieron las pistas del grupo."""
    groups: dict[tuple, list[TrackResult]] = defaultdict(list)
    for result in results:
        groups[group(result)].append(result)
    rows = []
    for name, members in sorted(groups.items()):
        audio_minutes = sum(member.audio_seconds for member in members) / 60
        row = {"group": list(name), "engines": sorted({member.engine for member in members}),
               "tracks": len(members), "audio_minutes": round(audio_minutes, 1),
               "reference_notes": sum(member.scores["reference_notes"] for member in members),
               "engine_seconds_per_minute": round(sum(member.engine_seconds for member in members) / audio_minutes, 2)}
        for metric in ("onset_f1", "note_precision", "note_recall", "note_f1", "note_offset_f1"):
            row[metric] = round(float(np.mean([member.scores[metric] for member in members])), 3)
        row["raw_note_f1"] = round(float(np.mean([member.raw_scores["note_f1"] for member in members])), 3)
        if any(member.tab for member in members):
            for metric in ("tab_notes", "tab_compared", "tab_right", "tab_zone_right", "tab_lowest_fret_right"):
                row[metric] = sum(member.tab.get(metric, 0) for member in members)
        rows.append(row)
    return rows


def build_report(results: list[TrackResult], runs: list[dict]) -> dict:
    return {
        "runs": runs,
        "families": summarize(results, lambda result: (result.track.family, result.track.dataset)),
        "instruments": summarize(results, lambda result: (result.track.family, result.track.instrument,
                                                          result.track.dataset)),
        "categories": summarize(results, lambda result: (result.track.dataset, result.track.category)),
        "tracks": [{"key": result.track.key, "category": result.track.category, "instrument_id": result.instrument_id,
                    "engine": result.engine,
                    "audio_seconds": round(result.audio_seconds, 2), "engine_seconds": round(result.engine_seconds, 2),
                    **{name: round(value, 4) for name, value in result.scores.items()},
                    "raw_note_f1": round(result.raw_scores["note_f1"], 4), **result.tab} for result in results],
    }


def choose_engines(prepared: list[Prepared], engine: str) -> list[Prepared]:
    """El motor de cada pista: el de la app según su ficha o, para comparar, uno solo (con las pistas que admite)."""
    if engine == APP_ENGINES:
        return [Prepared(item.track, item.reference, item.instrument, transcription_engine(item.instrument))
                for item in prepared]
    if engine == SWIFT_F0:
        prepared = [item for item in prepared if transcription_mode(item.instrument) == MONOPHONIC]
    elif engine == TRANSKUN:
        prepared = [item for item in prepared if item.track.family == "guitar"]
    elif engine == YOURMT3:
        prepared = [item for item in prepared if item.track.family == "bowed"]
    return [Prepared(item.track, item.reference, item.instrument, engine) for item in prepared]


def run_engines(prepared: list[Prepared], jobs: int, gpu_lock: Path | None) -> tuple[dict[str, dict], list[dict]]:
    """Corre cada motor sobre sus pistas, uno después del otro, y mide cada corrida."""
    answers: dict[str, dict] = {}
    runs = []
    for engine in sorted({item.engine for item in prepared}):
        group = [item for item in prepared if item.engine == engine]
        workers = 1 if ENGINE_RESOURCES.get(engine) == Resource.GPU else jobs
        print(f"{len(group)} pistas, {workers} procesos de {engine}", file=sys.stderr, flush=True)
        started, cpu_before = time.monotonic(), os.times()
        found = run_engine(group, jobs, engine, gpu_lock)
        wall_seconds, cpu_after = time.monotonic() - started, os.times()
        cpu_seconds = (cpu_after.children_user - cpu_before.children_user
                       + cpu_after.children_system - cpu_before.children_system)
        audio_minutes = sum(answer["audio_seconds"] for answer in found.values()) / 60
        runs.append({"engine": engine, "tracks": len(group), "audio_minutes": round(audio_minutes, 1),
                     "jobs": workers, "wall_seconds": round(wall_seconds, 1), "cpu_seconds": round(cpu_seconds, 1),
                     "busy_cores": round(cpu_seconds / wall_seconds, 1),
                     "wall_seconds_per_audio_minute": round(wall_seconds / audio_minutes, 3),
                     "engine_seconds_per_audio_minute": round(
                         sum(answer["seconds"] for answer in found.values()) / audio_minutes, 3),
                     "peak_rss_mb_per_worker": round(max(answer["peak_rss_mb"] for answer in found.values())),
                     "model_load_seconds": round(max(answer["load_seconds"] for answer in found.values()), 3)})
        print(json.dumps(runs[-1], ensure_ascii=False), file=sys.stderr, flush=True)
        answers.update(found)
    return answers, runs


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench-transcription", description=__doc__.splitlines()[0])
    parser.add_argument("datasets_dir", type=Path, help="carpeta con un directorio por set")
    parser.add_argument("output", type=Path, help="JSON con el resultado por pista y los resúmenes")
    parser.add_argument("--jobs", type=int, default=physical_core_count(),
                        help="procesos de los motores de CPU, 1 hilo cada uno (por omisión, los núcleos físicos: los "
                             "hilos SMT no suman, medido en docs/app.md)")
    parser.add_argument("--datasets", default=",".join(DATASET_FINDERS), help="sets a medir, separados por coma")
    parser.add_argument("--limit", type=int, default=0, help="como mucho tantas pistas por set (0: todas)")
    parser.add_argument("--match", default="", help="solo las pistas cuya clave contiene este texto")
    parser.add_argument("--engine", choices=(APP_ENGINES, BASIC_PITCH, SWIFT_F0, TRANSKUN, YOURMT3), default=APP_ENGINES,
                        help="app: el motor de cada ficha, como en la app; los otros pasan todo por un solo motor")
    parser.add_argument("--gpu-lock", type=Path, help="candado de la GPU que toma el proceso de Transkun con flock")
    options = parser.parse_args(arguments)
    tracks: list[Track] = []
    for name in options.datasets.split(","):
        found = list(DATASET_FINDERS[name](options.datasets_dir / name))
        found = [track for track in found if options.match in track.key]
        tracks += found[:options.limit] if options.limit else found
    prepared = choose_engines(prepare(tracks), options.engine)
    answers, runs = run_engines(prepared, options.jobs, options.gpu_lock)
    results = evaluate(prepared, answers)
    report = build_report(results, runs)
    if "vocadito" in options.datasets.split(","):
        report["vocadito_annotator_agreement"] = measure_annotator_agreement(options.datasets_dir / "vocadito")
    options.output.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for row in report["families"]:
        print(f"{FAMILY_NAMES.get(row['group'][0], row['group'][0])} ({row['group'][1]}, {', '.join(row['engines'])}): "
              f"{row['tracks']} pistas, {row['audio_minutes']} min, inicio {row['onset_f1']}, nota {row['note_f1']}, "
              f"con final {row['note_offset_f1']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
