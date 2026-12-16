"""Measures the hybrid chords (zapada.chords) on chord annotated music, in 3 variants: the audio alone, the notes alone
and both fused. Three sources, none of them distributed with the app (everything is written outside the repository):

- `aam`: AAM, Artificial Audio Multitracks Dataset (Fabian Ostermann and Igor Vatolkin; CC BY 4.0; Zenodo
  5794629): songs made from real instrument samples, with melody, chord and bass instruments and drums, annotated
  with a chord per beat (major and minor triads). The folder holds `ann/<song>_beatinfo.arff`,
  `midi/<song>_<instrument>.mid`, `mixes/<song>_mix.flac` and `info/instruments.txt` (the role each instrument can
  take).
- `synth`: our own arrangements with known chords at 2 levels (sevenths and inversions in the general level; added
  ninths, suspensions, alterations and passing chords in the expanded one), each part rendered with the app's sfizz
  path (`zapada.audio.part_audio`) and mixed: comping, pad, bass with passing notes, a melody with non-chord tones and
  drums.
- `guitarset`: the accompaniment takes of GuitarSet (Xi et al., ISMIR 2018; CC BY 4.0; Zenodo 3371780), real
  recordings of one guitar with its instructed chords (sevenths included) and beats; the notes are Transkun's on the
  take, as `scripts/evaluate-chords-guitarset.py` leaves them.

`prepare-*` writes one work folder per song (audio.wav and truth.json); the app's own steps then run on each work
(`pipeline`: separation, curation, beats, transcription; GPU steps under `flock` on the GPU lock), and `score` reads
the chords of each variant from the cached evidence and compares them with mir_eval (root, majmin, sevenths,
tetrads, mirex, segmentation), the changes per minute of the general level against the reference and, on `synth`,
the expanded level against its truth. `tune` searches the fusion and decoding weights on a development split.
A work may also carry `chords-today.json` (start, end and Harte label of each chord, from the release before the
hybrid chords, Chordino on the harmonic mix): it is scored as the `today` variant.

Usage:
  uv run python scripts/evaluate-chords-hybrid.py prepare-aam <aam-folder> <out> --songs 1-40
  uv run python scripts/evaluate-chords-hybrid.py prepare-synth <out> --songs 24 --seed 7
  uv run python scripts/evaluate-chords-hybrid.py prepare-guitarset <guitarset-folder> <transkun-run> <out>
  uv run python scripts/evaluate-chords-hybrid.py pipeline <out> [<out> ...]
  uv run python scripts/evaluate-chords-hybrid.py score <out> [<out> ...] [--split test] [--json results.json]
  uv run python scripts/evaluate-chords-hybrid.py tune <out> [<out> ...] [--json tuned.json]
"""
from __future__ import annotations

import argparse
import dataclasses
import glob
import itertools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mir_eval
import numpy as np
import soundfile

from zapada.chords.analyze import Beats, HybridSettings, estimate_song_key, read_audio, read_work_beats
from zapada.chords.decoding import DecodingParameters, decode_expanded, decode_general, pitch_class_totals
from zapada.chords.evidence import FusionWeights, PartNotes, PartRole, build_beat_grid, gather_evidence
from zapada.chords.harmonic_mix import select_harmonic_sources
from zapada.chords.harmony_parts import read_part_notes
from zapada.chords.nnls_chroma import NnlsChroma, compute_nnls_chroma
from zapada.chords.vocabulary import Chord
from zapada.works.work import WorkPaths

PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
HARTE_DEGREES = {1: "b2", 2: "2", 3: "b3", 4: "3", 5: "4", 6: "b5", 7: "5", 8: "#5", 9: "6", 10: "b7", 11: "7"}
METRICS = ("root", "majmin", "sevenths", "tetrads", "mirex", "seg")
GPU_LOCK = Path(os.environ.get("ZAPADA_GPU_LOCK", "/tmp/zapada-gpu.lock"))
SAMPLE_RATE = 44100
EVIDENCE_FILE = "evidence"
TRUTH_FILE = "truth.json"
TODAY_FILE = "chords-today.json"
VARIANTS = ("audio", "notes", "hybrid", "hybrid-exact-notes")


# --- Chords as Harte labels ------------------------------------------------------------------------------------------

def harte_of(chord: Chord) -> str:
    if chord.is_empty:
        return "N"
    degrees = ",".join(HARTE_DEGREES[interval] for interval in sorted(chord.intervals - {0}))
    label = f"{PITCH_NAMES[chord.root]}:({degrees})"
    if chord.bass != chord.root:
        label += "/" + HARTE_DEGREES[(chord.bass - chord.root) % 12]
    return label


def harte_from_tones(root: int, intervals: list[int], bass: int | None = None) -> str:
    return harte_of(Chord(root, "", frozenset(intervals) | {0}, root if bass is None else bass))


# --- Synthetic arrangements ------------------------------------------------------------------------------------------

# General chords of the synthetic progressions: (root name, intervals, bass interval), 1 bar each or "/2" for half
# bars. The colors of the expanded level are drawn per region.
QUALITY = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10),
           "m7b5": (0, 3, 6, 10), "dim7": (0, 3, 6, 9), "sus4": (0, 5, 7)}
