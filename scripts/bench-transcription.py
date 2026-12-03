"""Mide la transcripción por pista de la app (TRN-02, TRN-03) contra sets públicos con notas anotadas a mano.

Cada pista pasa por lo mismo que en `./run.sh transcribe-track`: el motor de engines/pitch (Basic Pitch en ONNX, por
scripts/bench-pitch-worker.py, que usa las funciones del motor) y después, en este proceso, las reglas de
zapada.track_transcription (notas desde los eventos, rango de la ficha y una sola voz en los monofónicos). La ficha
es la que elegiría el usuario: la del instrumento grabado o, si hay varias candidatas (voz, saxo), la que cubre más
notas de la anotación.

Métricas de mir_eval (tolerancia de inicio 50 ms, altura 50 cents), promedio por pista:
- inicio: F1 de inicios de nota sin mirar la altura;
- nota: F1 de inicio más altura (la medida de TRN-02);
- nota con final: F1 de inicio, altura y final (20 % del largo o 50 ms).
En la guitarra mide además la cuerda y el traste que elige el visor Tablatura (VIS-11, `build_tab_notes`) sobre las
notas anotadas, contra la cuerda en la que se tocaron (Guitar-TECHS anota cada cuerda en su canal MIDI).

Corre sin GPU: `--jobs` procesos del motor con 1 hilo cada uno, cada uno con el modelo cargado una sola vez.

Uso: PYTHONPATH=src .venv/bin/python scripts/bench-transcription.py <carpeta-de-sets> <salida.json>
     [--jobs N] [--limit N] [--datasets urmp,vocadito,...]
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
from zapada.track_notes import MONOPHONIC, transcription_mode
from zapada.track_transcription import events_to_notes, filter_range, reduce_to_one_voice

REPOSITORY = Path(__file__).resolve().parents[1]
PITCH_PYTHON = REPOSITORY / "engines" / "pitch" / ".venv" / "bin" / "python"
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


def read_urmp_notes(path: Path) -> Reference:
    """Notes_*.txt de URMP: inicio (s), altura (Hz) y duración (s) separados por tabuladores."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        values = line.split()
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
                    lambda notes=notes: read_urmp_notes(notes))


