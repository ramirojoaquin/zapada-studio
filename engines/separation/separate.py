"""Separa los instrumentos de una obra con audio-separator (corre en el entorno de <ruta local>).

Dos comandos:
  chain <audio> <carpeta-pistas>     BS-Roformer-SW sobre la mezcla (voz, batería, bajo, guitarra, piano, otros), el
                                     modelo de karaoke sobre la voz (voz principal y coros) y DrumSep sobre la batería
                                     (bombo, caja, toms, hi-hat, ride, crash). Escribe las pistas FLAC y stems.json.
  excerpt <audio> <inicio> <segundos> <salida.json>
                                     Solo BS-Roformer-SW sobre un tramo corto y la energía de cada pista (la
                                     comprobación de piano solo de la detección del modo).

Cada modelo se carga una sola vez y los tres corren uno tras otro (la GPU de 8 GB se comparte, no caben dos
a la vez). Antes de cargar nada se mira la memoria libre de la GPU y, si no alcanza, el trabajo falla con un error
claro: nunca se toca un proceso ajeno. El avance sale por el protocolo de piano_lab.progress, en bloques del modelo.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from importlib import metadata
from pathlib import Path

import numpy as np
import soundfile

from piano_lab.device import CPU, read_preference
from piano_lab.errors import CodedError, run_cli
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.stems import (
    SILENCE_DBFS, STEM_FORMAT, STEMS_FROM_DRUMS, STEMS_FROM_MIX, STEMS_FROM_VOCALS, StemEntry, StemsManifest,
    write_manifest,
)

MODEL_DIR = Path(os.environ.get("PIANO_LAB_SEPARATOR_MODELS", "<ruta local>"))
MIX_MODEL = "BS-Roformer-SW.ckpt"
VOCALS_MODEL = "bs_roformer_karaoke_frazer_becruily.ckpt"
DRUMS_MODEL = "MDX23C-DrumSep-aufr33-jarredou.ckpt"
SAMPLE_RATE = 44100
# Nombre que da cada modelo a sus pistas (en minúsculas) y nombre con el que se guarda en la obra.
MIX_STEM_NAMES = {name: name for name in STEMS_FROM_MIX}
VOCALS_STEM_NAMES = {"vocals": "lead_vocals", "instrumental": "backing_vocals"}
DRUMS_STEM_NAMES = {"kick": "kick", "snare": "snare", "toms": "toms", "hh": "hi_hat", "ride": "ride", "crash": "crash"}
# Memoria de GPU que necesita la separación: pico medido de 4,1 GB sobre lo que ya usaban otros procesos (Se te
# olvida, 229,9 s), más un margen del 20 %; con menos libre no se arranca.
NEEDED_VRAM_MB = 5000
VRAM_SAMPLE_SECONDS = 0.3
GROUP = "separate-stems"
PLAN = (PlannedStep("check-memory", 1, GROUP), PlannedStep("separate-mix", 8, GROUP),
        PlannedStep("separate-vocals", 10, GROUP), PlannedStep("separate-drums", 5, GROUP),
        PlannedStep("write-stems", 1, GROUP))


def free_vram_mb() -> int | None:
    """Memoria libre de la GPU 0 según nvidia-smi; None si no hay GPU NVIDIA que responda."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=20)
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def used_vram_mb() -> int | None:
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=20)
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


class VramPeak:
    """Muestrea la memoria usada de la GPU mientras corre un bloque y guarda el pico sobre la base del inicio.

    Mide lo que usa la GPU entera menos lo que ya había: el pico que le toca a esta separación."""

    def __init__(self) -> None:
        self.baseline = used_vram_mb() or 0
        self.peak = 0
        self._is_running = False
        self._thread = None

    def __enter__(self) -> VramPeak:
        self._is_running = True
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exception) -> None:
        self._is_running = False
        if self._thread is not None:
            self._thread.join()

    def _sample(self) -> None:
        while self._is_running:
            used = used_vram_mb()
            if used is not None:
                self.peak = max(self.peak, used - self.baseline)
            time.sleep(VRAM_SAMPLE_SECONDS)


def require_gpu_memory() -> None:
    """Falla con un error claro si no hay GPU, la app pidió solo CPU o la memoria libre no alcanza."""
    if read_preference() == CPU:
        raise CodedError("separation-no-gpu", "la preferencia de procesador es solo CPU")
    free = free_vram_mb()
    if free is None:
        raise CodedError("separation-no-gpu", "nvidia-smi no responde")
    if free < NEEDED_VRAM_MB:
        raise CodedError("separation-low-memory", f"libres {free} MB", free_mb=free, needed_mb=NEEDED_VRAM_MB)


class CountedIterable:
    """Envuelve el iterable de un bucle de bloques del modelo para informar cada bloque terminado."""

    def __init__(self, iterable: Iterable, report: Callable[[int, int], None]) -> None:
        self.items = list(iterable)
        self.report = report

    def __iter__(self) -> Iterator:
        total = len(self.items)
        self.report(0, total)
        for position, item in enumerate(self.items, start=1):
            yield item
            self.report(position, total)

    def __len__(self) -> int:
        return len(self.items)


def route_block_progress(on_block: Callable[[int, int], None]) -> None:
    """Redirige el tqdm del separador MDXC (un paso por bloque del modelo) al protocolo de progreso."""
    from audio_separator.separator.architectures import mdxc_separator
    mdxc_separator.tqdm = lambda iterable: CountedIterable(iterable, on_block)


def build_separator(output_dir: Path):
    from audio_separator.separator import Separator
    return Separator(model_file_dir=str(MODEL_DIR), output_dir=str(output_dir), output_format=STEM_FORMAT.upper(),
                     sample_rate=SAMPLE_RATE, normalization_threshold=1.0, log_level=logging.WARNING)


