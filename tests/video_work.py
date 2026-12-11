"""Obras de prueba para la exportación de video: pistas sintéticas (voz, bajo y piano), audio.wav, notas del piano
y del bajo, y si se pide un video corto de fondo; con `with_song`, también la batería con sus golpes, la voz con su
curva y la letra (los visores de F9c). Las usan las pruebas y la medición de docs/app.md."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile
from mix_work import RATE, make_mix_work

from zapada.transcription.notes_io import write_notes_file
from zapada.works.work import WorkPaths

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


def drum_notes(seconds: float) -> list[dict]:
    """Corcheas de hi-hat con bombo en 1 y 3 y caja en 2 y 4 (notas GM, como las de `transcribe-track`)."""
    notes = []
    for index in range(int(seconds / 0.25)):
        start = index * 0.25
        pieces = [42] + ([36] if index % 4 == 0 else [38] if index % 4 == 2 else [])
        notes += [{"pitch": pitch, "start": start, "end": start + 0.1, "velocity": 100, "hand": None}
                  for pitch in pieces]
    return notes


def vocal_notes(seconds: float) -> list[dict]:
    return [{"pitch": 60 + (index * 2) % 7, "start": index * 1.0, "end": index * 1.0 + 0.8, "velocity": 80,
             "hand": None} for index in range(int(seconds))]


def song_lyrics(seconds: float) -> dict:
    """Un verso de 3 palabras ("la", "lu" y "li", la última a los 1,4 s) cada 2 segundos, con los tiempos de las notas
    de la voz; los versos van completos aunque pasen del final del audio, y son 3 palabras para que la regla de líneas
    (`arrange_lines`) no los una."""
    verses = []
    for verse in range(0, int(seconds), 2):
        words = [{"text": text, "start": second, "end": second + length, "score": 0.9,
                  "syllables": [{"text": text, "start": second, "end": second + length, "interpolated": False}]}
                 for second, length, text in ((float(verse), 0.8, "la"), (verse + 1.0, 0.3, "lu"),
                                              (verse + 1.4, 0.4, "li"))]
        verses.append({"start": words[0]["start"], "end": words[-1]["end"], "words": words})
    return {"version": 1, "alignment": "word", "verses": verses}


def make_video_work(root: Path, seconds: float, with_video: bool = False, stage: list[dict] | None = None,
                    with_song: bool = False) -> WorkPaths:
    """Obra separada con notas de piano y de bajo; `stage` son los visores de view.json (por omisión el piano)."""
    tones = {**TONES, "drums": 80.0} if with_song else TONES
    paths = make_mix_work(root, seconds, tones, work_id=root.name, with_video=with_video)
    mixture = sum(soundfile.read(str(paths.stems_dir / f"{name}.wav"), dtype="float32")[0] for name in tones)
    soundfile.write(str(paths.audio_file), np.asarray(mixture, dtype=np.float32), RATE, subtype="PCM_16")
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    write_notes_file(paths.notes_file("piano-stem"), "piano-stem", piano_notes(seconds), [])
    write_notes_file(paths.notes_file("track-bass"), "track-bass", bass_notes(seconds), [])
    if with_song:
        write_notes_file(paths.notes_file("track-drums"), "track-drums", drum_notes(seconds), [])
        vocals = paths.notes_file("track-vocals")
        write_notes_file(vocals, "track-vocals", vocal_notes(seconds), [])
        document = json.loads(vocals.read_text(encoding="utf-8"))
        document["pitch_curve"] = {"start": 0.0, "step": 0.1,
                                   "midi": [60.0 + (index // 10 * 2) % 7 + 0.3 for index in range(int(seconds * 10))]}
        vocals.write_text(json.dumps(document), encoding="utf-8")
        paths.lyrics_file.parent.mkdir(parents=True, exist_ok=True)
        paths.lyrics_file.write_text(json.dumps(song_lyrics(seconds)), encoding="utf-8")
    view = {"version": 1, "roll": {"mode": "falling", "lookahead_seconds": 3.0},
            "stage": {"slots": stage if stage is not None else [{"viewer": "piano", "part": ""}],
                      "split_sizes": [3, 2]}}
    (paths.transcription_dir / "view.json").write_text(json.dumps(view), encoding="utf-8")
    return paths


if __name__ == "__main__":
    # Uso: python tests/video_work.py <carpeta> <segundos> [--video] [--song]: la obra de prueba de la medición; con
    # --song, el escenario es el karaoke y la batería.
    is_song = "--song" in sys.argv
    make_video_work(Path(sys.argv[1]), float(sys.argv[2]), with_video="--video" in sys.argv,
                    stage=[{"viewer": "karaoke", "part": ""}, {"viewer": "drum-kit", "part": "drums"}] if is_song
                    else [{"viewer": "piano", "part": ""}, {"viewer": "tablature", "part": "bass"}], with_song=is_song)
