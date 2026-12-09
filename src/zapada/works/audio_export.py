"""Exportación de audio (COMP-19): la mezcla actual y/o pistas separadas a WAV de 24 bits, FLAC o MP3, de la obra entera
o del loop. Contrato en docs/formats.md ("Exportación de audio").

La mezcla suena con el mismo cálculo que en vivo, en el proxy de Optimizar y en la exportación de video (`MixPipeline`
y `write_mix_range`): volúmenes, M y S, panorama, ecualizador, velocidad y transposición. Una pista separada sale tal
como se separó (sin volumen, panorama ni ecualizador) con la misma velocidad y transposición.

Uso (lo encola la app como trabajo de CPU): python -m zapada.works.audio_export <carpeta-obra> --output-dir <carpeta>
    --name <nombre> --format wav|flac|mp3 [--mix] [--track <pista> ...] [--start s] [--end s] ...
"""
from __future__ import annotations

import argparse
import logging
import re
import signal
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from zapada.audio.equalizer import EqChain
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.mix_proxy import eq_arguments, parse_eq, parse_gain, write_mix_range
from zapada.audio.track_mix import open_sources
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter
from zapada.separation.stems import read_manifest_or_none
from zapada.works.pipeline import EXPORT_AUDIO_STAGE
from zapada.works.video_export import AudioPlan, ExportRequest, plan_audio
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

STAGE_ID = EXPORT_AUDIO_STAGE
WRITE_STEP = "write-audio"
DEFAULT_FORMAT = "wav"
UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")


@dataclass(frozen=True)
class AudioFormat:
    """Un formato de salida: el contenedor y el subtipo de libsndfile y la extensión del archivo."""

    container: str
    subtype: str
    extension: str


AUDIO_FORMATS = {
    "wav": AudioFormat("WAV", "PCM_24", ".wav"),
    "flac": AudioFormat("FLAC", "PCM_24", ".flac"),
    "mp3": AudioFormat("MP3", "MPEG_LAYER_III", ".mp3"),
}


class AudioExportCancelled(Exception):
    """La exportación se cortó con SIGTERM: no deja el archivo a medio escribir."""


@dataclass
class AudioExportRequest:
    """Lo que pide la persona (o el CLI). Con `gains` en None, el estado de la mezcla sale de obra.json."""

    work_root: Path
    output_dir: Path
    name: str
    audio_format: str = DEFAULT_FORMAT
    is_mix: bool = False
    tracks: tuple[str, ...] = ()
    start_seconds: float | None = None
    end_seconds: float | None = None
    speed: float = 1.0
    pitch_semitones: int = 0
    fine_semitones: float = 0.0
    is_coupled: bool = False
    gains: dict[str, float] | None = None
    pans: dict[str, float] | None = None
    equalizers: dict[str, EqChain] | None = None
    is_original_audio: bool = False


@dataclass(frozen=True)
class AudioOutput:
    """Un archivo por escribir: dónde y qué suena en él."""

    path: Path
    plan: AudioPlan


def safe_name(name: str) -> str:
    """El nombre sin separadores de carpeta ni caracteres de control (nunca vacío)."""
    return UNSAFE_NAME.sub(" ", name).strip(" .") or "zapada"


def available_tracks(paths: WorkPaths) -> tuple[str, ...]:
    """Las pistas separadas de la obra que están en disco (las que se pueden exportar una por una)."""
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return ()
    return tuple(stem.name for stem in manifest.stems if (paths.stems_dir / stem.file).is_file())


def output_path(request: AudioExportRequest, track: str | None = None) -> Path:
    """`<carpeta>/<nombre>.<ext>` para la mezcla y `<carpeta>/<nombre> - <pista>.<ext>` para una pista."""
    extension = AUDIO_FORMATS[request.audio_format].extension
    base = safe_name(request.name)
    stem = base if track is None else f"{base} - {safe_name(track)}"
    return request.output_dir / f"{stem}{extension}"


def plan_outputs(request: AudioExportRequest) -> list[AudioOutput]:
    """Los archivos que se escriben, con lo que suena en cada uno. Valida el pedido antes de escribir nada."""
    if request.audio_format not in AUDIO_FORMATS:
        raise CodedError("audio-export-format-unsupported", format=request.audio_format)
    if not request.is_mix and not request.tracks:
        raise CodedError("audio-export-nothing")
    paths = WorkPaths(Path(request.work_root).expanduser().resolve())
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    base = ExportRequest(
        work_root=paths.root, output=request.output_dir, start_seconds=request.start_seconds,
        end_seconds=request.end_seconds, speed=request.speed, pitch_semitones=request.pitch_semitones,
        fine_semitones=request.fine_semitones, is_coupled=request.is_coupled, gains=request.gains, pans=request.pans,
        equalizers=request.equalizers, is_original_audio=request.is_original_audio)
    outputs: list[AudioOutput] = []
    if request.is_mix:
        outputs.append(AudioOutput(output_path(request), plan_audio(base, paths)))
    if request.tracks:
        # Con ganancias explícitas en cero salvo las de la pista, `plan_audio` lista todas las fuentes de la obra.
        sources = plan_audio(replace(base, gains={}, pans={}, equalizers={}, is_original_audio=False), paths)
        for track in request.tracks:
            if track not in sources.source_paths:
                raise CodedError("audio-export-track-missing", track=track)
            outputs.append(AudioOutput(output_path(request, track), replace(
                sources, source_paths={track: sources.source_paths[track]}, gains={track: 1.0}, pans={track: 0.0},
                equalizers={})))
    return outputs


def output_seconds(plan: AudioPlan) -> float:
    """Los segundos de la obra que cubre un archivo (lo que mide el progreso)."""
    return (plan.end_frame - plan.start_frame) / plan.sample_rate


