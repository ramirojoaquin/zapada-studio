"""Proxy de Optimizar (TRK-07): la mezcla de la configuración actual (ganancias de las pistas, velocidad, transposición
y modo) renderizada a un archivo, para que reproducirla cueste lo que cuesta leer un archivo. Sin Qt.

El archivo vive en la carpeta de proxies (`zapada.works.work.mix_proxy_path`), con el id de la obra y una clave de la
configuración en el nombre: `<id>-mix-<clave>.flac`. La clave cambia con cualquier cosa que cambie el sonido (y con el manifiesto de las
pistas), así un proxy nunca suena con otra configuración. El render usa el mismo pipeline que la mezcla en vivo
(el mismo R3 y las mismas opciones) desde el principio de la obra; el resultado dura la obra dividida por la
velocidad.

Uso (lo encola la app como trabajo de CPU): python -m zapada.audio.mix_proxy <carpeta-obra> --output <archivo>
--speed 0.8 --pitch 0 [--coupled] --gain voces=1.0 --gain bajo=0.5 ... [--pan voces=-0.3 ...] [--eq bajo=<json> ...]"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from zapada.audio.equalizer import EqChain, chain_from_text, chain_to_text
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.track_mix import open_sources
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.separation.curated_tracks import CuratedTracks, read_curated_tracks
from zapada.separation.stems import OTHERS_STEM, StemsManifest, read_manifest
from zapada.transcription.section_split import line_files, section_of
from zapada.transcription.track_notes import read_tracks_manifest
from zapada.works.pipeline import MIX_PROXY_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

STAGE_ID = MIX_PROXY_STAGE
RENDER_STEP = "render-mix"
RENDER_BLOCK_FRAMES = 16384
PROXY_SUBTYPE = "PCM_24"
KEY_LENGTH = 12
GAIN_DIGITS = 4


def proxy_key(gains: dict[str, float], speed: float, pitch_semitones: float, is_coupled: bool,
              manifest_stamp: int, pans: dict[str, float] | None = None,
              eqs: dict[str, EqChain] | None = None) -> str:
    """Clave de la configuración: ganancias (redondeadas), panoramas (solo los que no están al centro, así las claves
    de las mezclas sin panorama no cambian), ecualizadores (solo los que no son planos), velocidad, transposición, modo y la fecha del manifiesto."""
    payload = {"gains": {name: round(gain, GAIN_DIGITS) for name, gain in sorted(gains.items())},
               "speed": round(speed, 6), "pitch": round(float(pitch_semitones), 4), "coupled": is_coupled, "stems": manifest_stamp}
    off_center = {name: round(pan, GAIN_DIGITS) for name, pan in sorted((pans or {}).items()) if pan != 0.0}
    if off_center:
        payload["pans"] = off_center
    if eqs:
        payload["eqs"] = {name: chain_to_text(chain) for name, chain in sorted(eqs.items()) if chain}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:KEY_LENGTH]


def build_arguments(work_root: Path, output: Path, speed: float, pitch_semitones: float, is_coupled: bool,
                    gains: dict[str, float], pans: dict[str, float] | None = None,
                    eqs: dict[str, EqChain] | None = None) -> list[str]:
    """Argumentos del CLI para encolar el render."""
    return [STAGE_ID, str(work_root), "--output", str(output),
            *mix_arguments(speed, repr(float(pitch_semitones)), is_coupled, gains, pans, eqs)]


def mix_arguments(speed: float, pitch: str, is_coupled: bool, gains: dict[str, float] | None,
                  pans: dict[str, float] | None, eqs: dict[str, EqChain] | None, *, fine_semitones: float | None = None,
                  is_original_audio: bool = False) -> list[str]:
    """The mix options shared by the proxy and the exports (`add_mix_options` reads them back): speed, pitch as the
    command line writes it, fine tuning and the original audio (exports only), and the gain, pan (only the off-center
    ones) and equalizer of each track."""
    arguments = ["--speed", repr(float(speed)), "--pitch", pitch]
    if fine_semitones is not None:
        arguments += ["--fine", repr(float(fine_semitones))]
    if is_coupled:
        arguments.append("--coupled")
    if is_original_audio:
        arguments.append("--original-audio")
    for name, gain in sorted((gains or {}).items()):
        arguments += ["--gain", f"{name}={gain!r}"]
    for name, pan in sorted((pans or {}).items()):
        if pan != 0.0:
            arguments += ["--pan", f"{name}={pan!r}"]
    return arguments + eq_arguments(eqs)


def add_mix_options(parser: argparse.ArgumentParser, *, is_export: bool) -> None:
    """Declares the options `mix_arguments` writes. An export takes the pitch in whole semitones plus `--fine`, and
    `--original-audio`; the proxy takes the whole pitch as one number."""
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--pitch", type=int if is_export else float, default=0)
    if is_export:
        parser.add_argument("--fine", type=float, default=0.0)
        parser.add_argument("--original-audio", action="store_true")
    parser.add_argument("--coupled", action="store_true")
    parser.add_argument("--gain", type=parse_gain, action="append")
    parser.add_argument("--pan", type=parse_gain, action="append")
    parser.add_argument("--eq", type=parse_eq, action="append")


def eq_arguments(eqs: dict[str, EqChain] | None) -> list[str]:
    """Los `--eq pista=<json>` de cada pista con ecualizador (los usan el proxy y la exportación)."""
    arguments: list[str] = []
    for name, chain in sorted((eqs or {}).items()):
        if chain:
            arguments += ["--eq", f"{name}={chain_to_text(chain)}"]
    return arguments


def mix_source_paths(paths: WorkPaths, manifest: StemsManifest, curated: CuratedTracks | None,
                     line_files: dict[str, str] | None = None) -> dict[str, str]:
    """Archivo de cada fuente de la mezcla: las pistas del manifiesto que están en disco y, si la obra tiene curación de
    Otros, sus unidades y cabezas plegadas (las que suenan por diferencia, docs/formats.md), y las líneas de cada
    sección (`line_files`, de section_split.line_files) cuya sección está. Lo usan la mezcla en vivo y el render del
    proxy."""
    files = {stem.name: paths.stems_dir / stem.file for stem in manifest.stems}
    files = {name: path for name, path in files.items() if path.is_file()}
    if curated is not None and OTHERS_STEM in files:
        files.update({name: paths.stems_dir / file for name, file in curated.source_files().items()})
    files.update({line: paths.root / file for line, file in (line_files or {}).items()
                  if section_of(line) in files and (paths.root / file).is_file()})
    return {name: str(path) for name, path in files.items()}


def parse_gain(text: str) -> tuple[str, float]:
    """Un `pista=valor` de --gain o de --pan."""
    name, separator, value = text.partition("=")
    if not separator or not name:
        raise argparse.ArgumentTypeError(f"valor inválido: {text!r} (se espera pista=valor)")
    return name, float(value)


def parse_eq(text: str) -> tuple[str, EqChain]:
    """Un `pista=<json>` de --eq."""
    name, separator, value = text.partition("=")
    if not separator or not name:
        raise argparse.ArgumentTypeError(f"valor inválido: {text!r} (se espera pista=json)")
    try:
        return name, chain_from_text(value)
    except CodedError as error:
        raise argparse.ArgumentTypeError(f"ecualizador inválido en {text!r}: {error.info.detail}") from error


def render_proxy(work_root: Path, output: Path, speed: float, pitch_semitones: float, is_coupled: bool,
                 gains: dict[str, float], reporter: ProgressReporter, pans: dict[str, float] | None = None,
                 eqs: dict[str, EqChain] | None = None) -> None:
    """Renderiza la mezcla a un temporal junto a `output` y lo renombra al terminar; un corte no deja nada a medias."""
    import soundfile

    paths = WorkPaths(work_root)
    manifest = read_manifest(paths.stems_manifest_file)
    sources = open_sources(mix_source_paths(paths, manifest, read_curated_tracks(paths.curation_file),
                                            line_files(read_tracks_manifest(paths))), manifest.sample_rate)
    total = max((source.frames for source in sources.values()), default=0)
    pipeline = MixPipeline(sources, manifest.sample_rate, total, speed, pitch_semitones, is_coupled, gains,
                          pans=pans, eqs=eqs)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.part")
    total_seconds = total / manifest.sample_rate
    try:
        with soundfile.SoundFile(str(temporary), "w", manifest.sample_rate, 2, PROXY_SUBTYPE, format="FLAC") as target:
            write_mix_range(pipeline, target, 0, total, lambda seconds: reporter.update(
                RENDER_STEP, min(seconds, total_seconds), total_seconds, "seconds"))
        temporary.replace(output)
    finally:
        pipeline.close()
        temporary.unlink(missing_ok=True)


def write_mix_range(pipeline: MixPipeline, target, start_frame: int, end_frame: int,
                    report_seconds: Callable[[float], None]) -> None:
    """Escribe en `target` (un soundfile abierto) el tramo de la obra de `start_frame` a `end_frame` a la velocidad
    del pipeline: dura exactamente el tramo dividido por la velocidad (su cuadro p es la muestra start + p *
    velocidad de la obra). `report_seconds` recibe la posición de la obra ya escrita, en segundos. Lo usan el proxy
    de Optimizar y la exportación de video, así suenan igual."""
    pipeline.seek(start_frame)
    remaining = round((end_frame - start_frame) / pipeline.speed)
    while remaining > 0:
        block = pipeline.read(min(RENDER_BLOCK_FRAMES, remaining))
        target.write(np.ascontiguousarray(block.T))
        remaining -= block.shape[1]
        report_seconds(pipeline.media_frame() / pipeline.sample_rate)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=STAGE_ID, description="Renderiza la mezcla actual de las pistas a un proxy")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    add_mix_options(parser, is_export=False)
    options = parser.parse_args(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(RENDER_STEP)])

    def render() -> None:
        reporter.start(RENDER_STEP)
        render_proxy(options.work_root, options.output, options.speed, float(options.pitch), options.coupled,
                     dict(options.gain or []), reporter, dict(options.pan or []), dict(options.eq or []))
        reporter.done(RENDER_STEP)

    return run_cancellable_job(render, reporter, lambda: RENDER_STEP, f"the mix proxy {options.output}",
                               lambda error: ErrorInfo("mix-proxy-write-failed", {"path": str(options.output)},
                                                       str(error)))


if __name__ == "__main__":
    sys.exit(main())