PROGRESSIONS = (
    "Am7 D7 Gmaj7 Cmaj7 F#m7b5 B7 Em Em",
    "C C/E F G Am7 Am7/G Fmaj7 G7",
    "Dm7 G7 Cmaj7 A7 Dm7 G7 C C",
    "E B/D# C#m7 A E/G# F#m7 Bsus4 B7",
    "Gm Gm/F Eb D7 Gm Cm7 D7 Gm",
    "F Fmaj7 Bb Bbm F/C Dm7 Gm7/2 C7/2 F",
    "Bbmaj7 Gm7 Cm7 F7 Dm7 G7 Cm7 F7",
    "A E/G# F#m D A/C# Bm7 E7 A",
    "Em C G D/F# Em C Am7 B7",
    "Cmaj7 Em7 Am7 Gm7/2 C7/2 Fmaj7 Fm Em7 A7",
    "D Bm7 Em7 A7 F#m7 B7 Em7 Asus4",
    "Ebmaj7 Cm7 Fm7 Bb7 Gm7 C7 Fm7 Bb7",
)
COMPING = (("piano", "keyboard"), ("guitar", "fretted"), ("piano", "keyboard"), ("organ", "keyboard"))
PADS = (("strings", "bowed"), ("organ", "keyboard"), ("choir", "voice"))
MELODIES = (("alto-sax", "woodwind"), ("flute", "woodwind"), ("trumpet-bb", "brass"), ("violin", "bowed"),
            ("tenor-sax", "woodwind"))
ROOT_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def parse_general(token: str) -> tuple[int, tuple[int, ...], int, float]:
    """(root, intervals, bass pitch class, bars) of a progression token like `Am7/G`, `B/D#` or `Gm7/2`."""
    bars = 1.0
    if token.endswith("/2"):
        token, bars = token[:-2], 0.5
    bass_name = None
    if "/" in token:
        token, bass_name = token.split("/")
    length = 2 if len(token) > 1 and token[1] in "#b" else 1
    root = (ROOT_NAMES[token[0]] + (1 if token[1:length] == "#" else -1 if token[1:length] == "b" else 0)) % 12
    intervals = QUALITY[token[length:]]
    bass = root
    if bass_name is not None:
        bass = (ROOT_NAMES[bass_name[0]] + (1 if bass_name[1:] == "#" else -1 if bass_name[1:] == "b" else 0)) % 12
    return root, intervals, bass, bars


def color_options(intervals: tuple[int, ...]) -> list[tuple[str, tuple[int, ...]]]:
    """Colors a comping part may add over a general chord: (kind, tones of the colored chord)."""
    tones = set(intervals)
    options: list[tuple[str, tuple[int, ...]]] = []
    if 3 in tones or 4 in tones:
        options.append(("ninth", tuple(sorted(tones | {2}))))
    if 4 in tones and 10 not in tones and 11 not in tones and 5 not in tones:
        options.append(("sus4", tuple(sorted((tones - {4}) | {5}))))
    if tones == {0, 4, 7, 10}:
        options.append(("flat-ninth", tuple(sorted(tones | {1}))))
        options.append(("thirteenth", tuple(sorted(tones | {9}))))
    if tones == {0, 3, 7, 10}:
        options.append(("eleventh", tuple(sorted(tones | {5}))))
    if tones == {0, 4, 7}:
        options.append(("sixth", tuple(sorted(tones | {9}))))
    return options


def build_synth_song(index: int, seed: int) -> dict:
    """The plan of a synthetic song: tempo, general and expanded truth and the notes of each part."""
    rng = random.Random(seed * 1000 + index)
    tempo = rng.choice((84, 92, 100, 108, 116, 124))
    beat = 60.0 / tempo
    progression = [parse_general(token) for token in PROGRESSIONS[index % len(PROGRESSIONS)].split()]
    transpose = rng.randrange(12)
    progression = [((root + transpose) % 12, intervals, (bass + transpose) % 12, bars)
                   for root, intervals, bass, bars in progression]
    regions: list[tuple[float, float, int, tuple[int, ...], int]] = []
    time = 0.0
    for _repeat in range(3):
        for root, intervals, bass, bars in progression:
            regions.append((time, time + bars * 4 * beat, root, intervals, bass))
            time += bars * 4 * beat
    expanded: list[tuple[float, float, int, tuple[int, ...], int, bool]] = []
    for region_index, (start, end, root, intervals, bass) in enumerate(regions):
        beats_in = round((end - start) / beat)
        options = color_options(intervals)
        draw = rng.random()
        if beats_in == 4 and options and draw < 0.45:
            kind, colored = rng.choice(options)
            if kind == "sus4":
                expanded += [(start, start + 2 * beat, root, colored, bass, False),
                             (start + 2 * beat, end, root, intervals, bass, False)]
            else:
                expanded += [(start, start + 2 * beat, root, intervals, bass, False),
                             (start + 2 * beat, end, root, colored, bass, False)]
        elif beats_in == 4 and draw < 0.6 and region_index + 1 < len(regions):
            next_root = regions[region_index + 1][2]
            passing_root = (next_root + 7) % 12
            if passing_root == root:
                passing_root = (next_root + 1) % 12
                passing = (0, 3, 6, 9)
            else:
                passing = (0, 4, 7, 10)
            expanded += [(start, start + 3 * beat, root, intervals, bass, False),
                         (start + 3 * beat, end, passing_root, passing, passing_root, True)]
        else:
            expanded.append((start, end, root, intervals, bass, False))
    parts = synth_parts(rng, regions, expanded, beat, index)
    return {"tempo": tempo, "duration": time + 2 * beat, "beat": beat,
            "general": [[start, end, harte_from_tones(root, list(intervals), bass)]
                        for start, end, root, intervals, bass in regions],
            "expanded": [[start, end, harte_from_tones(root, list(tones), bass), is_passing]
                         for start, end, root, tones, bass, is_passing in expanded],
            "parts": parts}


