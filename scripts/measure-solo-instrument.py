"""Measures the solo-instrument path on solo recordings with annotated notes.

For each clip it imports a work from the recording, runs the whole separation (the 6 SW tracks, their curation, the
vocals, the drums and "other" with its curation) and reports which parts stay with sound (zapada.works.parts) and the
instrument each one suggests: a solo recording should leave a single part, of its instrument. Then it transcribes that
part twice with the app's stages and the engine of its instrument, from the separated track and from the original mix,
and scores both against the annotation with mir_eval (onset 50 ms, pitch 50 cents, as scripts/bench-transcription.py).
The piano goes through Transkun: `transcribe-piano-stem` over the separated piano and `transcribe-audio` over the mix.
The other instruments go through `transcribe-track` on a copy of the work: for the mix the track's file is replaced by
the mix, for the track audio.wav is removed (the app reads the mix for a solo instrument), so the engine, the range of
the sheet and the presence check are the app's.

Clips (the first `--seconds` of each): 2 synthetic piano pieces written here and rendered with sfizz_render and the
Salamander Grand Piano (CC BY 3.0) from ZAPADA_SOUNDS_DIR; 2 guitar takes of Guitar-TECHS (P3_music, microphone on the
amplifier); 2 solo violin tracks of URMP; 2 solo voices of vocadito. The sets go in <sets-folder>/<set>/ as
scripts/bench-transcription.py expects them. Nothing of the sets or of the works goes in the repository.

Usage: python scripts/measure-solo-instrument.py <sets-folder> <output-folder> [--seconds 40] [--only name,...]
       [--gpu-lock file]
Every GPU stage runs under `flock` on the lock file (ZAPADA_GPU_LOCK by default).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np
import soundfile

from zapada.separation import stems
from zapada.separation.curated_tracks import read_curated_tracks
from zapada.separation.stem_curation import read_stem_curation
from zapada.works.parts import available_parts, sounding_parts
from zapada.works.work import PIANO_STEM_SOURCE, WorkPaths

REPOSITORY = Path(__file__).resolve().parents[1]
BENCH_SPEC = importlib.util.spec_from_file_location("bench_transcription", REPOSITORY / "scripts"
                                                    / "bench-transcription.py")
bench = importlib.util.module_from_spec(BENCH_SPEC)
sys.modules["bench_transcription"] = bench
BENCH_SPEC.loader.exec_module(bench)

SEPARATION = ("separate-stems", "curate-stems", "separate-vocals", "separate-drums", "separate-others")
GPU_STAGES = {"separate-stems", "separate-vocals", "separate-drums", "separate-others", "transcribe-audio",
              "transcribe-piano-stem", "transcribe-track"}
SALAMANDER = Path("piano") / "salamander-grand-piano-v3" / "SalamanderGrandPianoV3.sfz"
SAMPLE_RATE = 48000


@dataclass(frozen=True)
class Clip:
    name: str
    instrument: str
    make_audio: Callable[[Path], Path]
    load_reference: Callable[[], bench.Reference]


# --- Synthetic piano: 2 pieces written note by note, so the reference is exact ---

def chorale_notes() -> list[tuple[float, float, int, int]]:
    """A 4-voice chorale in C major at 72 quarter notes per minute, a chord per beat with the melody on top."""
    progression = [(60, 64, 67, 72), (57, 64, 69, 72), (53, 65, 69, 72), (55, 62, 67, 71), (60, 64, 67, 76),
                   (57, 60, 64, 69), (50, 62, 65, 69), (55, 62, 65, 71), (52, 64, 67, 72), (53, 65, 69, 74),
                   (55, 64, 67, 72), (55, 62, 65, 71)]
    beat = 60 / 72
    notes = []
    for index in range(48):
        chord = progression[index % len(progression)]
        start = index * beat
        for voice, pitch in enumerate(chord):
            notes.append((start, start + beat * 0.95, pitch - (12 if voice == 0 else 0), 70 + 8 * (voice == 3)))
    return notes


def arpeggio_notes() -> list[tuple[float, float, int, int]]:
    """Left-hand arpeggios in eighths and a right-hand melody in quarters, G minor at 100 quarter notes per minute."""
    chords = [(43, 50, 55, 58), (48, 51, 55, 60), (50, 54, 57, 62), (43, 50, 55, 58), (39, 46, 51, 55),
              (36, 43, 48, 51), (38, 45, 50, 54), (43, 50, 55, 58)]
    melody = [70, 72, 74, 72, 70, 69, 67, 69, 70, 74, 72, 70, 69, 66, 67, 69,
              70, 72, 74, 75, 74, 72, 70, 69, 67, 69, 70, 69, 67, 66, 67, 67]
    beat = 60 / 100
    notes = []
    for bar in range(len(melody) // 4 * 2):
        chord = chords[bar % len(chords)]
        for eighth in range(8):
            start = (bar * 4 + eighth / 2) * beat
            pitch = chord[(0, 1, 2, 3, 2, 1, 2, 3)[eighth]]
            notes.append((start, start + beat * 0.45, pitch, 55))
        for quarter in range(4):
            start = (bar * 4 + quarter) * beat
            notes.append((start, start + beat * 0.9, melody[(bar * 4 + quarter) % len(melody)], 82))
    return notes


def write_midi(notes: list[tuple[float, float, int, int]], path: Path) -> None:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=500000))
    events = sorted([(start, 1, pitch, velocity) for start, _, pitch, velocity in notes]
                    + [(end, 0, pitch, 0) for _, end, pitch, _ in notes])
    now = 0
    for seconds, is_on, pitch, velocity in events:
        tick = round(mido.second2tick(seconds, 480, 500000))
        track.append(mido.Message("note_on" if is_on else "note_off", note=pitch, velocity=velocity,
                                  time=tick - now))
        now = tick
    midi.save(str(path))


def synthetic_piano(name: str, notes_of: Callable[[], list]) -> Clip:
    def make_audio(folder: Path) -> Path:
        midi_path, wav_path = folder / f"{name}.mid", folder / f"{name}.wav"
        write_midi(notes_of(), midi_path)
        sfz = Path(os.environ["ZAPADA_SOUNDS_DIR"]) / SALAMANDER
        subprocess.run(["sfizz_render", "--sfz", str(sfz), "--midi", str(midi_path), "--wav", str(wav_path),
                        "-s", str(SAMPLE_RATE)], check=True, capture_output=True)
        return wav_path

    def load_reference() -> bench.Reference:
        return bench.reference_from_rows([(start, end, float(pitch)) for start, end, pitch, _ in notes_of()])
    return Clip(name, "piano", make_audio, load_reference)


def dataset_clip(name: str, instrument: str, audio: Path, load_reference: Callable[[], bench.Reference]) -> Clip:
    return Clip(name, instrument, lambda folder: audio, load_reference)


def build_clips(sets: Path) -> list[Clip]:
    guitar = sets / "guitar-techs" / "extracted" / "P3_music"
    urmp, vocadito = sets / "urmp", sets / "vocadito"
    return [
        synthetic_piano("piano-chorale", chorale_notes),
        synthetic_piano("piano-arpeggios", arpeggio_notes),
        *(dataset_clip(f"guitar-{take}", "guitar", guitar / "audio" / "micamp" / f"micamp_{take}.wav",
                       lambda take=take: bench.read_string_midi(guitar / "midi" / f"midi_{take}.mid"))
          for take in ("01", "02")),
        *(dataset_clip(f"violin-{piece}", "violin", urmp / folder / f"AuSep_1_vn_{piece}.wav",
                       lambda folder=folder, piece=piece: bench.read_onset_hz_duration(
                           urmp / folder / f"Notes_1_vn_{piece}.txt"))
          for folder, piece in (("02_Sonata_vn_vn", "02_Sonata"), ("01_Jupiter_vn_vc", "01_Jupiter"))),
        *(dataset_clip(f"voice-{number}", "voice", vocadito / "Audio" / f"vocadito_{number}.wav",
                       lambda number=number: bench.read_onset_hz_duration(
                           bench.vocadito_notes(vocadito, number, 1), ","))
          for number in ("1", "10")),
    ]


# --- Running the app's stages ---

def run_stage(arguments: list[str], gpu_lock: Path | None, log: Path) -> float:
    """Runs `zapada-studio <arguments>` and returns its seconds; GPU stages wait for the lock."""
    command = [sys.executable, "-m", "zapada", *arguments]
    if arguments[0] in GPU_STAGES and gpu_lock is not None:
        command = ["flock", str(gpu_lock), *command]
    started = time.monotonic()
    with log.open("a", encoding="utf-8") as output:
        output.write(f"$ {' '.join(command)}\n")
        output.flush()
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(arguments[:1])} failed ({result.returncode}), see {log}")
    return time.monotonic() - started


def cut_audio(source: Path, target: Path, seconds: float) -> None:
    audio, rate = soundfile.read(str(source), always_2d=True)
    soundfile.write(str(target), audio[: int(seconds * rate)], rate)


def cut_reference(reference: bench.Reference, seconds: float) -> bench.Reference:
    keep = reference.intervals[:, 0] < seconds
    intervals = reference.intervals[keep].copy()
    intervals[:, 1] = np.minimum(intervals[:, 1], seconds)
    return bench.Reference(intervals, reference.pitches[keep])


def read_notes(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["notes"]


def part_audio_file(paths: WorkPaths, track: str) -> Path:
    curated = read_curated_tracks(paths.curation_file)
    unit = curated.unit(track) if curated is not None else None
    return paths.stems_dir / unit.file if unit is not None else paths.stem_file(track)


def describe_parts(paths: WorkPaths) -> dict:
    """The SW tracks the curation kept, the units of "other", the parts with sound (what transcribe-tracks reads) and
    the part the app takes as a solo instrument (parts.solo_part), if any."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    curation = read_stem_curation(paths.curation_file)
    curated = read_curated_tracks(paths.curation_file)
    parts = available_parts(paths.root)
    audible = sounding_parts(parts)
    return {
        "levels_db": {name: round(level, 1) for name, level in curation.levels.items()} if curation else {},
        "kept_sw": [name for name in stems.STEMS_FROM_MIX if curation is None or curation.is_kept(name)],
        "drums": curation.drums_kind if curation and curation.is_kept("drums") else "",
        "units": [f"{unit.key}={unit.instrument}" for unit in curated.all_units()] if curated else [],
        "split": list(manifest.split_sources) if manifest else [],
        "parts": [{"track": part.track, "instrument": part.instrument, "reason": part.reason} for part in parts],
        "audible": [{"track": part.track, "instrument": part.instrument} for part in audible],
        "solo": next((part.track for part in parts if part.is_solo), ""),
    }