def render_output(output: AudioOutput, audio_format: str, report_seconds) -> None:
    """Escribe un archivo: primero a `.<nombre>.part` y recién al terminar lo renombra, así un corte no deja nada a
    medias ni pisa un archivo anterior."""
    import soundfile

    plan, target = output.plan, output.path
    chosen = AUDIO_FORMATS[audio_format]
    partial = target.with_name(f".{target.name}.part")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        sources = open_sources(plan.source_paths, plan.sample_rate)
        pipeline = MixPipeline(sources, plan.sample_rate, plan.total_frames, plan.speed,
                               plan.pitch_semitones + plan.fine_semitones, plan.is_coupled, plan.gains,
                               pans=plan.pans, eqs=plan.equalizers)
        try:
            with soundfile.SoundFile(str(partial), "w", plan.sample_rate, 2, chosen.subtype,
                                     format=chosen.container) as file:
                write_mix_range(pipeline, file, plan.start_frame, plan.end_frame, report_seconds)
        finally:
            pipeline.close()
        partial.replace(target)
    except OSError as error:
        raise CodedError("audio-export-write-failed", str(error), path=str(target)) from error
    finally:
        if partial.exists():
            partial.unlink()


def export_audio(request: AudioExportRequest, reporter: ProgressReporter) -> list[Path]:
    """Escribe todos los archivos del pedido y devuelve sus rutas."""
    outputs = plan_outputs(request)
    totals = [output_seconds(output.plan) for output in outputs]
    total = sum(totals)
    reporter.start(WRITE_STEP)
    finished = 0.0
    for output, seconds in zip(outputs, totals, strict=True):
        def report(position: float, offset: float = finished, plan: AudioPlan = output.plan) -> None:
            done = min(max(position - plan.start_frame / plan.sample_rate, 0.0), output_seconds(plan))
            reporter.update(WRITE_STEP, offset + done, total, "seconds")

        render_output(output, request.audio_format, report)
        finished += seconds
    reporter.update(WRITE_STEP, total, total, "seconds")
    reporter.done(WRITE_STEP)
    return [output.path for output in outputs]


# Argumentos ---------------------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=STAGE_ID, description="Exporta la mezcla y/o pistas separadas a audio")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--format", choices=tuple(AUDIO_FORMATS), default=DEFAULT_FORMAT, dest="audio_format")
    parser.add_argument("--mix", action="store_true", help="la mezcla actual en un archivo")
    parser.add_argument("--track", action="append", default=[], help="una pista separada en su propio archivo")
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--pitch", type=int, default=0)
    parser.add_argument("--fine", type=float, default=0.0)
    parser.add_argument("--coupled", action="store_true")
    parser.add_argument("--gain", type=parse_gain, action="append")
    parser.add_argument("--pan", type=parse_gain, action="append")
    parser.add_argument("--eq", type=parse_eq, action="append")
    parser.add_argument("--original-audio", action="store_true")
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> AudioExportRequest:
    options = build_parser().parse_args(arguments)
    return AudioExportRequest(
        work_root=options.work_root, output_dir=options.output_dir.expanduser(), name=options.name,
        audio_format=options.audio_format, is_mix=options.mix, tracks=tuple(options.track),
        start_seconds=options.start, end_seconds=options.end, speed=options.speed, pitch_semitones=options.pitch,
        fine_semitones=options.fine, is_coupled=options.coupled, gains=dict(options.gain) if options.gain else None,
        pans=dict(options.pan) if options.pan else None, equalizers=dict(options.eq) if options.eq else None,
        is_original_audio=options.original_audio)


def build_arguments(request: AudioExportRequest) -> list[str]:
    """Argumentos del CLI para encolar la exportación (la inversa de `request_from_arguments`)."""
    arguments = [STAGE_ID, str(request.work_root), "--output-dir", str(request.output_dir), "--name", request.name,
                 "--format", request.audio_format, "--speed", repr(float(request.speed)),
                 "--pitch", str(request.pitch_semitones), "--fine", repr(float(request.fine_semitones))]
    if request.is_mix:
        arguments.append("--mix")
    for track in request.tracks:
        arguments += ["--track", track]
    numbers = (("--start", request.start_seconds), ("--end", request.end_seconds))
    arguments += [item for flag, value in numbers if value is not None for item in (flag, repr(float(value)))]
    if request.is_coupled:
        arguments.append("--coupled")
    if request.is_original_audio:
        arguments.append("--original-audio")
    for name, gain in sorted((request.gains or {}).items()):
        arguments += ["--gain", f"{name}={gain!r}"]
    for name, pan in sorted((request.pans or {}).items()):
        if pan != 0.0:
            arguments += ["--pan", f"{name}={pan!r}"]
    arguments += eq_arguments(request.equalizers)
    return arguments


def _raise_cancelled(_signal_number, _frame) -> None:
    raise AudioExportCancelled()


def main(arguments: list[str] | None = None) -> int:
    request = request_from_arguments(arguments)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _raise_cancelled)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(WRITE_STEP)])
    try:
        written = export_audio(request, reporter)
    except AudioExportCancelled:
        logger.info("Exportación de audio cancelada: %s", request.output_dir)
        return 1
    except CodedError as error:
        logger.error("No se pudo exportar el audio: %s", error.info)
        reporter.fail(WRITE_STEP, error.info)
        return 1
    except (OSError, RuntimeError, ValueError) as error:
        logger.error("No se pudo exportar el audio: %s", error)
        reporter.fail(WRITE_STEP, ErrorInfo.from_exception(error))
        return 1
    logger.info("Audio exportado: %s", ", ".join(str(path) for path in written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