def voicing(root: int, tones: tuple[int, ...], low: int, rng: random.Random) -> list[int]:
    """Close voicing of the tones (without the root half of the time) from `low` upwards."""
    classes = [(root + tone) % 12 for tone in tones]
    if len(classes) >= 4 and rng.random() < 0.5:
        classes = classes[1:]
    pitches = []
    current = low
    for pitch_class in sorted(classes, key=lambda value: (value - classes[0]) % 12):
        pitch = current + (pitch_class - current) % 12
        pitches.append(pitch)
        current = pitch + 1
    return pitches


def synth_parts(rng: random.Random, regions, expanded, beat: float, index: int) -> dict:
    comping_sound = COMPING[index % len(COMPING)]
    pad_sound = PADS[index % len(PADS)]
    melody_sound = MELODIES[index % len(MELODIES)]
    comping, pad, bass_notes, melody, drums = [], [], [], [], []
    for start, end, root, tones, _bass, _passing in expanded:
        steps = round((end - start) / beat)
        pattern = rng.choice(("whole", "beats", "offbeats"))
        notes = voicing(root, tones, 55, rng)
        if pattern == "whole":
            comping += [(pitch, start, end - 0.03, 72) for pitch in notes]
        else:
            for step in range(steps):
                onset = start + step * beat + (beat / 2 if pattern == "offbeats" else 0.0)
                comping += [(pitch, onset, onset + beat * 0.45, rng.randint(62, 84)) for pitch in notes]
    for start, end, root, tones, bass in regions:
        pad += [(pitch, start, end - 0.02, 50) for pitch in voicing(root, tones, 60, rng)]
        steps = round((end - start) / beat)
        bass_pitch = 36 + bass
        for step in range(steps):
            onset = start + step * beat
            pitch = bass_pitch if step % 2 == 0 else 36 + (root + 7) % 12
            if step == steps - 1 and steps >= 4 and rng.random() < 0.4:
                pitch = bass_pitch + rng.choice((-1, 2, -2))
            bass_notes.append((pitch, onset, onset + beat * 0.9, rng.randint(80, 100)))
    total = regions[-1][1]
    time = 4 * 4 * beat
    while time < total - 4 * 4 * beat:
        region = next(item for item in regions if item[0] <= time < item[1])
        root, tones = region[2], region[3]
        length = rng.choice((0.5, 1.0, 1.0, 2.0)) * beat
        if rng.random() < 0.6:
            pitch = 67 + (root + rng.choice(tones) - 67) % 12
        else:
            pitch = 67 + (root + rng.choice((2, 5, 9, 11, 1)) - 67) % 12
        melody.append((pitch, time, time + length * 0.95, rng.randint(85, 110)))
        time += length
    step = 0
    while step * beat / 2 < total:
        onset = step * beat / 2
        drums.append((42, onset, onset + 0.08, rng.randint(55, 80)))
        if step % 4 == 0:
            drums.append((36, onset, onset + 0.1, 110))
        if step % 4 == 2:
            drums.append((38, onset, onset + 0.1, 105))
        step += 1
    def as_notes(items):
        return [{"pitch": int(pitch), "start": round(start, 4), "end": round(end, 4), "velocity": int(velocity)}
                for pitch, start, end, velocity in sorted(items, key=lambda item: (item[1], item[0]))]
    return {"comping": {"sound": comping_sound, "role": "accompaniment", "notes": as_notes(comping)},
            "pad": {"sound": pad_sound, "role": "accompaniment", "notes": as_notes(pad), "gain": 0.5},
            "bass": {"sound": ("bass-4-string", "fretted"), "role": "bass", "notes": as_notes(bass_notes)},
            "melody": {"sound": melody_sound, "role": "melody", "notes": as_notes(melody), "gain": 1.2},
            "drums": {"sound": ("drum-kit", "percussion"), "role": "", "notes": as_notes(drums), "gain": 0.8}}


def render_part_audio(notes: list[dict], sound: tuple[str, str], seconds: float, scratch: Path) -> np.ndarray:
    """A part rendered with the app's own path (its SFZ with sfizz, or the General MIDI soundfont), mono."""
    from zapada.audio.instrument_sounds import resolve_sound
    from zapada.audio.part_audio import build_part_command, build_part_midi
    from zapada.audio.soundfont import find_sfizz_render, run_renderer
    resolved = resolve_sound(sound[0], sound[1], has_sfizz=find_sfizz_render() is not None)
    midi_path, wav_path = scratch / "part.mid", scratch / "part.wav"
    build_part_midi(notes, [], resolved).save(str(midi_path))
    run_renderer(build_part_command(resolved, midi_path, wav_path, SAMPLE_RATE, scratch), wav_path)
    samples, rate = soundfile.read(str(wav_path), dtype="float32", always_2d=True)
    if rate != SAMPLE_RATE:
        raise RuntimeError(f"rendered at {rate} Hz")
    mono = samples.mean(axis=1)
    frames = int(seconds * SAMPLE_RATE)
    return np.pad(mono, (0, max(0, frames - len(mono))))[:frames]


