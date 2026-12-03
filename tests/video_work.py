"""Obras de prueba para la exportación de video: pistas sintéticas (voz, bajo y piano), audio.wav, notas del piano
y del bajo, y si se pide un video corto de fondo. Las usan las pruebas y la medición de docs/app.md."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile

from mix_work import RATE, make_mix_work
from zapada.notes_io import write_notes_file
from zapada.work import WorkPaths

TONES = {"vocals": 220.0, "bass": 110.0, "piano": 440.0}


def piano_notes(seconds: float) -> list[dict]:
    """Un arpegio con las 2 manos que dura toda la obra: notas que caen y teclas que se encienden en cada cuadro."""
    notes = []
    step = 0.25
    for index in range(int(seconds / step)):
        start = index * step
        notes.append({"pitch": 60 + (index * 4) % 24, "start": start, "end": start + 0.4, "velocity": 90, "hand": "R"})
        if index % 4 == 0:
            notes.append({"pitch": 36 + (index // 4) % 12, "start": start, "end": start + 0.9, "velocity": 80,
                          "hand": "L"})
    return notes


def bass_notes(seconds: float) -> list[dict]:
    return [{"pitch": 28 + (index * 5) % 15, "start": index * 0.5, "end": index * 0.5 + 0.45, "velocity": 90,
             "hand": None} for index in range(int(seconds / 0.5))]


def make_video_work(root: Path, seconds: float, with_video: bool = False, stage: list[dict] | None = None) -> WorkPaths:
    """Obra separada con notas de piano y de bajo; `stage` son los visores de view.json (por omisión el piano)."""
    paths = make_mix_work(root, seconds, TONES, work_id=root.name, with_video=with_video)
    mixture = sum(soundfile.read(str(paths.stems_dir / f"{name}.wav"), dtype="float32")[0] for name in TONES)
    soundfile.write(str(paths.audio_file), np.asarray(mixture, dtype=np.float32), RATE, subtype="PCM_16")
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    write_notes_file(paths.notes_file("piano-stem"), "piano-stem", piano_notes(seconds), [])
    write_notes_file(paths.notes_file("track-bass"), "track-bass", bass_notes(seconds), [])
    view = {"version": 1, "roll": {"mode": "falling", "lookahead_seconds": 3.0},
            "stage": {"slots": stage if stage is not None else [{"viewer": "piano", "part": ""}],
                      "split_sizes": [3, 2]}}
    (paths.transcription_dir / "view.json").write_text(json.dumps(view), encoding="utf-8")
    return paths


if __name__ == "__main__":
    # Uso: python tests/video_work.py <carpeta> <segundos> [--video]: la obra de prueba de la medición.
    make_video_work(Path(sys.argv[1]), float(sys.argv[2]), with_video="--video" in sys.argv,
                    stage=[{"viewer": "piano", "part": ""}, {"viewer": "tablature", "part": "bass"}])
