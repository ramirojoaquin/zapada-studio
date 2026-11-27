"""Descarga un video (URL o archivo local) y arma la carpeta de obra. Contrato en docs/formats.md.

El progreso sale por el protocolo de piano_lab.progress: bytes en las descargas (plantilla de progreso de yt-dlp)
y segundos de medio procesados en cada paso de ffmpeg (-progress contra la duración conocida).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from piano_lab import library
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.work import PROXY_ROOT, WorkPaths

VIDEO_FORMAT = "bestvideo[vcodec^=avc1][height<=1080]/bestvideo[height<=1080]/bestvideo"
AUDIO_FORMAT = "bestaudio[acodec=opus]/bestaudio"
COPYABLE_AUDIO_CODECS = {"opus", "aac", "mp3", "ac3", "eac3", "flac", "alac"}
HARMLESS_DECODE_MESSAGE = "Error parsing Opus packet header"
NVM_VERSION_PATTERN = re.compile(r"v(\d+(?:\.\d+)*)")
PROXY_VIDEO_ARGS = [
    "-vf", "scale=-2:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
    "-g", "1", "-tune", "fastdecode", "-pix_fmt", "yuv420p",
]
YT_DLP_PROGRESS_MARK = "@@yt-dlp"
YT_DLP_PROGRESS_TEMPLATE = (
    f"download:{YT_DLP_PROGRESS_MARK} %(progress.downloaded_bytes)s %(progress.total_bytes)s "
    "%(progress.total_bytes_estimate)s"
)
FFMPEG_TIME_KEY = "out_time_us="
STREAMS = ("video", "audio")

# Pesos relativos de cada paso en la barra general del trabajo (costo aproximado, no tiempo prometido).
URL_PLAN = (
    PlannedStep("metadata", 2), PlannedStep("download-video", 30), PlannedStep("download-audio", 10),
    PlannedStep("merge", 3), PlannedStep("verify", 12), PlannedStep("proxy", 30), PlannedStep("audio-wav", 4),
    PlannedStep("thumbnail", 1), PlannedStep("work-file", 1),
)
FILE_PLAN = (
    PlannedStep("probe-source", 1), PlannedStep("remux", 5), PlannedStep("verify", 12), PlannedStep("proxy", 30),
    PlannedStep("audio-wav", 4), PlannedStep("thumbnail", 1), PlannedStep("work-file", 1),
)


class FetchError(RuntimeError):
    """Falla explícita de un paso de fetch, con el mensaje listo para el usuario."""


def slugify_filename(file_name: str) -> str:
    stem = Path(file_name).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", ascii_stem).strip("-")
    if not slug:
        raise FetchError(f"No se puede armar un id a partir del nombre '{file_name}'")
    return slug


def parse_frame_rate(text: str) -> float:
    numerator, _, denominator = text.partition("/")
    divisor = float(denominator) if denominator else 1.0
    if divisor == 0:
        raise FetchError(f"Frecuencia de cuadros inválida: {text}")
    return round(float(numerator) / divisor, 3)


def proxy_path_for(work_id: str) -> Path:
    return PROXY_ROOT / f"{work_id}-720-intra.mp4"


def write_json_atomically(path: Path, payload: dict) -> None:
    temporary_path = path.with_name(f".{path.name}.part")
    temporary_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary_path, path)


def run_command(command: list[str], description: str) -> subprocess.CompletedProcess:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise FetchError(f"No se pudo ejecutar {command[0]} ({description}): {error}") from error
    if completed.returncode != 0:
        tail = "\n".join(completed.stderr.strip().splitlines()[-5:])
        raise FetchError(f"Falló {description} (código {completed.returncode}):\n{tail}")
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


def run_ffmpeg(command: list[str], description: str, step: str, duration: float | None,
               reporter: ProgressReporter) -> tuple[int, str]:
    """Corre ffmpeg informando segundos procesados contra `duration`; devuelve el código y su stderr.

    stderr se vacía en un hilo aparte: el Opus de YouTube puede escribir miles de avisos y llenar la tubería.
    """
    try:
        process = subprocess.Popen(with_ffmpeg_progress(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, errors="replace")
    except OSError as error:
        raise FetchError(f"No se pudo ejecutar {command[0]} ({description}): {error}") from error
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


def run_ffmpeg_checked(command: list[str], description: str, step: str, duration: float | None,
                       reporter: ProgressReporter) -> None:
    returncode, stderr = run_ffmpeg(command, description, step, duration, reporter)
    if returncode != 0:
        tail = "\n".join(stderr.strip().splitlines()[-5:])
        raise FetchError(f"Falló {description} (código {returncode}):\n{tail}")


def probe_media(path: Path) -> dict:
    completed = run_command(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        f"ffprobe de {path.name}",
    )
    return json.loads(completed.stdout)


def summarize_probe(probe: dict) -> dict:
    video = next((stream for stream in probe["streams"] if stream["codec_type"] == "video"), None)
    if video is None:
        raise FetchError("El archivo no tiene pista de video")
    audio = next((stream for stream in probe["streams"] if stream["codec_type"] == "audio"), None)
    if audio is None:
        raise FetchError("El archivo no tiene pista de audio")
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


def find_nvm_node() -> str | None:
    """Devuelve el node de nvm con la versión más alta, comparada número a número."""
    versions_root = Path.home() / ".nvm" / "versions" / "node"
    candidates = []
    for version_directory in versions_root.glob("v*"):
        match = NVM_VERSION_PATTERN.fullmatch(version_directory.name)
        node_path = version_directory / "bin" / "node"
        if match and node_path.is_file():
            version = tuple(int(part) for part in match.group(1).split("."))
            candidates.append((version, node_path))
    if not candidates:
        return None
    return str(max(candidates, key=lambda candidate: candidate[0])[1])


def find_js_runtime() -> str:
    """Devuelve el valor de `--js-runtimes` de yt-dlp, con la ruta absoluta del runtime."""
    deno_path = shutil.which("deno")
    if deno_path:
        return f"deno:{os.path.abspath(deno_path)}"
    node_path = shutil.which("node")
    if node_path:
        return f"node:{os.path.abspath(node_path)}"
    nvm_node_path = find_nvm_node()
    if nvm_node_path:
        return f"node:{nvm_node_path}"
    raise FetchError(
        "Hace falta Node.js o Deno para descargar de YouTube: instálelo o agréguelo al PATH"
    )


def build_download_command(url: str, format_selector: str, output_template: Path) -> list[str]:
    return [
        sys.executable, "-m", "yt_dlp", "--no-update", "--js-runtimes", find_js_runtime(), "--no-playlist",
        "-N", "16", "--no-warnings", "--newline", "--progress", "--progress-template", YT_DLP_PROGRESS_TEMPLATE,
        "-f", format_selector, "-o", str(output_template),
        "--print", "after_move:%(filepath)s\t%(filesize|0)s",
        url,
    ]


def parse_yt_dlp_progress_line(line: str) -> tuple[int, int | None] | None:
    """(bytes bajados, total) de una línea de la plantilla de progreso; el total es el estimado si no hay exacto.

    None si la línea no es de progreso o todavía no trae bytes.
    """
    if not line.startswith(YT_DLP_PROGRESS_MARK + " "):
        return None
    fields = line.split()[1:]
    if len(fields) != 3:
        return None

    def as_number(text: str) -> int | None:
        try:
            return int(float(text))
        except ValueError:
            return None

    downloaded, exact, estimate = (as_number(field) for field in fields)
    if downloaded is None:
        return None
    total = exact or estimate
    return downloaded, total if total and total > 0 else None


def parse_download_report(stdout: str) -> tuple[Path, int]:
    lines = [line for line in stdout.splitlines() if "\t" in line]
    if not lines:
        raise FetchError("yt-dlp no informó el archivo descargado")
    file_path, _, expected_size = lines[-1].partition("\t")
    return Path(file_path), int(expected_size) if expected_size.isdigit() else 0


def download_stream(url: str, format_selector: str, stream_name: str, download_dir: Path,
                    reporter: ProgressReporter) -> Path:
    step = f"download-{stream_name}"
    command = build_download_command(url, format_selector, download_dir / f"{stream_name}.%(ext)s")
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   errors="replace")
    except OSError as error:
        raise FetchError(f"No se pudo ejecutar yt-dlp (la descarga de {stream_name}): {error}") from error
    output: list[str] = []
    for line in process.stdout:
        progress = parse_yt_dlp_progress_line(line)
        if progress is None:
            output.append(line)
        else:
            reporter.update(step, progress[0], progress[1], "bytes")
    process.wait()
    if process.returncode != 0:
        tail = "\n".join("".join(output).strip().splitlines()[-5:])
        raise FetchError(f"Falló la descarga de {stream_name} (código {process.returncode}):\n{tail}")
    file_path, expected_size = parse_download_report("".join(output))
    if not file_path.is_file():
        raise FetchError(f"No aparece el {stream_name} descargado: {file_path}")
    actual_size = file_path.stat().st_size
    if expected_size and actual_size != expected_size:
        raise FetchError(
            f"El {stream_name} descargado está incompleto: {actual_size} bytes de {expected_size}"
        )
    return file_path


def fetch_metadata(url: str) -> dict:
    command = [
        sys.executable, "-m", "yt_dlp", "--no-update", "--js-runtimes", find_js_runtime(),
        "--no-playlist", "--no-warnings", "--skip-download", "--dump-single-json", url,
    ]
    return json.loads(run_command(command, "la lectura de metadatos").stdout)


def decode_error_lines(stderr: str) -> list[str]:
    return [
        line for line in stderr.splitlines()
        if line.strip() and HARMLESS_DECODE_MESSAGE not in line
    ]


def verify_decode(path: Path, duration: float | None, reporter: ProgressReporter) -> None:
    """Decodifica todo el archivo; los avisos conocidos del Opus de YouTube no cuentan como falla.

    Si la pasada estricta se corta, la tolerante vuelve a empezar y el avance del paso arranca de cero.
    """
    base = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"]
    description = "la verificación del original"
    returncode, stderr = run_ffmpeg(base[:3] + ["-xerror"] + base[3:], description, "verify", duration, reporter)
    if returncode == 0 and not decode_error_lines(stderr):
        return
    returncode, stderr = run_ffmpeg(base, description, "verify", duration, reporter)
    problems = decode_error_lines(stderr)
    if returncode != 0 or problems:
        detail = "\n".join(problems[-5:]) or f"código {returncode}"
        raise FetchError(f"El original no decodifica completo:\n{detail}")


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


def create_original_from_url(url: str, paths: WorkPaths, duration: float | None,
                             reporter: ProgressReporter) -> None:
    download_dir = paths.video_dir / ".descarga"
    shutil.rmtree(download_dir, ignore_errors=True)
    download_dir.mkdir(parents=True)
    formats = {"video": VIDEO_FORMAT, "audio": AUDIO_FORMAT}

    def download(stream_name: str) -> Path:
        with reporter.step(f"download-{stream_name}"):
            return download_stream(url, formats[stream_name], stream_name, download_dir, reporter)

    try:
        with ThreadPoolExecutor(max_workers=len(STREAMS)) as executor:
            futures = [executor.submit(download, stream_name) for stream_name in STREAMS]
            video_file, audio_file = (future.result() for future in futures)
        with reporter.step("merge"):
            write_through_temporary(
                paths.video_dir / "original.mkv",
                lambda destination: run_ffmpeg_checked(
                    build_merge_command(video_file, audio_file, destination), "la unión de video y audio",
                    "merge", duration, reporter),
            )
    finally:
        shutil.rmtree(download_dir, ignore_errors=True)


def create_original_from_file(source: Path, paths: WorkPaths, duration: float | None,
                              reporter: ProgressReporter) -> None:
    with reporter.step("remux"):
        write_through_temporary(
            paths.video_dir / "original.mkv",
            lambda destination: run_ffmpeg_checked(
                build_remux_command(source, destination), "el remux del archivo local", "remux", duration, reporter),
        )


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


def build_work_document(
    work_id: str, title: str, source_url: str, uploader: str, probe_summary: dict, proxy: Path
) -> dict:
    return {
        "version": 1,
        "id": work_id,
        "title": title,
        "source_url": source_url,
        "uploader": uploader,
        "duration": probe_summary["duration"],
        "fps": probe_summary["fps"],
        "width": probe_summary["width"],
        "height": probe_summary["height"],
        "original": "Video/original.mkv",
        "proxy": str(proxy),
        "audio": "Transcripcion/audio.wav",
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def should_run(output: Path, force: bool) -> bool:
    return force or not output.exists()


def identity_from_file(local_file: Path, title_override: str | None) -> dict:
    return {
        "id": slugify_filename(local_file.name),
        "title": title_override or local_file.stem,
        "source_url": local_file.resolve().as_uri(),
        "uploader": "",
    }


def identity_from_metadata(source: str, metadata: dict, title_override: str | None) -> dict:
    return {
        "id": metadata["id"],
        "title": title_override or metadata.get("title", metadata["id"]),
        "source_url": metadata.get("webpage_url", source),
        "uploader": metadata.get("uploader", ""),
    }


def make_thumbnail(video: Path, target: Path, duration: float) -> None:
    """La miniatura de la biblioteca (analysis/thumb.jpg), escrita a un parcial y renombrada al terminar."""
    target.parent.mkdir(parents=True, exist_ok=True)
    command = library.build_thumbnail_command("ffmpeg", video, target, library.thumbnail_seconds(duration))
    partial = library.partial_thumbnail(target)
    try:
        run_command(command, "la miniatura")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def fetch_work(
    source: str,
    work_dir: str | Path,
    title: str | None = None,
    force: bool = False,
    reporter: ProgressReporter | None = None,
) -> WorkPaths:
    """Arma la carpeta de obra desde una URL o un archivo local y devuelve sus rutas.

    Anuncia el plan de pasos y su avance por `reporter` (por omisión, stdout). Lanza FetchError si algún paso falla.
    """
    reporter = reporter or ProgressReporter()
    local_file = Path(source).expanduser() if Path(source).expanduser().is_file() else None
    reporter.plan(FILE_PLAN if local_file is not None else URL_PLAN)
    paths = WorkPaths(Path(work_dir).expanduser().resolve())
    paths.video_dir.mkdir(parents=True, exist_ok=True)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    original = paths.video_dir / "original.mkv"

    existing_work = None
    if paths.work_file.is_file() and not force:
        existing_work = json.loads(paths.work_file.read_text(encoding="utf-8"))
    first_step = "probe-source" if local_file is not None else "metadata"
    duration: float | None = None
    if existing_work is not None:
        identity = existing_work
        duration = float(existing_work.get("duration") or 0) or None
        reporter.skip(first_step)
    elif local_file is not None:
        with reporter.step(first_step):
            identity = identity_from_file(local_file, title)
            duration = summarize_probe(probe_media(local_file))["duration"]
    else:
        with reporter.step(first_step):
            metadata = fetch_metadata(source)
            identity = identity_from_metadata(source, metadata, title)
            duration = float(metadata.get("duration") or 0) or None
    proxy = Path(existing_work["proxy"]) if existing_work else proxy_path_for(identity["id"])

    if should_run(original, force):
        if local_file is not None:
            create_original_from_file(local_file, paths, duration, reporter)
        else:
            create_original_from_url(source, paths, duration, reporter)
        with reporter.step("verify"):
            verify_decode(original, duration, reporter)
    else:
        for step in ("remux",) if local_file is not None else ("download-video", "download-audio", "merge"):
            reporter.skip(step)
        reporter.skip("verify")

    probe_summary = summarize_probe(probe_media(original))
    duration = probe_summary["duration"]

    if should_run(proxy, force):
        with reporter.step("proxy"):
            write_through_temporary(proxy, lambda destination: run_ffmpeg_checked(
                build_proxy_command(original, probe_summary["audio_codec"], destination),
                "la creación del proxy", "proxy", duration, reporter))
    else:
        reporter.skip("proxy")

    if should_run(paths.audio_file, force):
        with reporter.step("audio-wav"):
            write_through_temporary(paths.audio_file, lambda destination: run_ffmpeg_checked(
                build_audio_command(original, destination), "la extracción de audio.wav", "audio-wav", duration,
                reporter))
    else:
        reporter.skip("audio-wav")

    thumbnail = library.thumbnail_file(paths)
    if should_run(thumbnail, force):
        with reporter.step("thumbnail"):
            make_thumbnail(proxy, thumbnail, duration)
    else:
        reporter.skip("thumbnail")

    if should_run(paths.work_file, force):
        with reporter.step("work-file"):
            write_json_atomically(
                paths.work_file,
                build_work_document(
                    identity["id"], identity["title"], identity["source_url"], identity["uploader"],
                    probe_summary, proxy,
                ),
            )
    else:
        reporter.skip("work-file")
    print(f"Listo: {paths.root}", file=sys.stderr)
    return paths


def parse_arguments(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="fetch", description="Baja un video y arma la carpeta de obra (original, proxy, audio.wav, obra.json)."
    )
    parser.add_argument("source", help="URL del video o ruta de un archivo local")
    parser.add_argument("work_dir", type=Path, help="carpeta de la obra")
    parser.add_argument("--title", help="título de la obra (por defecto el del video)")
    parser.add_argument("--force", action="store_true", help="rehacer todos los pasos aunque existan")
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    parsed = parse_arguments(arguments)
    try:
        fetch_work(parsed.source, parsed.work_dir, parsed.title, parsed.force)
    except FetchError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