def prepare_synth(out: Path, songs: int, seed: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for index in range(songs):
        work = out / f"synth-{index:02d}"
        paths = WorkPaths(work)
        if (work / TRUTH_FILE).is_file() and paths.audio_file.is_file():
            continue
        plan = build_synth_song(index, seed)
        mix = np.zeros(int(plan["duration"] * SAMPLE_RATE), dtype=np.float32)
        with tempfile.TemporaryDirectory(dir=out) as scratch:
            for name, part in plan["parts"].items():
                audio = render_part_audio(part["notes"], tuple(part["sound"]), plan["duration"], Path(scratch))
                level = float(np.sqrt(np.mean(audio ** 2))) or 1.0
                mix += part.get("gain", 1.0) * 0.08 * audio / level
                print(f"{work.name}: {name} rendered", file=sys.stderr)
        mix *= 0.89 / max(1e-6, float(np.max(np.abs(mix))))
        paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
        soundfile.write(str(paths.audio_file), np.column_stack([mix, mix]), SAMPLE_RATE, subtype="PCM_16")
        truth = {"source": "synth", "duration": plan["duration"], "general": plan["general"],
                 "expanded": plan["expanded"],
                 "exact_notes": {name: {"role": part["role"], "notes": part["notes"]}
                                 for name, part in plan["parts"].items() if part["role"]}}
        (work / TRUTH_FILE).write_text(json.dumps(truth), encoding="utf-8")


# --- AAM -------------------------------------------------------------------------------------------------------------

AAM_ROLES = {"Melody": "melody", "Chords": "accompaniment", "Bass": "bass"}


def aam_categories(aam: Path) -> dict[str, set[str]]:
    """The roles each AAM instrument can take (info/instruments.txt: Melody, Chords, Bass and Drums)."""
    categories: dict[str, set[str]] = {}
    role = ""
    for line in (aam / "info" / "instruments.txt").read_text(encoding="utf-8").splitlines():
        if line.rstrip().endswith(":") and not line.startswith("+"):
            role = AAM_ROLES.get(line.strip().rstrip(":"), "")
        elif line.startswith("+ ") and role:
            categories.setdefault(line[2:].split()[0], set()).add(role)
    return categories


def polyphony(notes: list[dict]) -> float:
    """Share of the sounding time with 2 or more notes at once."""
    events = sorted([(note["start"], 1) for note in notes] + [(note["end"], -1) for note in notes])
    sounding, previous, total, chordal = 0, 0.0, 0.0, 0.0
    for time, change in events:
        if sounding:
            total += time - previous
            chordal += (time - previous) if sounding >= 2 else 0.0
        sounding, previous = sounding + change, time
    return chordal / total if total else 0.0


def aam_role(instrument: str, notes: list[dict], categories: dict[str, set[str]]) -> str:
    """The role of an instrument in one AAM song: its category, and by its polyphony when it can take several."""
    roles = categories.get(instrument, set())
    if len(roles) == 1:
        return next(iter(roles))
    if "bass" in roles and min((note["pitch"] for note in notes), default=0) < 48:
        return "bass"
    return "accompaniment" if polyphony(notes) > 0.3 else "melody"


def lax_midi_notes(path: Path) -> list[dict]:
    """The notes of a MIDI file (AAM writes some key signatures mido rejects: they are read as C)."""
    from mido import MidiFile
    from mido.midifiles import meta

    original = meta.MetaSpec_key_signature.decode

    def tolerant(self, message, data):
        try:
            original(self, message, data)
        except (KeyError, meta.KeySignatureError):
            message.key = "C"

    meta.MetaSpec_key_signature.decode = tolerant
    try:
        midi = MidiFile(str(path))
    finally:
        meta.MetaSpec_key_signature.decode = original
    notes, sounding, time = [], {}, 0.0
    for message in midi:
        time += message.time
        if message.type == "note_on" and message.velocity > 0:
            sounding[(message.channel, message.note)] = (time, message.velocity)
        elif message.type in ("note_off", "note_on") and (message.channel, message.note) in sounding:
            start, velocity = sounding.pop((message.channel, message.note))
            if time > start:
                notes.append({"pitch": message.note, "start": start, "end": time, "velocity": velocity})
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def prepare_aam(aam: Path, out: Path, songs: list[int]) -> None:
    categories = aam_categories(aam)
    for number in songs:
        song = f"{number:04d}"
        work = out / f"aam-{song}"
        paths = WorkPaths(work)
        if (work / TRUTH_FILE).is_file():
            continue
        rows = [line.strip().split(",") for line in (aam / "ann" / f"{song}_beatinfo.arff").read_text().splitlines()
                if line[:1].isdigit()]
        beats = [float(row[0]) for row in rows]
        labels = [row[3].strip("'") for row in rows]
        if not paths.audio_file.is_file():
            paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(aam / "mixes" / f"{song}_mix.flac"),
                            "-ac", "2", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(paths.audio_file)],
                           check=True)
        duration = soundfile.info(str(paths.audio_file)).duration
        general = []
        for position, label in enumerate(labels):
            end = beats[position + 1] if position + 1 < len(beats) else min(duration, beats[-1] + beats[-1] - beats[-2])
            match = re.match(r"([A-G]#?)(maj|min)$", label)
            harte = "N" if match is None else f"{match.group(1)}:{match.group(2)}"
            if general and general[-1][2] == harte:
                general[-1][1] = end
            else:
                general.append([beats[position], end, harte])
        exact = {}
        for midi_file in sorted((aam / "midi").glob(f"{song}_*.mid")):
            instrument = midi_file.stem.split("_", 1)[1]
            if instrument != "Drums":
                notes = lax_midi_notes(midi_file)
                exact[instrument] = {"role": aam_role(instrument, notes, categories), "notes": notes}
        downbeats = [beats[position] for position, row in enumerate(rows) if row[2].strip() == "1"]
        truth = {"source": "aam", "duration": duration, "general": general, "expanded": None, "exact_notes": exact,
                 "reference_beats": {"beats": beats, "downbeats": downbeats}}
        (work / TRUTH_FILE).write_text(json.dumps(truth), encoding="utf-8")


