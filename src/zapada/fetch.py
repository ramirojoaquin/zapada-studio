"""Descarga un video (URL o archivo local) y arma la carpeta de obra. Contrato en docs/formats.md.

El progreso sale por el protocolo de zapada.progress: bytes en las descargas (plantilla de progreso de yt-dlp)
y segundos de medio procesados en cada paso de ffmpeg (-progress contra la duración conocida).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
import urllib.parse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from zapada import engines, library, locations
from zapada.errors import CodedError, ErrorInfo, tail_lines
from zapada.media import MediaKind, UrlKind, classify_url, detect_media_kind, is_optical_score, parse_spotify_reference
from zapada.midi_import import MIDI_SOURCE, import_midi_notes
from zapada.notes_io import read_notes_file
from zapada.pipeline import AUDIO_MILESTONE, fold_pending_mode, update_work_document
from zapada.progress import PlannedStep, ProgressReporter, parse_line
from zapada.score_thumbnail import make_score_thumbnail
from zapada.soundfont import missing_renderer_reason, render_midi_to_wav
from zapada.spotify import SearchCandidate, SpotifyTrack, pick_best_candidate
from zapada.spotify import fetch_track as fetch_spotify_track
from zapada.work import WorkPaths

logger = logging.getLogger(__name__)

VIDEO_FORMAT = "bestvideo[vcodec^=avc1][height<=1080]/bestvideo[height<=1080]/bestvideo"
AUDIO_FORMAT = "bestaudio[acodec=opus]/bestaudio"
# Original de una obra de solo audio sacada de un archivo de video: su pista de audio, sin recodificar.
AUDIO_TRACK_ORIGINAL = "original.mka"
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
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
MUSIC_SEARCH_URL = "https://music.youtube.com/search?q={query}#songs"
SEARCH_RESULT_LIMIT = 5

# Grupos de pasos: la interfaz muestra cada grupo como una fila y deja los pasos para desplegar (docs/formats.md).
GROUP_DOWNLOAD = "download"
GROUP_READ_FILE = "read-file"
GROUP_PREPARE_VIDEO = "prepare-video"
GROUP_READ_SCORE = "read-score"
# Hito que fetch avisa cuando audio.wav ya está listo: la app puede encolar la transcripción y el análisis.
AUDIO_READY_MILESTONE = AUDIO_MILESTONE

# Pesos relativos de cada paso en la barra general del trabajo (costo aproximado, no tiempo prometido).
URL_PLAN = (
    PlannedStep("metadata", 2, GROUP_DOWNLOAD), PlannedStep("download-video", 30, GROUP_DOWNLOAD),
    PlannedStep("download-audio", 10, GROUP_DOWNLOAD), PlannedStep("audio-wav", 4, GROUP_DOWNLOAD),
    PlannedStep("merge", 3, GROUP_DOWNLOAD), PlannedStep("proxy", 30, GROUP_PREPARE_VIDEO),
    PlannedStep("thumbnail", 1, GROUP_PREPARE_VIDEO), PlannedStep("work-file", 1, GROUP_PREPARE_VIDEO),
)
FILE_PLAN = (
    PlannedStep("probe-source", 1, GROUP_READ_FILE), PlannedStep("remux", 5, GROUP_READ_FILE),
    PlannedStep("audio-wav", 4, GROUP_READ_FILE), PlannedStep("proxy", 30, GROUP_PREPARE_VIDEO),
    PlannedStep("thumbnail", 1, GROUP_PREPARE_VIDEO), PlannedStep("work-file", 1, GROUP_PREPARE_VIDEO),
)
AUDIO_FILE_PLAN = (
    PlannedStep("probe-source", 1, GROUP_READ_FILE), PlannedStep("copy-source", 2, GROUP_READ_FILE),
    PlannedStep("audio-wav", 4, GROUP_READ_FILE), PlannedStep("work-file", 1, GROUP_READ_FILE),
)
MIDI_FILE_PLAN = (
    PlannedStep("probe-source", 1, GROUP_READ_FILE), PlannedStep("copy-source", 1, GROUP_READ_FILE),
    PlannedStep("read-midi", 2, GROUP_READ_FILE), PlannedStep("render-midi", 10, GROUP_READ_FILE),
    PlannedStep("work-file", 1, GROUP_READ_FILE),
)
# Partitura: los pasos del motor OMR (engines/omr) se anuncian acá y fetch reenvía sus eventos tal cual.
SCORE_OPTICAL_PLAN = (
    PlannedStep("probe-source", 1, GROUP_READ_FILE), PlannedStep("copy-source", 1, GROUP_READ_FILE),
    PlannedStep("audiveris", 30, GROUP_READ_SCORE), PlannedStep("extract", 1, GROUP_READ_SCORE),
    PlannedStep("repair", 2, GROUP_READ_SCORE), PlannedStep("write-midi", 2, GROUP_READ_SCORE),
    PlannedStep("engrave", 6), PlannedStep("render-midi", 10), PlannedStep("work-file", 1, GROUP_READ_FILE),
)
SCORE_NOTATION_PLAN = (
    PlannedStep("probe-source", 1, GROUP_READ_FILE), PlannedStep("copy-source", 1, GROUP_READ_FILE),
    PlannedStep("convert-score", 2, GROUP_READ_SCORE), PlannedStep("write-midi", 2, GROUP_READ_SCORE),
    PlannedStep("engrave", 6), PlannedStep("render-midi", 10), PlannedStep("work-file", 1, GROUP_READ_FILE),
)
SCORE_ENGINE_STEPS = {
    True: ("audiveris", "extract", "repair", "write-midi", "engrave"),
    False: ("convert-score", "write-midi", "engrave"),
}
# El motor sale con 2 cuando las notas quedaron pero MuseScore no pudo grabar el PDF (el borrador no es obligatorio).
ENGINE_EXIT_PDF_FAILED = 2
SPOTIFY_PLAN = (
    PlannedStep("read-spotify", 2, GROUP_DOWNLOAD), PlannedStep("find-youtube", 10, GROUP_DOWNLOAD),
    PlannedStep("download-audio", 10, GROUP_DOWNLOAD), PlannedStep("audio-wav", 4, GROUP_DOWNLOAD),
    PlannedStep("work-file", 1, GROUP_DOWNLOAD),
)


class FetchError(CodedError):
    """Falla explícita de un paso de fetch, con su código (la app arma el mensaje; ver docs/formats.md)."""


def slugify_filename(file_name: str) -> str:
    stem = Path(file_name).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", ascii_stem).strip("-")
    if not slug:
        raise FetchError("invalid-work-id", name=file_name)
    return slug


def parse_frame_rate(text: str) -> float:
    numerator, _, denominator = text.partition("/")
    divisor = float(denominator) if denominator else 1.0
    if divisor == 0:
        raise FetchError("invalid-frame-rate", value=text)
    return round(float(numerator) / divisor, 3)


def proxy_path_for(work_id: str) -> Path:
    return locations.proxies_dir() / f"{work_id}-720-intra.mp4"


def write_json_atomically(path: Path, payload: dict) -> None:
    temporary_path = path.with_name(f".{path.name}.part")
    temporary_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary_path, path)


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
    raise FetchError("js-runtime-missing")


def is_youtube_url(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in YOUTUBE_HOSTS)


def js_runtime_arguments(url: str) -> list[str]:
    """`--js-runtimes` de yt-dlp: YouTube lo exige; el resto de los sitios se baja igual sin Node.js ni Deno."""
    try:
        return ["--js-runtimes", find_js_runtime()]
    except FetchError:
        if is_youtube_url(url) or url.startswith("ytsearch"):
            raise
        return []


def build_download_command(url: str, format_selector: str, output_template: Path,
                           info_file: Path | None = None) -> list[str]:
    """Con `info_file` (el JSON que escribió la lectura de metadatos) yt-dlp no vuelve a extraer la página: en YouTube
    cada extracción resuelve de nuevo el desafío de JavaScript. El selector de formato se aplica igual sobre la lista
    de formatos guardada."""
    source = ["--load-info-json", str(info_file)] if info_file is not None else [*js_runtime_arguments(url), url]
    return [
        sys.executable, "-m", "yt_dlp", "--no-update", "--no-playlist",
        "-N", "16", "--no-warnings", "--newline", "--progress", "--progress-template", YT_DLP_PROGRESS_TEMPLATE,
        "-f", format_selector, "-o", str(output_template),
        "--print", "after_move:%(filepath)s\t%(filesize|0)s",
        *source,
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
        raise FetchError("download-report-missing")
    file_path, _, expected_size = lines[-1].partition("\t")
    return Path(file_path), int(expected_size) if expected_size.isdigit() else 0


def download_stream(url: str, format_selector: str, stream_name: str, download_dir: Path,
                    reporter: ProgressReporter, info_file: Path | None = None) -> Path:
    step = f"download-{stream_name}"
    command = build_download_command(url, format_selector, download_dir / f"{stream_name}.%(ext)s",
                                     info_file if info_file is not None and info_file.is_file() else None)
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   errors="replace")
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool="yt-dlp") from error
    output: list[str] = []
    for line in process.stdout:
        progress = parse_yt_dlp_progress_line(line)
        if progress is None:
            output.append(line)
        else:
            reporter.update(step, progress[0], progress[1], "bytes")
    process.wait()
    if process.returncode != 0:
        raise FetchError("command-failed", tail_lines("".join(output), 5), operation=step,
                         exit_code=process.returncode)
    file_path, expected_size = parse_download_report("".join(output))
    if not file_path.is_file():
        raise FetchError("download-file-missing", stream=stream_name, path=str(file_path))
    actual_size = file_path.stat().st_size
    if expected_size and actual_size != expected_size:
        raise FetchError("download-incomplete", stream=stream_name, actual_bytes=actual_size,
                         expected_bytes=expected_size)
    return file_path


def fetch_metadata(url: str, info_file: Path | None = None) -> dict:
    """Metadatos de la URL; con `info_file` se guarda el mismo JSON para que las descargas lo reusen."""
    command = [
        sys.executable, "-m", "yt_dlp", "--no-update", *js_runtime_arguments(url),
        "--no-playlist", "--no-warnings", "--skip-download", "--dump-single-json", url,
    ]
    output = run_command(command, "metadata").stdout
    if info_file is not None:
        info_file.parent.mkdir(parents=True, exist_ok=True)
        info_file.write_text(output, encoding="utf-8")
    return json.loads(output)


def metadata_has_video(metadata: dict) -> bool:
    """Si el sitio ofrece video: alguna variante con códec de video o con alto; SoundCloud y similares no."""
    formats = metadata.get("formats") or [metadata]
    return any(variant.get("vcodec") not in (None, "none") or variant.get("height") for variant in formats)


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


def info_file_for(paths: WorkPaths) -> Path:
    """El JSON de la lectura de metadatos, que las descargas de la misma corrida reusan (se borra al terminar)."""
    return paths.video_dir / ".info.json"


def create_original_from_url(url: str, paths: WorkPaths, duration: float | None, force: bool,
                             reporter: ProgressReporter) -> None:
    """Baja video y audio en paralelo. En cuanto baja el audio saca audio.wav y avisa el hito "audio" (la app ya puede
    transcribir y analizar) mientras el video sigue bajando; al final une ambos en original.mkv."""
    download_dir = paths.video_dir / ".descarga"
    shutil.rmtree(download_dir, ignore_errors=True)
    download_dir.mkdir(parents=True)
    info_file = info_file_for(paths)

    def download_video() -> Path:
        with reporter.step("download-video"):
            return download_stream(url, VIDEO_FORMAT, "video", download_dir, reporter, info_file)

    def download_audio_and_extract() -> Path:
        with reporter.step("download-audio"):
            audio_file = download_stream(url, AUDIO_FORMAT, "audio", download_dir, reporter, info_file)
        extract_audio_wav(paths, audio_file, duration, force, reporter)
        return audio_file

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            video_future = executor.submit(download_video)
            audio_future = executor.submit(download_audio_and_extract)
            video_file, audio_file = video_future.result(), audio_future.result()
        with reporter.step("merge"):
            write_through_temporary(
                paths.video_dir / "original.mkv",
                lambda destination: run_ffmpeg_checked(
                    build_merge_command(video_file, audio_file, destination), "merge", duration, reporter),
            )
    finally:
        shutil.rmtree(download_dir, ignore_errors=True)
        info_file.unlink(missing_ok=True)


def create_original_from_file(source: Path, paths: WorkPaths, duration: float | None, force: bool,
                              reporter: ProgressReporter) -> None:
    """El remux y la extracción de audio.wav leen el archivo de origen a la vez: el audio queda listo sin esperar."""
    def remux() -> None:
        with reporter.step("remux"):
            write_through_temporary(
                paths.video_dir / "original.mkv",
                lambda destination: run_ffmpeg_checked(
                    build_remux_command(source, destination), "remux", duration, reporter),
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        remux_future = executor.submit(remux)
        audio_future = executor.submit(extract_audio_wav, paths, source, duration, force, reporter)
        remux_future.result()
        audio_future.result()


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


def build_work_document(
    work_id: str, title: str, source_url: str, uploader: str, probe_summary: dict, proxy: Path | None,
    kind: MediaKind = MediaKind.VIDEO, original: str = "Video/original.mkv",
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
        "kind": kind.value,
        "original": original,
        "proxy": str(proxy) if proxy is not None else "",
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
        run_command(command, "thumbnail")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def extract_audio_wav(paths: WorkPaths, source: Path, duration: float | None, force: bool,
                      reporter: ProgressReporter) -> None:
    """audio.wav desde `source` (el audio bajado, el archivo local o el original), leyéndolo entero: los errores de
    decodificación hacen fallar el paso. Al terminar avisa el hito "audio" (también si ya existía)."""
    if should_run(paths.audio_file, force):
        with reporter.step("audio-wav"):
            write_through_temporary(paths.audio_file, lambda destination: run_ffmpeg_checked(
                build_audio_command(source, destination), "audio-wav", duration, reporter, decoded_media="audio"))
    else:
        reporter.skip("audio-wav")
    reporter.ready(AUDIO_READY_MILESTONE)


def save_work_file(paths: WorkPaths, identity: dict, summary: dict, proxy: Path | None, kind: MediaKind,
                   original: Path, force: bool, reporter: ProgressReporter) -> None:
    if should_run(paths.work_file, force):
        with reporter.step("work-file"):
            write_json_atomically(paths.work_file, build_work_document(
                identity["id"], identity["title"], identity["source_url"], identity["uploader"], summary, proxy,
                kind=kind, original=original.relative_to(paths.root).as_posix()))
            fold_pending_mode(paths)
    else:
        reporter.skip("work-file")


def read_existing_work(paths: WorkPaths, force: bool) -> dict | None:
    if paths.work_file.is_file() and not force:
        return json.loads(paths.work_file.read_text(encoding="utf-8"))
    return None


def resolve_source(source: str) -> tuple[Path | None, UrlKind | None, MediaKind | None]:
    """(archivo local, tipo de URL, tipo de medio) de lo que el usuario dio: un archivo que existe o una URL."""
    candidate = Path(source).expanduser()
    if candidate.is_file():
        return candidate, None, detect_media_kind(candidate)
    url_kind = classify_url(source)
    if url_kind == UrlKind.INVALID:
        raise FetchError("source-invalid", source=source)
    if url_kind == UrlKind.SPOTIFY_COLLECTION:
        raise FetchError("spotify-collection-unsupported")
    return None, url_kind, None


def plan_for(local_file: Path | None, url_kind: UrlKind | None, media_kind: MediaKind | None,
             is_video_wanted: bool = True) -> tuple:
    if local_file is None:
        return SPOTIFY_PLAN if url_kind == UrlKind.SPOTIFY_TRACK else URL_PLAN
    if media_kind == MediaKind.SCORE:
        return SCORE_OPTICAL_PLAN if is_optical_score(local_file) else SCORE_NOTATION_PLAN
    if media_kind == MediaKind.VIDEO and not is_video_wanted:
        return AUDIO_FILE_PLAN
    return {MediaKind.VIDEO: FILE_PLAN, MediaKind.AUDIO: AUDIO_FILE_PLAN, MediaKind.MIDI: MIDI_FILE_PLAN}[media_kind]


def fetch_video_work(source: str, local_file: Path | None, paths: WorkPaths, title: str | None, force: bool,
                     existing_work: dict | None, reporter: ProgressReporter, is_video_wanted: bool = True) -> None:
    """Un video local o una URL de cualquier sitio de yt-dlp. Si la URL es solo audio, o se pidió solo el audio
    (`is_video_wanted` falso), sigue el camino del audio: no baja el video ni hace proxy ni miniatura."""
    first_step = "probe-source" if local_file is not None else "metadata"
    duration: float | None = None
    has_video = True
    if existing_work is not None:
        identity = existing_work
        duration = float(existing_work.get("duration") or 0) or None
        has_video = existing_work.get("kind", MediaKind.VIDEO.value) == MediaKind.VIDEO.value
        reporter.skip(first_step)
    elif local_file is not None:
        with reporter.step(first_step):
            identity = identity_from_file(local_file, title)
            duration = summarize_probe(probe_media(local_file))["duration"]
    else:
        with reporter.step(first_step):
            metadata = fetch_metadata(source, info_file_for(paths))
            identity = identity_from_metadata(source, metadata, title)
            duration = float(metadata.get("duration") or 0) or None
            has_video = metadata_has_video(metadata)
    if not has_video or not is_video_wanted:
        fetch_audio_url_work(source, paths, identity, duration, force, reporter)
        return
    original = paths.video_dir / "original.mkv"
    proxy = Path(existing_work["proxy"]) if existing_work else proxy_path_for(identity["id"])

    original_ready = not should_run(original, force)
    if not original_ready:
        if local_file is not None:
            create_original_from_file(local_file, paths, duration, force, reporter)
        else:
            create_original_from_url(source, paths, duration, force, reporter)
    else:
        for step in ("remux",) if local_file is not None else ("download-video", "download-audio", "merge"):
            reporter.skip(step)

    probe_summary = summarize_probe(probe_media(original))
    duration = probe_summary["duration"]

    if should_run(proxy, force):
        with reporter.step("proxy"):
            write_through_temporary(proxy, lambda destination: run_ffmpeg_checked(
                build_proxy_command(original, probe_summary["audio_codec"], destination),
                "proxy", duration, reporter, decoded_media="video"))
    else:
        reporter.skip("proxy")

    if original_ready:
        extract_audio_wav(paths, original, duration, force, reporter)

    thumbnail = library.thumbnail_file(paths)
    if should_run(thumbnail, force):
        with reporter.step("thumbnail"):
            make_thumbnail(proxy, thumbnail, duration)
    else:
        reporter.skip("thumbnail")
    save_work_file(paths, identity, probe_summary, proxy, MediaKind.VIDEO, original, force, reporter)


def skip_steps(reporter: ProgressReporter, skipped: tuple[str, ...]) -> None:
    for step in skipped:
        reporter.skip(step)


def fetch_audio_url_work(source: str, paths: WorkPaths, identity: dict, duration: float | None, force: bool,
                         reporter: ProgressReporter) -> None:
    """Una URL que solo tiene audio (SoundCloud, Bandcamp...): se baja el audio, sin proxy ni miniatura."""
    skip_steps(reporter, ("download-video", "merge", "proxy", "thumbnail"))
    original = paths.find_original()
    if original is None or force:
        original = download_audio_original(source, paths, reporter, info_file_for(paths))
    else:
        reporter.skip("download-audio")
    info_file_for(paths).unlink(missing_ok=True)
    finish_audio_work(paths, original, identity, force, reporter)


def download_audio_original(url: str, paths: WorkPaths, reporter: ProgressReporter,
                            info_file: Path | None = None) -> Path:
    """Baja solo el audio a Video/original.<extensión del audio> y borra el original anterior de otra extensión."""
    download_dir = paths.video_dir / ".descarga"
    shutil.rmtree(download_dir, ignore_errors=True)
    download_dir.mkdir(parents=True)
    try:
        with reporter.step("download-audio"):
            downloaded = download_stream(url, AUDIO_FORMAT, "audio", download_dir, reporter, info_file)
        for previous in paths.video_dir.glob("original.*"):
            previous.unlink()
        original = paths.video_dir / f"original{downloaded.suffix}"
        os.replace(downloaded, original)
    finally:
        shutil.rmtree(download_dir, ignore_errors=True)
    return original


def finish_audio_work(paths: WorkPaths, original: Path, identity: dict, force: bool,
                      reporter: ProgressReporter) -> None:
    summary = summarize_probe(probe_media(original), requires_video=False)
    extract_audio_wav(paths, original, summary["duration"], force, reporter)
    save_work_file(paths, identity, summary, None, MediaKind.AUDIO, original, force, reporter)


def fetch_audio_file_work(local_file: Path, paths: WorkPaths, title: str | None, force: bool,
                          existing_work: dict | None, reporter: ProgressReporter, is_video_file: bool = False) -> None:
    """Un archivo de audio local: se copia tal cual a Video/original.<ext>, sin proxy ni miniatura. Un archivo de video
    del que solo se pidió el audio (`is_video_file`) copia su pista de audio, sin recodificar, a Video/original.mka."""
    if existing_work is not None:
        identity = existing_work
        duration = float(existing_work.get("duration") or 0) or None
        reporter.skip("probe-source")
    else:
        with reporter.step("probe-source"):
            identity = identity_from_file(local_file, title)
            duration = summarize_probe(probe_media(local_file), requires_video=False)["duration"]
    original = paths.video_dir / (AUDIO_TRACK_ORIGINAL if is_video_file else f"original{local_file.suffix.lower()}")
    kept = paths.find_original()
    if force or kept is None:
        for previous in paths.video_dir.glob("original.*"):
            previous.unlink()
        with reporter.step("copy-source"):
            if is_video_file:
                write_through_temporary(original, lambda destination: run_ffmpeg_checked(
                    build_audio_track_command(local_file, destination), "copy-source", duration, reporter))
            else:
                write_through_temporary(original, lambda destination: shutil.copyfile(local_file, destination))
    else:
        original = kept
        reporter.skip("copy-source")
    finish_audio_work(paths, original, identity, force, reporter)


def fetch_midi_work(local_file: Path, paths: WorkPaths, title: str | None, force: bool,
                    existing_work: dict | None, reporter: ProgressReporter) -> None:
    """Un .mid: sus notas son la fuente "midi" y su audio se renderiza con FluidSynth (si se puede)."""
    if existing_work is not None:
        identity = existing_work
        reporter.skip("probe-source")
    else:
        with reporter.step("probe-source"):
            identity = identity_from_file(local_file, title)
    original = paths.video_dir / "original.mid"
    if should_run(original, force):
        with reporter.step("copy-source"):
            write_through_temporary(original, lambda destination: shutil.copyfile(local_file, destination))
    else:
        reporter.skip("copy-source")
    notes_file = paths.notes_file(MIDI_SOURCE)
    duration = float((existing_work or {}).get("duration") or 0)
    if should_run(notes_file, force):
        with reporter.step("read-midi"):
            duration = import_midi_notes(original, paths.midi_dir)
    else:
        reporter.skip("read-midi")
    render_midi_audio(paths, force, reporter)
    summary = {"duration": round(duration, 3), "fps": 0, "width": 0, "height": 0}
    save_work_file(paths, identity, summary, None, MediaKind.MIDI, original, force, reporter)


def run_score_engine(score: Path, paths: WorkPaths, reporter: ProgressReporter) -> None:
    """Corre engines/omr (import-score) y reenvía sus eventos. Si las notas quedaron pero el PDF grabado falló, el
    evento fail de "engrave" ya salió por `reporter` y fetch sigue; cualquier otra falla lanza el error del motor."""
    run_engine_command(engines.omr_invocation("import_score", [str(score), str(paths.transcription_dir), "--work-folder"]),
                       reporter)


def run_engine_command(invocation: engines.Invocation, reporter: ProgressReporter) -> None:
    """Corre un comando de engines/omr y reenvía sus eventos de progreso (menos el plan, que anuncia quien lo llama)."""
    try:
        process = subprocess.Popen(invocation.command, env=invocation.environment, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool=invocation.command[0]) from error
    last_failure: ErrorInfo | None = None
    output_lines: list[str] = []
    for line in process.stdout:
        event = parse_line(line.rstrip("\n"))
        if event is None:
            output_lines.append(line)
        elif event["event"] == "fail":
            last_failure = ErrorInfo.from_payload(event.get("error"))
            reporter.forward(event)
        elif event["event"] != "plan":
            reporter.forward(event)
    exit_code = process.wait()
    if exit_code == 0 or (exit_code == ENGINE_EXIT_PDF_FAILED and last_failure is not None):
        return
    if last_failure:
        raise CodedError(last_failure.code, last_failure.detail, **last_failure.params)
    raise FetchError("score-import-failed", tail_lines("".join(output_lines), 5), exit_code=exit_code)


def fetch_score_work(local_file: Path, paths: WorkPaths, title: str | None, force: bool,
                     existing_work: dict | None, reporter: ProgressReporter) -> None:
    """Una partitura: el motor OMR la convierte a MusicXML, MIDI, notes.json y PDF; el audio se renderiza con FluidSynth."""
    is_optical = is_optical_score(local_file)
    source = "omr" if is_optical else "notation"
    if existing_work is not None:
        identity = existing_work
        reporter.skip("probe-source")
    else:
        with reporter.step("probe-source"):
            identity = identity_from_file(local_file, title)
    original = paths.video_dir / f"original{local_file.suffix.lower()}"
    if should_run(original, force):
        for previous in paths.video_dir.glob("original.*"):
            previous.unlink()
        with reporter.step("copy-source"):
            write_through_temporary(original, lambda destination: shutil.copyfile(local_file, destination))
    else:
        reporter.skip("copy-source")
    notes_file = paths.notes_file(source)
    if should_run(notes_file, force):
        run_score_engine(original, paths, reporter)
    else:
        for step in SCORE_ENGINE_STEPS[is_optical]:
            reporter.skip(step)
    render_midi_audio(paths, force, reporter, source)
    notes, _ = read_notes_file(notes_file)
    duration = max((note["end"] for note in notes), default=0.0)
    summary = {"duration": round(duration, 3), "fps": 0, "width": 0, "height": 0}
    save_work_file(paths, identity, summary, None, MediaKind.SCORE, original, force, reporter)
    make_score_thumbnail_if_missing(paths, original, force)


def make_score_thumbnail_if_missing(paths: WorkPaths, original: Path, force: bool) -> None:
    """Miniatura de la biblioteca: la primera página de la partitura. No es un paso del plan ni frena la importación;
    si falla se registra y la biblioteca la reintenta al abrirse."""
    thumbnail = library.thumbnail_file(paths)
    if thumbnail.is_file() and not force:
        return
    try:
        make_score_thumbnail(paths, original, thumbnail)
    except CodedError as error:
        logger.warning("Sin miniatura para %s: %s", paths.root, error)


def render_midi_audio(paths: WorkPaths, force: bool, reporter: ProgressReporter, source: str = MIDI_SOURCE) -> None:
    """audio.wav de una obra con notas de `source` (MIDI o partitura). Sin FluidSynth o soundfont la obra igual se abre con sus notas: el aviso va por
    stderr y la app lo muestra al abrirla."""
    if not should_run(paths.audio_file, force):
        reporter.skip("render-midi")
    elif (reason := missing_renderer_reason()) is not None:
        print(f"Aviso: no se renderizó el audio del MIDI: {reason}", file=sys.stderr)
        reporter.skip("render-midi")
    else:
        with reporter.step("render-midi"):
            write_through_temporary(paths.audio_file, lambda destination: render_midi_to_wav(
                paths.midi_file(source), destination))
    if paths.audio_file.is_file():
        reporter.ready(AUDIO_READY_MILESTONE)


def list_search_candidates(query: str, limit: int) -> list[SearchCandidate]:
    """Resultados de una búsqueda de yt-dlp sin bajar nada (el título y, si el buscador lo da, la duración)."""
    command = [
        sys.executable, "-m", "yt_dlp", "--no-update", "--no-warnings", "--flat-playlist", "--dump-json",
        "--playlist-end", str(limit), query,
    ]
    completed = run_command(command, "youtube-search")
    candidates = []
    for line in completed.stdout.splitlines():
        entry = json.loads(line)
        url = entry.get("url") or entry.get("webpage_url")
        if url:
            duration = float(entry["duration"]) if entry.get("duration") else None
            candidates.append(SearchCandidate(url, str(entry.get("title", "")), duration))
    return candidates


def measure_candidate(candidate: SearchCandidate) -> SearchCandidate:
    """YouTube Music no da la duración en la búsqueda: se lee de la ficha de cada resultado."""
    if candidate.duration is not None:
        return candidate
    try:
        duration = float(fetch_metadata(candidate.url).get("duration") or 0) or None
    except FetchError as error:
        logger.warning("Sin duración para %s: %s", candidate.url, error)
        duration = None
    return SearchCandidate(candidate.url, candidate.title, duration)


def find_youtube_match(track: SpotifyTrack) -> SearchCandidate:
    """La versión de estudio de la canción: primero las canciones de YouTube Music (audio oficial), después la
    búsqueda normal de YouTube; gana la que dura lo mismo que en Spotify."""
    music_url = MUSIC_SEARCH_URL.format(query=urllib.parse.quote(track.search_text))
    music = list_search_candidates(music_url, SEARCH_RESULT_LIMIT)
    with ThreadPoolExecutor(max_workers=max(1, len(music))) as executor:
        match = pick_best_candidate(track, list(executor.map(measure_candidate, music)))
    if match is None:
        web = list_search_candidates(f"ytsearch{SEARCH_RESULT_LIMIT}:{track.search_text} official audio",
                                     SEARCH_RESULT_LIMIT)
        match = pick_best_candidate(track, web)
    if match is None:
        raise FetchError("youtube-match-missing", track=track.display_name)
    return match


def fetch_spotify_work(source: str, paths: WorkPaths, title: str | None, force: bool,
                       existing_work: dict | None, reporter: ProgressReporter) -> None:
    """Una canción de Spotify: Spotify no se puede descargar, así que se lee su ficha pública y se baja el audio de la
    mejor coincidencia de YouTube Music o YouTube."""
    reference = parse_spotify_reference(source)
    if reference is None:
        raise FetchError("spotify-track-invalid", source=source)
    track_id = reference[1]
    original = paths.find_original()
    needs_download = force or original is None
    track: SpotifyTrack | None = None
    if existing_work is not None and not needs_download:
        identity = existing_work
        reporter.skip("read-spotify")
    else:
        with reporter.step("read-spotify"):
            track = fetch_spotify_track(track_id)
            identity = existing_work or {
                "id": f"spotify-{track_id}", "title": title or track.display_name,
                "source_url": f"https://open.spotify.com/track/{track_id}", "uploader": ", ".join(track.artists),
            }
    if needs_download and track is not None:
        with reporter.step("find-youtube"):
            match = find_youtube_match(track)
        original = download_audio_original(match.url, paths, reporter)
    else:
        for step in ("find-youtube", "download-audio"):
            reporter.skip(step)
    if original is None:
        raise FetchError("spotify-audio-missing")
    finish_audio_work(paths, original, identity, force, reporter)


def work_has_no_video(document: dict | None) -> bool:
    """La obra ya importada es de solo audio (kind audio)."""
    return document is not None and document.get("kind", MediaKind.VIDEO.value) == MediaKind.AUDIO.value


def record_import_choices(paths: WorkPaths, is_video_wanted: bool, is_lyrics_wanted: bool) -> None:
    """Anota en obra.json lo que se pidió no procesar (solo lo que se desmarcó: sin la clave vale true)."""
    choices = {key: False for key, is_wanted in (("is_video_wanted", is_video_wanted),
                                                  ("is_lyrics_wanted", is_lyrics_wanted)) if not is_wanted}
    if choices:
        update_work_document(paths, lambda document: document.update(choices))


def fetch_work(
    source: str,
    work_dir: str | Path,
    title: str | None = None,
    force: bool = False,
    reporter: ProgressReporter | None = None,
    is_video_wanted: bool = True,
    is_lyrics_wanted: bool = True,
) -> WorkPaths:
    """Arma la carpeta de obra desde una URL (cualquier sitio de yt-dlp o una canción de Spotify) o un archivo local
    (video, audio, MIDI o partitura) y devuelve sus rutas.

    Con `is_video_wanted` falso una fuente con video se importa como obra de solo audio. `is_lyrics_wanted` falso queda
    anotado en obra.json para que la letra no se transcriba sola. Anuncia el plan de pasos y su avance por `reporter`
    (por omisión, stdout). Lanza FetchError si algún paso falla.
    """
    reporter = reporter or ProgressReporter()
    local_file, url_kind, media_kind = resolve_source(source)
    reporter.plan(plan_for(local_file, url_kind, media_kind, is_video_wanted))
    paths = WorkPaths(Path(work_dir).expanduser().resolve())
    paths.video_dir.mkdir(parents=True, exist_ok=True)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    existing_work = read_existing_work(paths, force)
    if media_kind == MediaKind.SCORE and local_file is not None:
        fetch_score_work(local_file, paths, title, force, existing_work, reporter)
    elif media_kind == MediaKind.MIDI and local_file is not None:
        fetch_midi_work(local_file, paths, title, force, existing_work, reporter)
    elif media_kind == MediaKind.AUDIO and local_file is not None:
        fetch_audio_file_work(local_file, paths, title, force, existing_work, reporter)
    elif url_kind == UrlKind.SPOTIFY_TRACK:
        fetch_spotify_work(source, paths, title, force, existing_work, reporter)
    elif local_file is not None and (not is_video_wanted or work_has_no_video(existing_work)):
        fetch_audio_file_work(local_file, paths, title, force, existing_work, reporter, is_video_file=True)
    else:
        fetch_video_work(source, local_file, paths, title, force, existing_work, reporter, is_video_wanted)
    if existing_work is None:
        record_import_choices(paths, is_video_wanted, is_lyrics_wanted)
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
    parser.add_argument("--audio-only", action="store_true", help="no bajar el video: importar solo el audio")
    parser.add_argument("--no-lyrics", action="store_true", help="anotar que la letra no se transcribe sola")
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    parsed = parse_arguments(arguments)
    try:
        fetch_work(parsed.source, parsed.work_dir, parsed.title, parsed.force, is_video_wanted=not parsed.audio_only,
                   is_lyrics_wanted=not parsed.no_lyrics)
    except CodedError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
