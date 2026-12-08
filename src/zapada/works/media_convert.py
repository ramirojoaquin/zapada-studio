"""Las herramientas externas de la importación (ffmpeg y ffprobe): leer el medio, remux, proxy all-intra, audio.wav y
miniatura, con el avance en segundos de medio procesados contra la duración conocida, y el error de sus pasos."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from zapada.errors import CodedError, tail_lines
from zapada.progress import ProgressReporter
from zapada.works import library

logger = logging.getLogger(__name__)

COPYABLE_AUDIO_CODECS = {"opus", "aac", "mp3", "ac3", "eac3", "flac", "alac"}
HARMLESS_DECODE_MESSAGE = "Error parsing Opus packet header"
PROXY_VIDEO_ARGS = [
    "-vf", "scale=-2:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
    "-g", "1", "-tune", "fastdecode", "-pix_fmt", "yuv420p",
]
FFMPEG_TIME_KEY = "out_time_us="


class FetchError(CodedError):
    """Falla explícita de un paso de fetch, con su código (la app arma el mensaje; ver docs/formats.md)."""


def parse_frame_rate(text: str) -> float:
    numerator, _, denominator = text.partition("/")
    divisor = float(denominator) if denominator else 1.0
    if divisor == 0:
        raise FetchError("invalid-frame-rate", value=text)
    return round(float(numerator) / divisor, 3)


def run_command(command: list[str], operation: str) -> subprocess.CompletedProcess:
    """Corre una herramienta externa; `operation` es el id de lo que hace (metadata, probe, ...) para el mensaje."""
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool=command[0]) from error
    if completed.returncode != 0:
        raise FetchError("command-failed", tail_lines(completed.stderr, 5), operation=operation,
                         exit_code=completed.returncode)
    return completed


def write_through_temporary(final_path: Path, write: Callable[[Path], None]) -> None:
    """Escribe contra un temporal y lo renombra recién cuando `write` terminó bien."""
    final_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = final_path.with_name(f".{final_path.stem}.part{final_path.suffix}")
    try:
        write(temporary_path)
        os.replace(temporary_path, final_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def parse_ffmpeg_progress_line(line: str) -> float | None:
    """Segundos de medio ya procesados de una línea de `ffmpeg -progress`; None si la línea es otra clave."""
    if not line.startswith(FFMPEG_TIME_KEY):
        return None
    value = line[len(FFMPEG_TIME_KEY):].strip()
    if not value.lstrip("-").isdigit():
        return None
    return max(0.0, int(value) / 1_000_000)


def with_ffmpeg_progress(command: list[str]) -> list[str]:
    """El mismo ffmpeg informando su avance por stdout (pares clave=valor) y sin la línea de estadísticas."""
    return [command[0], "-nostats", "-progress", "pipe:1", *command[1:]]


def run_ffmpeg(command: list[str], step: str, duration: float | None,
               reporter: ProgressReporter) -> tuple[int, str]:
    """Corre ffmpeg informando segundos procesados contra `duration`; devuelve el código y su stderr.

    stderr se vacía en un hilo aparte: el Opus de YouTube puede escribir miles de avisos y llenar la tubería.
    """
    try:
        process = subprocess.Popen(with_ffmpeg_progress(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, errors="replace")
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool=command[0]) from error
    stderr_lines: list[str] = []
    drain = threading.Thread(target=lambda: stderr_lines.extend(process.stderr), daemon=True)
    drain.start()
    total = duration if duration and duration > 0 else None
    for line in process.stdout:
        seconds = parse_ffmpeg_progress_line(line)
        if seconds is not None:
            reporter.update(step, seconds if total is None else min(seconds, total), total, "seconds")
    process.wait()
    drain.join()
    return process.returncode, "".join(stderr_lines)


def run_ffmpeg_checked(command: list[str], step: str, duration: float | None, reporter: ProgressReporter,
                       decoded_media: str = "") -> None:
    """ffmpeg que debe terminar bien (el id del paso es la operación del error); con `decoded_media` ("audio" o
    "video"), además, sin errores de decodificación en su stderr."""
    returncode, stderr = run_ffmpeg(command, step, duration, reporter)
    if returncode != 0:
        raise FetchError("command-failed", tail_lines(stderr, 5), operation=step, exit_code=returncode)
    if decoded_media:
        raise_on_decode_errors(stderr, decoded_media)


def probe_media(path: Path) -> dict:
    completed = run_command(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        "probe",
    )
    return json.loads(completed.stdout)


def summarize_probe(probe: dict, requires_video: bool = True) -> dict:
    """Duración y formato de un archivo; sin video (`requires_video` falso) ancho, alto y cuadros quedan en 0."""
    video = next((stream for stream in probe["streams"] if stream["codec_type"] == "video"
                  and stream.get("disposition", {}).get("attached_pic") != 1), None)
    audio = next((stream for stream in probe["streams"] if stream["codec_type"] == "audio"), None)
    if audio is None:
        raise FetchError("no-audio-track")
    if not requires_video:
        return {"duration": round(float(probe["format"]["duration"]), 3), "fps": 0, "width": 0, "height": 0,
                "audio_codec": audio["codec_name"]}
    if video is None:
        raise FetchError("no-video-track")
    frame_rate = video.get("avg_frame_rate", "0/0")
    if frame_rate in ("0/0", "0"):
        frame_rate = video["r_frame_rate"]
    return {
        "duration": round(float(probe["format"]["duration"]), 3),
        "fps": parse_frame_rate(frame_rate),
        "width": int(video["width"]),
        "height": int(video["height"]),
        "audio_codec": audio["codec_name"],
    }


def decode_error_lines(stderr: str) -> list[str]:
    return [
        line for line in stderr.splitlines()
        if line.strip() and HARMLESS_DECODE_MESSAGE not in line
    ]


def raise_on_decode_errors(stderr: str, media: str) -> None:
    """Los avisos de decodificación (salvo los conocidos del Opus de YouTube) hacen fallar el paso que ya decodificó
    el archivo entero: el proxy (todo el video) y audio.wav (todo el audio) reemplazan a la verificación aparte."""
    problems = decode_error_lines(stderr)
    if problems:
        raise FetchError("decode-errors", "\n".join(problems[-5:]), media=media)


def build_merge_command(video_file: Path, audio_file: Path, destination: Path) -> list[str]:
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(video_file), "-i", str(audio_file),
        "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(destination),
    ]


def build_remux_command(source: Path, destination: Path) -> list[str]:
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0",
        "-c", "copy", str(destination),
    ]


def build_proxy_command(original: Path, audio_codec: str, destination: Path) -> list[str]:
    audio_args = ["-c:a", "copy"] if audio_codec in COPYABLE_AUDIO_CODECS else ["-c:a", "aac", "-b:a", "192k"]
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(original), "-map", "0:v:0", "-map", "0:a:0",
        *PROXY_VIDEO_ARGS, *audio_args, "-movflags", "+faststart", str(destination),
    ]


def build_audio_command(original: Path, destination: Path) -> list[str]:
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(original), "-vn", "-map", "0:a:0",
        "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", "-f", "wav", str(destination),
    ]


def build_audio_track_command(source: Path, destination: Path) -> list[str]:
    """La pista de audio de un video sin recodificar, en un contenedor de solo audio (Matroska acepta cualquier códec)."""
    return ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-vn", "-map", "0:a:0", "-c:a", "copy", str(destination)]


def make_thumbnail(video: Path, target: Path, duration: float, is_still: bool = False) -> None:
    """La miniatura de la biblioteca (analysis/thumb.jpg), escrita a un parcial y renombrada al terminar. Una imagen
    (`is_still`, la carátula de un sitio) se escala entera: no hay un cuadro del 20 % que elegir."""
    target.parent.mkdir(parents=True, exist_ok=True)
    seconds = 0.0 if is_still else library.thumbnail_seconds(duration)
    command = library.build_thumbnail_command("ffmpeg", video, target, seconds)
    partial = library.partial_thumbnail(target)
    try:
        run_command(command, "thumbnail")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