# --- GuitarSet -------------------------------------------------------------------------------------------------------

def prepare_guitarset(guitarset: Path, transkun_run: Path, out: Path) -> None:
    for jams in sorted((guitarset / "ann").glob("*_comp.jams")):
        take = jams.stem
        work = out / f"gs-{take}"
        paths = WorkPaths(work)
        notes_file = next(iter(sorted((transkun_run / take).glob("*/midi/audio.notes.json"))), None)
        audio = guitarset / "mic" / f"{take}_mic.wav"
        if (work / TRUTH_FILE).is_file() or notes_file is None or not audio.is_file():
            continue
        annotations = json.loads(jams.read_text(encoding="utf-8"))["annotations"]
        chords = next(item for item in annotations if item["namespace"] == "chord")["data"]
        beat_rows = next(item for item in annotations if item["namespace"] == "beat_position")["data"]
        paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(audio), "-ac", "2", "-ar", str(SAMPLE_RATE),
                        "-c:a", "pcm_s16le", str(paths.audio_file)], check=True)
        notes = json.loads(notes_file.read_text(encoding="utf-8"))["notes"]
        truth = {"source": "guitarset", "duration": soundfile.info(str(paths.audio_file)).duration,
                 "general": [[row["time"], row["time"] + row["duration"], row["value"]] for row in chords],
                 "expanded": None, "exact_notes": None,
                 "transcribed_notes": {"guitar": {"role": "accompaniment", "notes": notes, "prior": 1.0}},
                 "reference_beats": {"beats": [row["time"] for row in beat_rows],
                                     "downbeats": [row["time"] for row in beat_rows
                                                   if row["value"]["position"] == 1]}}
        (work / TRUTH_FILE).write_text(json.dumps(truth), encoding="utf-8")


def write_work_document(work: Path) -> None:
    """The work.json of an evaluation work (an imported audio file): the steps of the app need it."""
    paths = WorkPaths(work)
    if paths.work_file.is_file():
        return
    document = {"version": 1, "id": work.name, "title": work.name, "source_url": "", "kind": "audio",
                "audio": "Transcription/audio.wav", "duration": soundfile.info(str(paths.audio_file)).duration}
    paths.work_file.write_text(json.dumps(document, indent=1), encoding="utf-8")


# --- The app's steps -------------------------------------------------------------------------------------------------

# The vocals and drums splits are left out: these songs have no vocals and the drums never enter the chords.
PIPELINE = (("separate-stems", True), ("curate-stems", False), ("beats", True), ("separate-others", True),
            ("transcribe-tracks", True))


def run_pipeline(work: Path) -> None:
    """The app's steps on one work, each once (a done step is remembered in steps.txt)."""
    write_work_document(work)
    done_file = work / "steps.txt"
    done = set(done_file.read_text().split()) if done_file.is_file() else set()
    for step, uses_gpu in PIPELINE:
        if step in done:
            continue
        command = [sys.executable, "-m", "zapada", step, str(work)]
        if uses_gpu:
            command = ["flock", str(GPU_LOCK), *command]
        with (work / f"log-{step}.txt").open("w") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
        if result.returncode != 0:
            print(f"{work.name}: {step} failed ({result.returncode})", file=sys.stderr)
        with done_file.open("a") as stream:
            stream.write(f"{step}\n")


# --- Evidence cache and variants -------------------------------------------------------------------------------------

def notes_from(entries: dict | None, default_prior: float = 1.0) -> list[PartNotes]:
    from zapada.chords.harmony_parts import notes_arrays
    if not entries:
        return []
    return [PartNotes(name, PartRole(entry["role"]), *notes_arrays(entry["notes"]),
                      prior=entry.get("prior", default_prior)) for name, entry in entries.items() if entry["notes"]]


def load_work(work: Path) -> dict:
    """Truth, chroma of the harmonic mix (cached), beats and the parts transcribed by the app."""
    truth = json.loads((work / TRUTH_FILE).read_text(encoding="utf-8"))
    paths = WorkPaths(work)
    sources = select_harmonic_sources(paths)
    # The chroma of the whole mix before the separation and that of the harmonic mix after it are cached apart.
    cache = work / f"{EVIDENCE_FILE}-{'harmonic' if sources else 'mix'}.npz"
    if cache.is_file():
        stored = np.load(cache)
        chroma = NnlsChroma(stored["times"], stored["bass"], stored["treble"], float(stored["tuning"]))
        duration = float(stored["duration"])
    else:
        samples, rate, _ = read_audio(paths.audio_file, sources)
        duration = len(samples) / rate
        chroma = compute_nnls_chroma(samples, rate)
        np.savez(cache, times=chroma.times, bass=chroma.bass, treble=chroma.treble, tuning=chroma.tuning_hz,
                 duration=duration)
    if truth.get("reference_beats") and truth["source"] == "guitarset":
        beats = Beats(truth["reference_beats"]["beats"], truth["reference_beats"]["downbeats"])
    else:
        beats = read_work_beats(paths)
    transcribed = notes_from(truth.get("transcribed_notes")) or read_part_notes(paths)
    return {"truth": truth, "chroma": chroma, "duration": duration, "beats": beats, "parts": transcribed,
            "exact": notes_from(truth.get("exact_notes"))}


