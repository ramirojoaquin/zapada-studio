"""Paso `clean-audio` (COMP-21): limpia el audio original de la obra sin IA (zumbido de red de 50 o 60 Hz con sus
armónicos, ruido de fondo y clics) y lo escribe aparte, en `Transcripcion/audio-clean.flac`, con lo medido en
`Transcripcion/audio-clean.json`. Nunca toca `audio.wav`: el original queda siempre y la limpieza se descarta
borrando los 2 archivos nuevos. Contrato en docs/formats.md ("Limpieza de audio").

Se corre a pedido, no forma parte de "Completar lo que falta".

Uso: python -m zapada.works.clean_audio <carpeta-obra> [--no-hum] [--no-noise] [--no-clicks] [--mains 50|60]
    [--amount 0-1]
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from dataclasses import asdict
from pathlib import Path

from zapada.audio.clean_audio import DEFAULT_NOISE_REDUCTION, CleanOptions, CleanReport, clean_audio
from zapada.errors import CodedError, ErrorInfo
from zapada.progress import PlannedStep, ProgressReporter
from zapada.works.pipeline import CLEAN_AUDIO_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

STAGE_ID = CLEAN_AUDIO_STAGE
CLEAN_STEP = "clean-audio"
REPORT_VERSION = 1
MAINS_CHOICES = (50.0, 60.0)


class CleanAudioCancelled(Exception):
    """La limpieza se cortó con SIGTERM: no deja el archivo a medio escribir."""


def has_clean_audio(paths: WorkPaths) -> bool:
    return paths.clean_audio_file.is_file()


def discard_clean_audio(paths: WorkPaths) -> bool:
    """Borra el audio limpio y su informe (el original no se toca); dice si había algo."""
    found = False
    for path in (paths.clean_audio_file, paths.clean_audio_report_file):
        if path.is_file():
            path.unlink()
            found = True
    return found


def read_clean_report(paths: WorkPaths) -> dict | None:
    """El informe de la última limpieza, o None si no hay o no se puede leer."""
    try:
        return json.loads(paths.clean_audio_report_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def report_payload(options: CleanOptions, report: CleanReport, seconds: float) -> dict:
    return {"version": REPORT_VERSION, "source": "audio.wav", "seconds": round(seconds, 3),
            "options": {"hum": options.is_hum_removed, "noise": options.is_noise_reduced,
                        "clicks": options.are_clicks_removed, "mains_hz": options.mains_hz,
                        "noise_reduction": options.noise_reduction},
            "result": {key: round(value, 2) if isinstance(value, float) else value
                       for key, value in asdict(report).items()}}


def clean_work_audio(paths: WorkPaths, options: CleanOptions, reporter: ProgressReporter) -> CleanReport:
    """Limpia `audio.wav` y escribe el resultado y su informe. El archivo se arma como `.part` y se renombra al final."""
    import soundfile

    if not paths.audio_file.is_file():
        raise CodedError("clean-audio-no-audio", path=str(paths.audio_file))
    reporter.start(CLEAN_STEP)
    audio, rate = soundfile.read(str(paths.audio_file), dtype="float32", always_2d=True)
    seconds = len(audio) / rate
    reporter.update(CLEAN_STEP, 0.0, seconds, "seconds")
    cleaned, report = clean_audio(audio, rate, options,
                                  lambda fraction: reporter.update(CLEAN_STEP, fraction * seconds, seconds, "seconds"))
    target = paths.clean_audio_file
    partial = target.with_name(f".{target.name}.part")
    try:
        soundfile.write(str(partial), cleaned, rate, subtype="PCM_24", format="FLAC")
        partial.replace(target)
        paths.clean_audio_report_file.write_text(
            json.dumps(report_payload(options, report, seconds), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as error:
        raise CodedError("clean-audio-write-failed", str(error), path=str(target)) from error
    finally:
        if partial.exists():
            partial.unlink()
    reporter.done(CLEAN_STEP)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=STAGE_ID, description="Limpia el audio original sin IA en un archivo aparte")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--no-hum", action="store_true", help="no quita el zumbido de red")
    parser.add_argument("--no-noise", action="store_true", help="no baja el ruido de fondo")
    parser.add_argument("--no-clicks", action="store_true", help="no quita los clics")
    parser.add_argument("--mains", type=float, choices=MAINS_CHOICES, default=0.0,
                        help="frecuencia de la red; sin esto se detecta")
    parser.add_argument("--amount", type=float, default=DEFAULT_NOISE_REDUCTION, help="cuánto ruido bajar, de 0 a 1")
    return parser


def options_from_arguments(arguments: list[str] | None = None) -> tuple[Path, CleanOptions]:
    parsed = build_parser().parse_args(arguments)
    if not 0.0 <= parsed.amount <= 1.0:
        build_parser().error("--amount va de 0 a 1")
    return parsed.work_root, CleanOptions(
        is_hum_removed=not parsed.no_hum, is_noise_reduced=not parsed.no_noise, are_clicks_removed=not parsed.no_clicks,
        mains_hz=parsed.mains, noise_reduction=parsed.amount)


def build_arguments(options: CleanOptions, work_root: Path) -> list[str]:
    """Argumentos del CLI para encolar la limpieza (la inversa de `options_from_arguments`)."""
    arguments = [STAGE_ID, str(work_root), "--amount", repr(float(options.noise_reduction))]
    if not options.is_hum_removed:
        arguments.append("--no-hum")
    if not options.is_noise_reduced:
        arguments.append("--no-noise")
    if not options.are_clicks_removed:
        arguments.append("--no-clicks")
    if options.mains_hz:
        arguments += ["--mains", f"{options.mains_hz:g}"]
    return arguments


def _raise_cancelled(_signal_number, _frame) -> None:
    raise CleanAudioCancelled()


def main(arguments: list[str] | None = None) -> int:
    work_root, options = options_from_arguments(arguments)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _raise_cancelled)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(CLEAN_STEP)])
    try:
        report = clean_work_audio(WorkPaths(work_root.expanduser().resolve()), options, reporter)
    except CleanAudioCancelled:
        logger.info("Limpieza de audio cancelada: %s", work_root)
        return 1
    except CodedError as error:
        logger.error("No se pudo limpiar el audio: %s", error.info)
        reporter.fail(CLEAN_STEP, error.info)
        return 1
    except (OSError, RuntimeError, ValueError) as error:
        logger.error("No se pudo limpiar el audio: %s", error)
        reporter.fail(CLEAN_STEP, ErrorInfo.from_exception(error))
        return 1
    logger.info("Audio limpio: zumbido %s Hz, %d clics", report.hum_hz, report.clicks_removed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
