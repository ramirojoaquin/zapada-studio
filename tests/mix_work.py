"""Test works for the mixer: synthetic tracks with their manifest and, if requested, a short video."""
import json
import subprocess
from pathlib import Path

import numpy as np
import soundfile

from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.work import WorkPaths

RATE = 44100
TONES = {"vocals": 220.0, "bass": 110.0, "guitar": 330.0}


def write_tone(path: Path, frequency: float, seconds: float, rate: int = RATE) -> None:
    t = np.arange(int(seconds * rate)) / rate
    tone = (0.2 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), rate, subtype="FLOAT")


def make_mix_work(root: Path, seconds: float = 8.0, tones: dict[str, float] | None = None,
                  work_id: str = "work-test", with_video: bool = False) -> WorkPaths:
    """Work folder with work.json, its original audio (the sum of the tracks), the tracks in Transcription/stems and
    their manifest."""
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    entries = []
    for name, frequency in (tones or TONES).items():
        write_tone(paths.stems_dir / f"{name}.wav", frequency, seconds)
        entries.append(StemEntry(name, f"{name}.wav", "test", -20.0))
    original = sum(soundfile.read(str(paths.stems_dir / entry.file), dtype="float32")[0] for entry in entries)
    soundfile.write(str(paths.audio_file), original, RATE, subtype="FLOAT")
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=RATE, stems=entries))
    document = {"version": 1, "id": work_id, "title": "Test", "duration": seconds}
    if with_video:
        video = root / "Video" / "proxy.mkv"
        video.parent.mkdir()
        make_video(video, seconds)
        document["proxy"] = str(video)
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    return paths


def make_video(path: Path, seconds: float) -> None:
    """Small all-intra video (exact and fast seeks) with audio, like a work's proxy."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=25:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={RATE}:duration={seconds}",
         "-c:v", "libx264", "-g", "1", "-preset", "ultrafast", "-c:a", "flac", "-shortest", str(path)],
        check=True)


def mark_separation_done(paths) -> None:
    """The outputs of every separation step, as if the work had been separated and transcribed from its tracks."""
    from zapada.works import pipeline

    for stage in (*pipeline.SEPARATION_STAGES, pipeline.LYRICS_STAGE, pipeline.TRACKS_TRANSCRIPTION_STAGE):
        for output in pipeline.stage_files(paths, stage)[0]:
            if not output.exists():
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text('{"heads": []}' if output == paths.curation_file else "{}", encoding="utf-8")