def variant_settings(variant: str, settings: HybridSettings) -> HybridSettings:
    decoding = settings.decoding
    if variant == "audio":
        decoding = dataclasses.replace(decoding, notes_treble=0.0, notes_bass=0.0)
    elif variant == "notes":
        decoding = dataclasses.replace(decoding, audio_treble=0.0, audio_bass=0.0)
    return HybridSettings(settings.fusion, decoding)


def decode_variant(loaded: dict, variant: str, settings: HybridSettings) -> tuple[list, list, object]:
    """General and expanded (start, end, Chord, is_passing) of a variant."""
    parts = loaded["exact"] if variant == "hybrid-exact-notes" else loaded["parts"]
    settings = variant_settings(variant, settings)
    chroma = None if variant == "notes" else loaded["chroma"]
    grid = build_beat_grid(loaded["beats"].beats, loaded["beats"].downbeats, loaded["duration"])
    evidence = gather_evidence(chroma, parts, grid, settings.fusion)
    halves, _ = grid.halves()
    half_evidence = gather_evidence(chroma, parts, halves, settings.fusion, evidence.reliabilities)
    key = estimate_song_key(pitch_class_totals(evidence, settings.decoding))
    key_scale = None if key is None else (key.tonic_pitch_class(), key.mode)
    general = decode_general(evidence, grid, settings.decoding, key_scale)
    expanded = decode_expanded(general, half_evidence, halves, settings.decoding, key_scale)
    return ([(grid.starts[item.first], grid.ends[item.last - 1], item.chord, False) for item in general],
            [(halves.starts[item.first], halves.ends[item.last - 1], item.chord, item.is_passing)
             for item in expanded], evidence.reliabilities)


# --- Scores ----------------------------------------------------------------------------------------------------------

def labeled(spans) -> tuple[np.ndarray, list[str]]:
    rows = [(float(start), float(end), label) for start, end, label, *_ in spans if end > start]
    return np.array([[start, end] for start, end, _ in rows]), [label for _, _, label in rows]


def chord_scores(reference, estimate, duration: float) -> dict[str, float]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ref_intervals, ref_labels = labeled(reference)
        est_intervals, est_labels = labeled(estimate)
        scores = mir_eval.chord.evaluate(ref_intervals, ref_labels, est_intervals, est_labels)
    return {metric: float(scores[metric]) for metric in METRICS}


def changes_per_minute(spans, duration: float) -> float:
    labels = [label for _, _, label, *_ in spans]
    changes = sum(1 for left, right in itertools.pairwise(labels) if left != right)
    return changes / (duration / 60.0)


def exact_and_extensions(reference, estimate, reference_general, estimate_general,
                         duration: float) -> dict[str, float]:
    """Expanded level against its truth: exact pitch-class set (root, tones and bass) per instant, and the precision and
    recall of the extension tones (those beyond the general chord), weighted by duration. With a reference of one level
    (`reference_general` None, as in GuitarSet and AAM) an added tone is right when the annotated chord has it, and the
    tones to find are those of the annotated chord that the estimated general chord lacks."""
    def encode(label):
        root, bitmap, bass = mir_eval.chord.encode(label, reduce_extended_chords=True)
        tones = frozenset(int(i) for i in np.flatnonzero(bitmap))
        return root, tones, bass

    # On a common grid of 50 ms frames, so both levels line up.
    times = np.arange(0.0, duration, 0.05)

    def at(spans):
        out = []
        for moment in times:
            label = next((label for start, end, label, *_ in spans if start <= moment < end), "N")
            out.append(encode(label))
        return out

    ref_frames, est_frames = at(reference), at(estimate)
    est_gen_frames = at(estimate_general)
    ref_gen_frames = at(reference_general) if reference_general is not None else est_gen_frames
    exact, true_positive, predicted, actual, counted = 0, 0, 0, 0, 0
    for ref, est, ref_gen, est_gen in zip(ref_frames, est_frames, ref_gen_frames, est_gen_frames, strict=True):
        if ref[0] < 0:
            continue
        counted += 1
        exact += int(ref[0] == est[0] and ref[1] == est[1])
        ref_extra = {(ref[0] + tone) % 12 for tone in ref[1]} - {(ref_gen[0] + tone) % 12 for tone in ref_gen[1]} \
            if ref_gen[0] >= 0 else set()
        est_extra = {(est[0] + tone) % 12 for tone in est[1]} - {(est_gen[0] + tone) % 12 for tone in est_gen[1]} \
            if est[0] >= 0 and est_gen[0] >= 0 else set()
        true_positive += len(ref_extra & est_extra)
        predicted += len(est_extra)
        actual += len(ref_extra)
    precision = true_positive / predicted if predicted else float("nan")
    recall = true_positive / actual if actual else float("nan")
    return {"exact": exact / counted if counted else float("nan"), "extension_precision": precision,
            "extension_recall": recall, "frames": counted, "exact_frames": exact, "right_tones": true_positive,
            "added_tones": predicted, "tones_to_find": actual}