def separate_with(model_name: str, audio: Path, output_dir: Path, names: dict[str, str]) -> dict[str, Path]:
    """Corre un modelo y devuelve {nombre en la obra: archivo}; falla si el modelo no entregó alguna pista esperada."""
    separator = build_separator(output_dir)
    separator.load_model(model_filename=model_name)
    separator.separate(str(audio), custom_output_names=dict(names))
    produced = {target: output_dir / f"{target}.{STEM_FORMAT}" for target in names.values()}
    missing = [target for target, path in produced.items() if not path.is_file()]
    if missing:
        raise CodedError("separation-failed", f"{model_name} no entregó {', '.join(missing)}")
    return produced


def rms_dbfs(path: Path) -> float:
    """Nivel RMS de la pista (todos los canales) en dBFS; SILENCE_DBFS si es silencio del todo."""
    samples, _ = soundfile.read(str(path), dtype="float32", always_2d=True)
    energy = float(np.mean(np.square(samples, dtype=np.float64)))
    return round(10 * math.log10(energy), 2) if energy > 0 else SILENCE_DBFS


def package_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def run_model(reporter: ProgressReporter, step: str, model_name: str, audio: Path, output_dir: Path,
              names: dict[str, str], timings: dict[str, float]) -> dict[str, Path]:
    with reporter.step(step):
        route_block_progress(lambda done, total: reporter.update(step, done, total, "blocks"))
        started = time.perf_counter()
        produced = separate_with(model_name, audio, output_dir, names)
        timings[step] = round(time.perf_counter() - started, 1)
    return produced


def run_chain(audio: Path, stems_dir: Path) -> int:
    reporter = ProgressReporter()
    reporter.plan(PLAN)
    reporter.device("separate-mix", "gpu")
    with reporter.step("check-memory"):
        require_gpu_memory()
    stems_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix=".separating-", dir=stems_dir))
    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        with VramPeak() as vram:
            mix = run_model(reporter, "separate-mix", MIX_MODEL, audio, work_dir, MIX_STEM_NAMES, timings)
            vocals = run_model(reporter, "separate-vocals", VOCALS_MODEL, mix["vocals"], work_dir,
                               VOCALS_STEM_NAMES, timings)
            drums = run_model(reporter, "separate-drums", DRUMS_MODEL, mix["drums"], work_dir, DRUMS_STEM_NAMES,
                              timings)
        with reporter.step("write-stems"):
            manifest = collect_manifest(stems_dir, work_dir, [(mix, MIX_MODEL), (vocals, VOCALS_MODEL),
                                                              (drums, DRUMS_MODEL)], timings, vram.peak)
            write_manifest(stems_dir / "stems.json", manifest)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    print(f"Separación: {time.perf_counter() - started:.1f} s en total, tiempos por modelo {timings}, "
          f"pico de GPU {vram.peak} MB", file=sys.stderr)
    return 0


def collect_manifest(stems_dir: Path, work_dir: Path, produced: list[tuple[dict[str, Path], str]],
                     timings: dict[str, float], peak_vram_mb: float) -> StemsManifest:
    """Mueve las pistas de la carpeta de trabajo a la definitiva y arma el manifiesto con el nivel de cada una."""
    manifest = StemsManifest(SAMPLE_RATE, timings_seconds=timings, peak_vram_mb=float(peak_vram_mb),
                             versions={"audio-separator": package_version("audio-separator")})
    for stems, model_name in produced:
        manifest.models[model_name] = ",".join(stems)
        for name, path in stems.items():
            target = stems_dir / path.name
            path.replace(target)
            manifest.stems.append(StemEntry(name, target.name, model_name, rms_dbfs(target)))
    return manifest


def run_excerpt(audio: Path, start: float, seconds: float, output: Path) -> int:
    """BS-Roformer-SW sobre un tramo y la energía (suma de cuadrados) de cada pista, para decidir piano solo.
    Si falta GPU o memoria avisa el error con el protocolo: quien lo llamó (detect_mode) lo conserva."""
    try:
        require_gpu_memory()
    except CodedError as error:
        ProgressReporter().fail("check-stems", error.info)
        raise
    with tempfile.TemporaryDirectory(prefix="piano-lab-excerpt-") as scratch:
        scratch_dir = Path(scratch)
        info = soundfile.info(str(audio))
        first = int(start * info.samplerate)
        samples, rate = soundfile.read(str(audio), start=first, frames=int(seconds * info.samplerate),
                                       dtype="float32", always_2d=True)
        excerpt = scratch_dir / "excerpt.wav"
        soundfile.write(str(excerpt), samples, rate)
        started = time.perf_counter()
        produced = separate_with(MIX_MODEL, excerpt, scratch_dir / "stems", MIX_STEM_NAMES)
        energy = {}
        for name, path in produced.items():
            stem, _ = soundfile.read(str(path), dtype="float32", always_2d=True)
            energy[name] = float(np.sum(np.square(stem, dtype=np.float64)))
        output.write_text(json.dumps({"energy": energy, "seconds": round(time.perf_counter() - started, 1)}),
                          encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Separación de instrumentos")
    commands = parser.add_subparsers(dest="command", required=True)
    chain = commands.add_parser("chain")
    chain.add_argument("audio", type=Path)
    chain.add_argument("stems_dir", type=Path)
    excerpt = commands.add_parser("excerpt")
    excerpt.add_argument("audio", type=Path)
    excerpt.add_argument("start", type=float)
    excerpt.add_argument("seconds", type=float)
    excerpt.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "chain":
        return run_chain(args.audio, args.stems_dir)
    return run_excerpt(args.audio, args.start, args.seconds, args.output)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
