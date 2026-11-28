"""Fusion de video y audio en midi/fused.*. Contrato en docs/formats.md.

El video se renderiza desde un MIDI, asi que manda para saber que notas existen y
su altura. El audio (Transkun) aporta el tiempo fino, la velocidad y el pedal.
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from piano_lab.hands import split_hands
from piano_lab.notes_io import apply_saved_hands, read_notes_file, write_midi_file, write_notes_file
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.work import load_work

OFFSET_SEARCH_SECONDS = 0.5
OFFSET_BIN_SECONDS = 0.005
OFFSET_REFINE_SECONDS = 0.03
FUSION_TOLERANCE_SECONDS = 0.12
STATS_TOLERANCE_SECONDS = 0.05
END_TOLERANCE_SECONDS = 0.3
MIN_NOTE_SECONDS = 0.02
GROUP = "fuse"
PLAN = (PlannedStep("read-notes", 1, GROUP), PlannedStep("estimate-offset", 2, GROUP),
        PlannedStep("fuse-notes", 2, GROUP), PlannedStep("write-notes", 1, GROUP))


def group_by_pitch(notes: list[dict]) -> dict[int, list[int]]:
    groups: dict[int, list[int]] = defaultdict(list)
    for index, note in enumerate(notes):
        groups[note["pitch"]].append(index)
    return groups


def estimate_audio_offset(video_notes: list[dict], audio_notes: list[dict]) -> float:
    """Segundos que el audio se retrasa respecto del video: moda de las diferencias de inicio de igual altura."""
    audio_groups = group_by_pitch(audio_notes)
    differences: list[float] = []
    for pitch, video_indexes in group_by_pitch(video_notes).items():
        audio_starts = np.sort([audio_notes[i]["start"] for i in audio_groups.get(pitch, [])])
        if len(audio_starts) == 0:
            continue
        for index in video_indexes:
            start = video_notes[index]["start"]
            low = np.searchsorted(audio_starts, start - OFFSET_SEARCH_SECONDS)
            high = np.searchsorted(audio_starts, start + OFFSET_SEARCH_SECONDS)
            differences.extend((audio_starts[low:high] - start).tolist())
    if not differences:
        raise ValueError("No hay notas de igual altura entre video y audio para estimar el desfase")
    values = np.array(differences)
    edges = np.arange(-OFFSET_SEARCH_SECONDS, OFFSET_SEARCH_SECONDS + OFFSET_BIN_SECONDS, OFFSET_BIN_SECONDS)
    counts, _ = np.histogram(values, bins=edges)
    smoothed = np.convolve(counts, np.ones(5), mode="same")
    peak = edges[int(np.argmax(smoothed))] + OFFSET_BIN_SECONDS / 2
    near_peak = values[np.abs(values - peak) <= OFFSET_REFINE_SECONDS]
    return float(np.median(near_peak))


def match_notes(video_notes: list[dict], audio_notes: list[dict], offset: float,
                tolerance: float) -> list[tuple[int, int]]:
    """Pares (video, audio) uno a uno de igual altura, con los inicios a menos de tolerance tras el desfase."""
    audio_groups = group_by_pitch(audio_notes)
    pairs: list[tuple[int, int]] = []
    for pitch, video_indexes in group_by_pitch(video_notes).items():
        candidates = []
        for video_index in video_indexes:
            for audio_index in audio_groups.get(pitch, []):
                gap = abs(audio_notes[audio_index]["start"] - offset - video_notes[video_index]["start"])
                if gap <= tolerance:
                    candidates.append((gap, video_index, audio_index))
        used_video: set[int] = set()
        used_audio: set[int] = set()
        for _, video_index, audio_index in sorted(candidates):
            if video_index not in used_video and audio_index not in used_audio:
                used_video.add(video_index)
                used_audio.add(audio_index)
                pairs.append((video_index, audio_index))
    return pairs


@dataclass(frozen=True)
class AgreementStats:
    offset: float
    video_count: int
    audio_count: int
    matched_count: int
    precision: float
    recall: float
    start_error_std: float
    end_error_median: float


def compute_agreement(video_notes: list[dict], audio_notes: list[dict], offset: float) -> AgreementStats:
    """Precision (audio acertado) y recall (video encontrado) con inicios a menos de 50 ms."""
    pairs = match_notes(video_notes, audio_notes, offset, STATS_TOLERANCE_SECONDS)
    start_errors = [audio_notes[a]["start"] - offset - video_notes[v]["start"] for v, a in pairs]
    end_errors = [audio_notes[a]["end"] - offset - video_notes[v]["end"] for v, a in pairs]
    return AgreementStats(
        offset=offset,
        video_count=len(video_notes),
        audio_count=len(audio_notes),
        matched_count=len(pairs),
        precision=len(pairs) / len(audio_notes) if audio_notes else 0.0,
        recall=len(pairs) / len(video_notes) if video_notes else 0.0,
        start_error_std=float(np.std(start_errors)) if start_errors else 0.0,
        end_error_median=float(np.median(end_errors)) if end_errors else 0.0,
    )


def resolve_overlaps(notes: list[dict]) -> list[dict]:
    """Recorta el final de cada nota para que no pise el inicio de la siguiente de igual altura."""
    for indexes in group_by_pitch(notes).values():
        ordered = sorted(indexes, key=lambda index: notes[index]["start"])
        for current, following in zip(ordered, ordered[1:]):
            limit = notes[following]["start"] - 0.001
            if notes[current]["end"] > limit:
                notes[current]["end"] = max(limit, notes[current]["start"] + 0.001)
    return notes


def fuse_notes(video_notes: list[dict], audio_notes: list[dict], audio_pedal: list[dict],
               offset: float) -> tuple[list[dict], list[dict], dict]:
    """Notas fusionadas en la linea de tiempo del audio (que coincide con la del video original)."""
    pairs = dict(match_notes(video_notes, audio_notes, offset, FUSION_TOLERANCE_SECONDS))
    matched_velocities = [audio_notes[a]["velocity"] for a in pairs.values() if audio_notes[a]["velocity"]]
    median_velocity = int(np.median(matched_velocities)) if matched_velocities else 64
    fused: list[dict] = []
    audio_end_kept = 0
    for video_index, video_note in enumerate(video_notes):
        video_end = video_note["end"] + offset
        if video_index in pairs:
            audio_note = audio_notes[pairs[video_index]]
            if abs(audio_note["end"] - video_end) <= END_TOLERANCE_SECONDS:
                end = audio_note["end"]
                audio_end_kept += 1
            else:
                end = video_end
            start, velocity = audio_note["start"], audio_note["velocity"]
        else:
            start, end, velocity = video_note["start"] + offset, video_end, median_velocity
        end = max(end, start + MIN_NOTE_SECONDS)
        fused.append({"pitch": video_note["pitch"], "start": start, "end": end, "velocity": velocity, "hand": None})
    summary = {
        "matched": len(pairs),
        "unmatched_video": len(video_notes) - len(pairs),
        "unmatched_audio": len(audio_notes) - len(pairs),
        "audio_end_kept": audio_end_kept,
        "median_velocity": median_velocity,
    }
    fused = resolve_overlaps(fused)
    # Las manos se reparten en orden de inicio y altura, como espera split_hands
    ordered = sorted(fused, key=lambda note: (note["start"], note["pitch"]))
    for note, hand in zip(ordered, split_hands(ordered)):
        note["hand"] = hand
    return fused, audio_pedal, summary


def format_report(stats: AgreementStats, summary: dict) -> str:
    return "\n".join([
        f"Desfase audio-video: {stats.offset * 1000:+.1f} ms (el audio llega despues de que la barra toca la linea)",
        f"Notas: video {stats.video_count}, audio {stats.audio_count}",
        f"Acuerdo a 50 ms: {stats.matched_count} pares; precision del audio {stats.precision:.1%}, "
        f"recall del audio {stats.recall:.1%}; desvio de inicio {stats.start_error_std * 1000:.1f} ms; "
        f"mediana de error de final {stats.end_error_median * 1000:+.1f} ms",
        f"Fusion: {summary['matched']} notas con tiempo y velocidad de audio "
        f"({summary['audio_end_kept']} con final de audio), {summary['unmatched_video']} solo de video "
        f"(velocidad {summary['median_velocity']}), {summary['unmatched_audio']} de audio descartadas",
    ])


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Fusiona midi/video y midi/audio en midi/fused")
    parser.add_argument("work_dir", type=Path, help="carpeta de la obra")
    options = parser.parse_args(arguments)

    paths, _ = load_work(options.work_dir)
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    with reporter.step("read-notes"):
        for source in ("video", "audio"):
            if not paths.notes_file(source).is_file():
                raise FileNotFoundError(f"Falta {paths.notes_file(source)}: corre primero transcribe-{source}")
        video_notes, _ = read_notes_file(paths.notes_file("video"))
        audio_notes, audio_pedal = read_notes_file(paths.notes_file("audio"))

    with reporter.step("estimate-offset"):
        offset = estimate_audio_offset(video_notes, audio_notes)
        stats = compute_agreement(video_notes, audio_notes, offset)
    with reporter.step("fuse-notes"):
        fused, pedal, summary = fuse_notes(video_notes, audio_notes, audio_pedal, offset)
    with reporter.step("write-notes"):
        write_notes_file(paths.notes_file("fused"), "fused", fused, pedal)
        write_midi_file(paths.midi_file("fused"), apply_saved_hands(paths.notes_file("fused"), fused), pedal)
    print(format_report(stats, summary), file=sys.stderr)
    print(f"Listo: {paths.midi_file('fused')} ({len(fused)} notas, {len(pedal)} tramos de pedal)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