def score_work(work: Path, settings: HybridSettings, variants=VARIANTS) -> dict:
    loaded = load_work(work)
    truth = loaded["truth"]
    duration = loaded["duration"]
    reference = truth["general"]
    row: dict = {"work": work.name, "source": truth["source"], "duration": duration,
                 "reference_changes_per_minute": changes_per_minute(reference, duration),
                 "reference_expanded_changes_per_minute": changes_per_minute(truth.get("expanded") or reference,
                                                                             duration)}
    today_file = work / TODAY_FILE
    if today_file.is_file():
        today = [[segment["start"], segment["end"], segment["harte"]]
                 for segment in json.loads(today_file.read_text(encoding="utf-8"))]
        row["today"] = {"general": chord_scores(reference, today, duration),
                        "changes_per_minute": changes_per_minute(today, duration)}
    for variant in variants:
        if variant == "hybrid-exact-notes" and not loaded["exact"]:
            continue
        if variant == "notes" and not loaded["parts"]:
            continue
        general, expanded, reliabilities = decode_variant(loaded, variant, settings)
        general_spans = [(start, end, harte_of(chord)) for start, end, chord, _ in general]
        expanded_spans = [(start, end, harte_of(chord)) for start, end, chord, _ in expanded]
        result = {"general": chord_scores(reference, general_spans, duration),
                  "expanded": chord_scores(reference, expanded_spans, duration),
                  "changes_per_minute": changes_per_minute(general_spans, duration),
                  "reliabilities": reliabilities}
        result["expanded_changes_per_minute"] = changes_per_minute(expanded_spans, duration)
        if truth.get("expanded"):
            result["expanded_truth"] = chord_scores(truth["expanded"], expanded_spans, duration)
            result["expanded_detail"] = exact_and_extensions(truth["expanded"], expanded_spans, reference,
                                                             general_spans, duration)
        else:
            result["expanded_detail"] = exact_and_extensions(reference, expanded_spans, None, general_spans, duration)
        row[variant] = result
    return row


def is_test(work: Path) -> bool:
    """Development and test split: a stable half of the works (by name) tunes, the other half is reported."""
    return sum(work.name.encode()) % 2 == 0


def works_of(folders: list[Path], split: str) -> list[Path]:
    works = sorted(Path(path).parent for folder in folders for path in glob.glob(str(folder / "*" / TRUTH_FILE)))
    if split == "test":
        return [work for work in works if is_test(work)]
    if split == "dev":
        return [work for work in works if not is_test(work)]
    return works


def load_settings(path: Path | None) -> HybridSettings:
    if path is None or not path.is_file():
        return HybridSettings()
    stored = json.loads(path.read_text(encoding="utf-8"))
    return HybridSettings(FusionWeights(**stored["fusion"]), DecodingParameters(**stored["decoding"]))


def score_all(works: list[Path], settings: HybridSettings, variants=VARIANTS, workers: int = 4) -> list[dict]:
    with ProcessPoolExecutor(workers) as pool:
        return list(pool.map(score_work, works, [settings] * len(works), [variants] * len(works)))


def summarize(rows: list[dict]) -> None:
    by_source: dict[str, list[dict]] = {}
    for row in rows:
        by_source.setdefault(row["source"], []).append(row)
    for source, items in sorted(by_source.items()):
        minutes = sum(row["duration"] for row in items) / 60
        print(f"\n{source}: {len(items)} songs, {minutes:.1f} min (mean of the songs, general level)")
        print("variant".ljust(20) + "".join(metric.rjust(10) for metric in METRICS) + "chg/min".rjust(9)
              + "ref".rjust(7))
        for variant in ("today", *VARIANTS):
            present = [row for row in items if variant in row]
            if not present:
                continue
            values = [np.nanmean([row[variant]["general"][metric] for row in present]) for metric in METRICS]
            changes = np.mean([row[variant]["changes_per_minute"] for row in present])
            reference = np.mean([row["reference_changes_per_minute"] for row in present])
            print(variant.ljust(20) + "".join(f"{value:10.1%}" for value in values) + f"{changes:9.1f}"
                  + f"{reference:7.1f}")
        expanded = [row for row in items if "hybrid" in row and "expanded_detail" in row["hybrid"]]
        for variant in VARIANTS:
            present = [row for row in expanded if variant in row]
            if present:
                detail = {key: np.nanmean([row[variant]["expanded_detail"][key] for row in present])
                          for key in ("exact", "extension_precision", "extension_recall")}
                tetrads = np.nanmean([row[variant].get("expanded_truth", row[variant]["expanded"])["tetrads"]
                                      for row in present])
                changes = np.mean([row[variant]["expanded_changes_per_minute"] for row in present])
                print(f"expanded {variant}: exact {detail['exact']:.1%}, tetrads {tetrads:.1%}, extension tones "
                      f"precision {detail['extension_precision']:.1%} recall {detail['extension_recall']:.1%}, "
                      f"{changes:.1f} changes per minute")


# Sources whose reference has only major and minor triads: a seventh there is not an error of the estimate, so their
# sevenths score does not count.
TRIADS_ONLY_SOURCES = frozenset({"aam"})


def general_objective(row: dict, variant: str) -> float:
    """The general level of one song: root, majmin and sevenths, its segmentation, and how far its changes per minute
    are from the reference's."""
    general = row[variant]["general"]
    stability = abs(np.log((row[variant]["changes_per_minute"] + 1) / (row["reference_changes_per_minute"] + 1)))
    if row["source"] in TRIADS_ONLY_SOURCES:
        chords = (general["majmin"] + general["root"]) / 2
    else:
        chords = (general["majmin"] + general["sevenths"] + general["root"]) / 3
    return chords + 0.5 * general["seg"] - 0.1 * stability


def expanded_objective(row: dict, variant: str) -> float | None:
    """The expanded level of one song with its truth: the exact chords and the F1 of the extension tones."""
    if "expanded_detail" not in row[variant]:
        return None
    detail = row[variant]["expanded_detail"]
    precision, recall = (np.nan_to_num(detail[key]) for key in ("extension_precision", "extension_recall"))
    f1 = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
    return detail["exact"] + f1


