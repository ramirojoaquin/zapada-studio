"""Obras de prueba para el mezclador: pistas sintéticas con su manifiesto y, si se pide, un video corto."""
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


def write_impulses(path: Path, seconds: float, every: float, rate: int = RATE) -> None:
    """Un impulso de un cuadro cada `every` segundos: sirve para medir dónde cae cada muestra de la obra."""
    signal = np.zeros(int(seconds * rate), dtype=np.float32)
    signal[::int(every * rate)] = 0.9
    soundfile.write(str(path), np.stack([signal, signal], axis=1), rate, subtype="FLOAT")


def make_mix_work(root: Path, seconds: float = 8.0, tones: dict[str, float] | None = None,
                  work_id: str = "obra-prueba", with_video: bool = False) -> WorkPaths:
    """Carpeta de obra con obra.json, las pistas en Transcripcion/stems y su manifiesto."""
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    entries = []
    for name, frequency in (tones or TONES).items():
        write_tone(paths.stems_dir / f"{name}.wav", frequency, seconds)
        entries.append(StemEntry(name, f"{name}.wav", "prueba", -20.0))
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=RATE, stems=entries))
    document = {"version": 1, "id": work_id, "title": "Prueba", "duration": seconds}
    if with_video:
        video = root / "Video" / "proxy.mkv"
        video.parent.mkdir()
        make_video(video, seconds)
        document["proxy"] = str(video)
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    return paths


def make_video(path: Path, seconds: float) -> None:
    """Video chico all-intra (saltos exactos y rápidos) con audio, como el proxy de una obra."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=25:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={RATE}:duration={seconds}",
         "-c:v", "libx264", "-g", "1", "-preset", "ultrafast", "-c:a", "flac", "-shortest", str(path)],
        check=True)