def transcribe_part(paths: WorkPaths, track: str, instrument: str, from_mix: bool, gpu_lock: Path | None,
                    log: Path) -> tuple[list[dict], float]:
    """The notes of a part from its track or from the mix (see the module)."""
    if track == stems.PIANO_STEM:
        stage = "transcribe-audio" if from_mix else "transcribe-piano-stem"
        seconds = run_stage([stage, str(paths.root)], gpu_lock, log)
        return read_notes(paths.notes_file("audio" if from_mix else PIANO_STEM_SOURCE)), seconds
    copy = paths.root.with_name(paths.root.name + ("-mix" if from_mix else "-track"))
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(paths.root, copy)
    work = WorkPaths(copy)
    if from_mix:
        audio, rate = soundfile.read(str(work.audio_file), always_2d=True)
        soundfile.write(str(part_audio_file(work, track)), audio, rate, format="FLAC")
    else:
        # Without audio.wav the app reads the separated track even for a solo instrument (it reads the mix otherwise).
        work.audio_file.unlink()
    seconds = run_stage(["transcribe-track", str(work.root), "--track", track, "--instrument", instrument], gpu_lock,
                        log)
    source = f"track-{track.replace('/', '-')}"
    return read_notes(work.notes_file(source)), seconds


def measure_clip(clip: Clip, output: Path, seconds: float, gpu_lock: Path | None) -> dict:
    folder = output / clip.name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    log = folder / "stages.log"
    clipped = folder / "clip.wav"
    cut_audio(clip.make_audio(folder), clipped, seconds)
    paths = WorkPaths(folder / "work")
    times = {"fetch": run_stage(["fetch", str(clipped), str(paths.root), "--title", clip.name, "--audio-only",
                                 "--no-lyrics"], gpu_lock, log)}
    for stage in SEPARATION:
        times[stage] = round(run_stage([stage, str(paths.root)], gpu_lock, log), 1)
    report: dict = {"clip": clip.name, "expected": clip.instrument, "seconds": seconds, "times": times,
                    **describe_parts(paths)}
    audible = report["audible"]
    report["is_single_part"] = len(audible) == 1
    reference = cut_reference(clip.load_reference(), seconds)
    candidates = audible or [{"track": "other", "instrument": "roll"}]
    report["transcriptions"] = []
    for part in candidates[:3]:
        for from_mix in (False, True):
            notes, elapsed = transcribe_part(paths, part["track"], part["instrument"], from_mix, gpu_lock, log)
            scores = bench.score_notes(reference, notes)
            report["transcriptions"].append({"track": part["track"], "instrument": part["instrument"],
                                             "from": "mix" if from_mix else "track", "seconds": round(elapsed, 1),
                                             **{key: round(float(value), 3) for key, value in scores.items()}})
    return report


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("sets", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=float, default=40.0)
    parser.add_argument("--only", default="")
    parser.add_argument("--gpu-lock", type=Path, default=os.environ.get("ZAPADA_GPU_LOCK") or None)
    parsed = parser.parse_args(arguments)
    only = {name for name in parsed.only.split(",") if name}
    parsed.output.mkdir(parents=True, exist_ok=True)
    results = []
    for clip in build_clips(parsed.sets):
        if only and clip.name not in only:
            continue
        try:
            report = measure_clip(clip, parsed.output, parsed.seconds, parsed.gpu_lock)
        except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
            report = {"clip": clip.name, "error": str(error)}
        results.append(report)
        (parsed.output / "report.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