def objective(rows: list[dict], variant: str, phase: str) -> float:
    """The mean of each source (AAM, synth, GuitarSet) and then of the sources, so no source weighs by its size."""
    by_source: dict[str, list[float]] = {}
    for row in rows:
        if variant not in row:
            continue
        value = general_objective(row, variant) if phase == "general" else expanded_objective(row, variant)
        if value is not None:
            by_source.setdefault(row["source"], []).append(value)
    return float(np.mean([np.mean(values) for values in by_source.values()]))


TUNED = {
    "general": {"decoding": ("audio_treble", "audio_bass", "notes_treble", "notes_bass", "seventh_cost", "rare_cost",
                             "suspended_cost", "inversion_cost", "no_chord_bonus", "key_bonus", "change_downbeat",
                             "change_half_bar", "change_beat", "bass_change_ratio", "treble_floor", "bass_share"),
                "fusion": ("melody", "bass_in_treble", "agreement_floor", "agreement_full", "accompaniment_as_bass")},
    "expanded": {"decoding": ("expanded_scale", "extension_cost", "alteration_cost", "suspension_cost", "passing_cost",
                              "expanded_change")},
}
NOTES_ONLY = {"notes_treble", "notes_bass", "melody", "bass_in_treble", "agreement_floor", "agreement_full",
              "accompaniment_as_bass"}
# Weights that are fractions stay below 1.
FRACTIONS = {"treble_floor", "bass_share", "bass_change_ratio", "melody", "bass_in_treble", "agreement_floor",
             "agreement_full", "accompaniment_as_bass"}


def tune(works: list[Path], settings: HybridSettings, variant: str, phase: str, rounds: int,
         workers: int) -> HybridSettings:
    """Pattern search on the development works: each weight in turn is multiplied by 1.5 or 0.67 while the objective
    improves; the step halves after each round."""
    best = objective(score_all(works, settings, (variant,), workers), variant, phase)
    print(f"{variant} {phase} start {best:.4f}", file=sys.stderr, flush=True)
    factor = 1.5
    for _round in range(rounds):
        for group, names in TUNED[phase].items():
            for name in names:
                if variant == "audio" and name in NOTES_ONLY:
                    continue
                if variant == "notes" and name.startswith("audio_"):
                    continue
                for step in (factor, 1 / factor):
                    while True:
                        value = getattr(getattr(settings, group), name) * step
                        if name in FRACTIONS and value >= 1.0:
                            break
                        candidate = dataclasses.replace(settings, **{group: dataclasses.replace(
                            getattr(settings, group), **{name: round(value, 4)})})
                        found = objective(score_all(works, candidate, (variant,), workers), variant, phase)
                        if found <= best + 1e-4:
                            break
                        best, settings = found, candidate
                        print(f"{variant} {phase} {name}={value:.4g}: {best:.4f}", file=sys.stderr, flush=True)
        factor = 1 + (factor - 1) / 2
    return settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    aam = commands.add_parser("prepare-aam")
    aam.add_argument("aam", type=Path)
    aam.add_argument("out", type=Path)
    aam.add_argument("--songs", default="1-40")
    synth = commands.add_parser("prepare-synth")
    synth.add_argument("out", type=Path)
    synth.add_argument("--songs", type=int, default=24)
    synth.add_argument("--seed", type=int, default=7)
    guitarset = commands.add_parser("prepare-guitarset")
    guitarset.add_argument("guitarset", type=Path)
    guitarset.add_argument("transkun_run", type=Path)
    guitarset.add_argument("out", type=Path)
    pipeline = commands.add_parser("pipeline")
    pipeline.add_argument("folders", type=Path, nargs="+")
    for name in ("score", "tune"):
        command = commands.add_parser(name)
        command.add_argument("folders", type=Path, nargs="+")
        command.add_argument("--split", choices=("all", "dev", "test"), default="test" if name == "score" else "dev")
        command.add_argument("--settings", type=Path)
        command.add_argument("--json", type=Path)
        command.add_argument("--workers", type=int, default=4)
        command.add_argument("--variant", default="hybrid")
        command.add_argument("--phase", choices=("general", "expanded"), default="general")
        command.add_argument("--rounds", type=int, default=2)
    options = parser.parse_args()
    if options.command == "prepare-aam":
        first, last = (int(value) for value in options.songs.split("-"))
        prepare_aam(options.aam, options.out, list(range(first, last + 1)))
    elif options.command == "prepare-synth":
        prepare_synth(options.out, options.songs, options.seed)
    elif options.command == "prepare-guitarset":
        prepare_guitarset(options.guitarset, options.transkun_run, options.out)
    elif options.command == "pipeline":
        # One song of each folder in turn, so a partial run already covers every source.
        folders = [works_of([folder], "all") for folder in options.folders]
        for work in (work for group in itertools.zip_longest(*folders) for work in group if work is not None):
            run_pipeline(work)
            print(f"{work.name}: pipeline done", file=sys.stderr)
    elif options.command == "score":
        rows = score_all(works_of(options.folders, options.split), load_settings(options.settings),
                         workers=options.workers)
        summarize(rows)
        if options.json:
            options.json.write_text(json.dumps(rows, indent=1, default=float), encoding="utf-8")
    else:
        settings = tune(works_of(options.folders, options.split), load_settings(options.settings), options.variant,
                        options.phase, options.rounds, options.workers)
        payload = {"fusion": dataclasses.asdict(settings.fusion), "decoding": dataclasses.asdict(settings.decoding)}
        print(json.dumps(payload, indent=1))
        if options.json:
            options.json.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