DATASET_FINDERS: dict[str, Callable[[Path], Iterator[Track]]] = {
    "urmp": find_urmp,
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
    """Lo mismo que zapada.track_transcription.transcribe_track hace con los eventos de una pista con altura."""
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
    """Cuántas notas anotadas (con cuerda) pone `build_tab_notes` en la cuerda en que se tocaron, y lo mismo con la
    regla ingenua del traste más bajo, para dar contexto."""
    from zapada.app.tablature import build_tab_notes  # importa Qt: solo cuando hay guitarra

    has_string = reference.strings >= 0
    starts = reference.intervals[has_string, 0]
    ends = reference.intervals[has_string, 1]
    pitches = np.round(reference.pitches[has_string]).astype(int)
    strings = reference.strings[has_string]
    tab = build_tab_notes(starts, ends, pitches, instrument)
    tuning = instrument.strings
    placed = {}
    for start, string, fret in zip(tab.starts, tab.strings, tab.frets):
        placed[(round(float(start), 4), int(tuning[string]) + int(fret))] = int(string)
    right, lowest_right, compared = 0, 0, 0
    for start, pitch, string in zip(starts, pitches, strings):
        chosen = placed.get((round(float(start), 4), int(pitch)))
        if chosen is None:
            continue
        compared += 1
        right += int(chosen == string)
        positions = candidate_positions(int(pitch), tuning, instrument.frets)
        lowest = min(positions, key=lambda position: (position.fret, -position.string))
        lowest_right += int(lowest.string == string)
    return {"tab_notes": int(len(pitches)), "tab_compared": compared, "tab_right": right,
            "tab_lowest_fret_right": lowest_right}



# --- Motor en procesos paralelos ---

@dataclass
class Prepared:
    """Una pista lista para el motor: su referencia y la ficha elegida."""

    track: Track
    reference: Reference
    instrument: Instrument


def prepare(tracks: list[Track]) -> list[Prepared]:
    catalog = load_catalog()
    prepared = []
    for track in tracks:
        reference = track.load_reference()
        if len(reference.pitches):
            prepared.append(Prepared(track, reference, choose_instrument(track, reference, catalog)))
    return prepared


def run_engine(prepared: list[Prepared], jobs: int, engine: str, python: Path) -> dict[str, dict]:
    """Los eventos del motor de cada pista, con `jobs` procesos de 1 hilo que cargan el modelo una vez cada uno."""
    pending: queue.Queue[Prepared] = queue.Queue()
    for item in sorted(prepared, key=lambda item: -item.track.audio.stat().st_size):
        pending.put(item)
    answers: dict[str, dict] = {}
    lock = threading.Lock()
    environment = {**os.environ, "PYTHONWARNINGS": "ignore", "PYTHONPATH": os.pathsep.join(
        (str(REPOSITORY / "src"), str(REPOSITORY / "engines" / "pitch")))}
    errors: list[str] = []

    def serve() -> None:
        command = [str(python), str(WORKER), "--engine", engine, "--threads", "1"]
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

    threads = [threading.Thread(target=serve) for _ in range(max(1, min(jobs, len(prepared))))]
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
        result = TrackResult(item.track, item.instrument.id, answer["audio_seconds"], answer["seconds"],
                             score_notes(item.reference, notes),
                             score_notes(item.reference, events_to_notes(answer["events"])))
        if item.reference.strings is not None and item.instrument.strings:
            result.tab = score_tablature(item.reference, item.instrument)
        results.append(result)
    return results


# --- Resumen ---

def summarize(results: list[TrackResult], group: Callable[[TrackResult], tuple]) -> list[dict]:
    groups: dict[tuple, list[TrackResult]] = defaultdict(list)
    for result in results:
        groups[group(result)].append(result)
    rows = []
    for name, members in sorted(groups.items()):
        audio_minutes = sum(member.audio_seconds for member in members) / 60
        row = {"group": list(name), "tracks": len(members), "audio_minutes": round(audio_minutes, 1),
               "reference_notes": sum(member.scores["reference_notes"] for member in members),
               "engine_seconds_per_minute": round(sum(member.engine_seconds for member in members) / audio_minutes, 2)}
        for metric in ("onset_f1", "note_precision", "note_recall", "note_f1", "note_offset_f1"):
            row[metric] = round(float(np.mean([member.scores[metric] for member in members])), 3)
        row["raw_note_f1"] = round(float(np.mean([member.raw_scores["note_f1"] for member in members])), 3)
        if any(member.tab for member in members):
            for metric in ("tab_notes", "tab_compared", "tab_right", "tab_lowest_fret_right"):
                row[metric] = sum(member.tab.get(metric, 0) for member in members)
        rows.append(row)
    return rows


def build_report(results: list[TrackResult], run: dict) -> dict:
    return {
        "run": run,
        "families": summarize(results, lambda result: (result.track.family, result.track.dataset)),
        "instruments": summarize(results, lambda result: (result.track.family, result.track.instrument,
                                                          result.track.dataset)),
        "categories": summarize(results, lambda result: (result.track.dataset, result.track.category)),
        "tracks": [{"key": result.track.key, "category": result.track.category, "instrument_id": result.instrument_id,
                    "audio_seconds": round(result.audio_seconds, 2), "engine_seconds": round(result.engine_seconds, 2),
                    **{name: round(value, 4) for name, value in result.scores.items()},
                    "raw_note_f1": round(result.raw_scores["note_f1"], 4), **result.tab} for result in results],
    }


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench-transcription", description=__doc__.splitlines()[0])
    parser.add_argument("datasets_dir", type=Path, help="carpeta con un directorio por set")
    parser.add_argument("output", type=Path, help="JSON con el resultado por pista y los resúmenes")
    parser.add_argument("--jobs", type=int, default=12, help="procesos del motor (1 hilo cada uno)")
    parser.add_argument("--datasets", default=",".join(DATASET_FINDERS), help="sets a medir, separados por coma")
    parser.add_argument("--limit", type=int, default=0, help="como mucho tantas pistas por set (0: todas)")
    parser.add_argument("--engine", choices=("basic-pitch", "swift-f0"), default="basic-pitch",
                        help="basic-pitch es el de la app; swift-f0 solo compara, y solo en monofónicos")
    parser.add_argument("--engine-python", type=Path, default=PITCH_PYTHON,
                        help="Python del entorno del motor (para swift-f0, uno con swift-f0, soundfile y soxr)")
    options = parser.parse_args(arguments)
    tracks: list[Track] = []
    for name in options.datasets.split(","):
        found = list(DATASET_FINDERS[name](options.datasets_dir / name))
        tracks += found[:options.limit] if options.limit else found
    prepared = prepare(tracks)
    if options.engine != "basic-pitch":
        prepared = [item for item in prepared if transcription_mode(item.instrument) == MONOPHONIC]
    print(f"{len(prepared)} pistas, {options.jobs} procesos de {options.engine}", file=sys.stderr, flush=True)
    started, cpu_before = time.monotonic(), os.times()
    answers = run_engine(prepared, options.jobs, options.engine, options.engine_python)
    wall_seconds, cpu_after = time.monotonic() - started, os.times()
    cpu_seconds = (cpu_after.children_user - cpu_before.children_user
                   + cpu_after.children_system - cpu_before.children_system)
    results = evaluate(prepared, answers)
    audio_minutes = sum(result.audio_seconds for result in results) / 60
    run = {"engine": options.engine, "tracks": len(results), "audio_minutes": round(audio_minutes, 1),
           "jobs": options.jobs, "wall_seconds": round(wall_seconds, 1), "cpu_seconds": round(cpu_seconds, 1),
           "busy_cores": round(cpu_seconds / wall_seconds, 1),
           "wall_seconds_per_audio_minute": round(wall_seconds / audio_minutes, 3),
           "engine_seconds_per_audio_minute": round(sum(r.engine_seconds for r in results) / audio_minutes, 3),
           "peak_rss_mb_per_worker": round(max(answer["peak_rss_mb"] for answer in answers.values())),
           "model_load_seconds": round(max(answer["load_seconds"] for answer in answers.values()), 3)}
    report = build_report(results, run)
    options.output.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(run, ensure_ascii=False), file=sys.stderr)
    for row in report["families"]:
        print(f"{FAMILY_NAMES.get(row['group'][0], row['group'][0])} ({row['group'][1]}): {row['tracks']} pistas, "
              f"{row['audio_minutes']} min, inicio {row['onset_f1']}, nota {row['note_f1']}, "
              f"con final {row['note_offset_f1']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
