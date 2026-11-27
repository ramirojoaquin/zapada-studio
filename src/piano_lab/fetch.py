"""Descarga un video (URL o archivo local) y arma la carpeta de obra. Contrato en docs/formats.md."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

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


class FetchError(RuntimeError):
    """Falla explícita de un paso de fetch, con el mensaje listo para el usuario."""


ProgressCallback = Callable[[str, "float | None"], None]


def print_progress(step: str, fraction: float | None) -> None:
    suffix = "" if fraction is None else f" ({fraction:.0%})"
    print(f"{step}{suffix}", flush=True)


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


def write_through_temporary(final_path: Path, build_command, description: str) -> None:
    """Ejecuta el comando contra un temporal y lo renombra recién cuando terminó bien."""
    final_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = final_path.with_name(f".{final_path.stem}.part{final_path.suffix}")
    try:
        run_command(build_command(temporary_path), description)
        os.replace(temporary_path, final_path)
    finally:
        temporary_path.unlink(missing_ok=True)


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
        "-N", "16", "--no-progress", "--no-warnings", "-f", format_selector,
        "-o", str(output_template),
        "--print", "after_move:%(filepath)s\t%(filesize|0)s",
        url,
    ]


def parse_download_report(stdout: str) -> tuple[Path, int]:
    lines = [line for line in stdout.splitlines() if "\t" in line]
    if not lines:
        raise FetchError("yt-dlp no informó el archivo descargado")
    file_path, _, expected_size = lines[-1].partition("\t")
    return Path(file_path), int(expected_size) if expected_size.isdigit() else 0


def download_stream(url: str, format_selector: str, stream_name: str, download_dir: Path) -> Path:
    command = build_download_command(url, format_selector, download_dir / f"{stream_name}.%(ext)s")
    completed = run_command(command, f"la descarga de {stream_name}")
    file_path, expected_size = parse_download_report(completed.stdout)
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


def verify_decode(path: Path, on_progress: ProgressCallback) -> None:
    """Decodifica todo el archivo; los avisos conocidos del Opus de YouTube no cuentan como falla."""
    on_progress("Verificando que el original decodifica completo", None)
    base = ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"]
    strict = subprocess.run(base[:3] + ["-xerror"] + base[3:], capture_output=True, text=True, check=False)
    if strict.returncode == 0 and not decode_error_lines(strict.stderr):
        return
    relaxed = subprocess.run(base, capture_output=True, text=True, check=False)
    problems = decode_error_lines(relaxed.stderr)
    if relaxed.returncode != 0 or problems:
        detail = "\n".join(problems[-5:]) or f"código {relaxed.returncode}"
        raise FetchError(f"El original no decodifica completo:\n{detail}")


def build_remux_command(source: Path, destination: Path) -> list[str]:
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0",
        "-c", "copy", str(destination),
    ]


def create_original_from_url(url: str, paths: WorkPaths, on_progress: ProgressCallback) -> None:
    download_dir = paths.video_dir / ".descarga"
    shutil.rmtree(download_dir, ignore_errors=True)
    download_dir.mkdir(parents=True)
    try:
        on_progress("Descargando video y audio", None)
        with ThreadPoolExecutor(max_workers=2) as executor:
            video_job = executor.submit(download_stream, url, VIDEO_FORMAT, "video", download_dir)
            audio_job = executor.submit(download_stream, url, AUDIO_FORMAT, "audio", download_dir)
            video_file, audio_file = video_job.result(), audio_job.result()
        on_progress("Uniendo video y audio en Video/original.mkv", 0.4)
        write_through_temporary(
            paths.video_dir / "original.mkv",
            lambda destination: [
                "ffmpeg", "-v", "error", "-y", "-i", str(video_file), "-i", str(audio_file),
                "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(destination),
            ],
            "la unión de video y audio",
        )
    finally:
        shutil.rmtree(download_dir, ignore_errors=True)


def create_original_from_file(source: Path, paths: WorkPaths, on_progress: ProgressCallback) -> None:
    on_progress("Remuxando el archivo local a Video/original.mkv", 0.4)
    write_through_temporary(
        paths.video_dir / "original.mkv",
        lambda destination: build_remux_command(source, destination),
        "el remux del archivo local",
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


def resolve_identity(source: str, local_file: Path | None, title_override: str | None) -> dict:
    """Id, título y origen de la obra; para URLs consulta yt-dlp."""
    if local_file is not None:
        return {
            "id": slugify_filename(local_file.name),
            "title": title_override or local_file.stem,
            "source_url": local_file.resolve().as_uri(),
            "uploader": "",
        }
    metadata = fetch_metadata(source)
    return {
        "id": metadata["id"],
        "title": title_override or metadata.get("title", metadata["id"]),
        "source_url": metadata.get("webpage_url", source),
        "uploader": metadata.get("uploader", ""),
    }


def fetch_work(
    source: str,
    work_dir: str | Path,
    title: str | None = None,
    force: bool = False,
    on_progress: ProgressCallback | None = None,
) -> WorkPaths:
    """Arma la carpeta de obra desde una URL o un archivo local y devuelve sus rutas.

    on_progress(paso, fraccion) recibe el paso en curso en español y la fracción
    global entre 0 y 1 al empezar cada paso (None si no se puede medir).
    Lanza FetchError si algún paso falla.
    """
    notify = on_progress or print_progress
    title_override = title
    notify("Preparando", 0.0)
    local_file = Path(source).expanduser() if Path(source).expanduser().is_file() else None
    paths = WorkPaths(Path(work_dir).expanduser().resolve())
    paths.video_dir.mkdir(parents=True, exist_ok=True)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    original = paths.video_dir / "original.mkv"

    existing_work = None
    if paths.work_file.is_file() and not force:
        existing_work = json.loads(paths.work_file.read_text(encoding="utf-8"))
    identity = existing_work or resolve_identity(source, local_file, title_override)
    proxy = Path(existing_work["proxy"]) if existing_work else proxy_path_for(identity["id"])

    if should_run(original, force):
        if local_file is not None:
            create_original_from_file(local_file, paths, notify)
        else:
            create_original_from_url(source, paths, notify)
        verify_decode(original, notify)
    else:
        notify("Original: ya existe, se omite", 0.5)

    probe_summary = summarize_probe(probe_media(original))

    if should_run(proxy, force):
        notify("Armando el proxy all-intra de 720p", 0.55)
        write_through_temporary(
            proxy,
            lambda destination: build_proxy_command(original, probe_summary["audio_codec"], destination),
            "la creación del proxy",
        )
    else:
        notify("Proxy: ya existe, se omite", 0.55)

    if should_run(paths.audio_file, force):
        notify("Extrayendo audio.wav (PCM 16 bit, 44.1 kHz, estéreo)", 0.8)
        write_through_temporary(
            paths.audio_file, lambda destination: build_audio_command(original, destination),
            "la extracción de audio.wav",
        )
    else:
        notify("audio.wav: ya existe, se omite", 0.8)

    if should_run(paths.work_file, force):
        write_json_atomically(
            paths.work_file,
            build_work_document(
                identity["id"], identity["title"], identity["source_url"], identity["uploader"],
                probe_summary, proxy,
            ),
        )
        notify("obra.json escrito", 0.95)
    else:
        notify("obra.json: ya existe, se omite", 0.95)
    notify(f"Listo: {paths.root}", 1.0)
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
