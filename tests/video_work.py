"""Test works for the video export: synthetic tracks (voice, bass and piano), audio.wav, piano and bass notes,
and a short background video if requested; with `with_song`, also the drums with their hits, the voice with its
curve and the lyrics (the song viewers). Used by the tests and by the measurement in docs/app.md."""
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
    """An arpeggio with both hands that lasts the whole work: falling notes and keys that light up on every frame."""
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
    """Hi-hat eighth notes with kick on 1 and 3 and snare on 2 and 4 (GM notes, like those of `transcribe-track`)."""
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
    """A verse of 3 words ("la", "lu" and "li", the last at 1.4 s) every 2 seconds, with the times of the voice
    notes; the verses are kept whole even if they go past the end of the audio, and there are 3 words so that the line
    rule
    (`arrange_lines`) does not join them."""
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
    """Separated work with piano and bass notes; `stage` are the viewers of view.json (the piano by default)."""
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
    # Usage: python tests/video_work.py <folder> <seconds> [--video] [--song]: the test work of the measurement; with
    # --song, the stage is the karaoke and the drums.
    is_song = "--song" in sys.argv
    make_video_work(Path(sys.argv[1]), float(sys.argv[2]), with_video="--video" in sys.argv,
                    stage=[{"viewer": "karaoke", "part": ""}, {"viewer": "drum-kit", "part": "drums"}] if is_song
                    else [{"viewer": "piano", "part": ""}, {"viewer": "tablature", "part": "bass"}], with_song=is_song)
