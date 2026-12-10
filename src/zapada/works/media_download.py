"""Descargas con yt-dlp: el comando con el entorno de JavaScript que pide YouTube, el avance en bytes, los metadatos y
la búsqueda en YouTube Music de una canción de Spotify."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from zapada.errors import tail_lines
from zapada.progress import ProgressReporter, StepStopped
from zapada.works.media_convert import FetchError, run_command
from zapada.works.spotify import SearchCandidate, SpotifyTrack, pick_best_candidate

logger = logging.getLogger(__name__)

NVM_VERSION_PATTERN = re.compile(r"v(\d+(?:\.\d+)*)")
YT_DLP_PROGRESS_MARK = "@@yt-dlp"
YT_DLP_PROGRESS_TEMPLATE = (
    f"download:{YT_DLP_PROGRESS_MARK} %(progress.downloaded_bytes)s %(progress.total_bytes)s "
    "%(progress.total_bytes_estimate)s"
)
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
MUSIC_SEARCH_URL = "https://music.youtube.com/search?q={query}#songs"
SEARCH_RESULT_LIMIT = 5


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


class DownloadGroup:
    """Downloads that run side by side for one work and fail together: once one fails, `stop` ends the others instead
    of letting them run to the end for a work that will not be created."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen] = []
        self.is_stopped = False

    def add(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.append(process)
            if self.is_stopped:
                process.terminate()

    def stop(self) -> None:
        with self._lock:
            self.is_stopped = True
            for process in self._processes:
                if process.poll() is None:
                    process.terminate()


def download_stream(url: str, format_selector: str, stream_name: str, download_dir: Path,
                    reporter: ProgressReporter, info_file: Path | None = None,
                    group: DownloadGroup | None = None) -> Path:
    """Downloads one stream with yt-dlp, reporting its bytes. In a `group`, a download stopped because another one
    failed raises StepStopped."""
    step = f"download-{stream_name}"
    command = build_download_command(url, format_selector, download_dir / f"{stream_name}.%(ext)s",
                                     info_file if info_file is not None and info_file.is_file() else None)
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   errors="replace")
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool="yt-dlp") from error
    if group is not None:
        group.add(process)
    output: list[str] = []
    for line in process.stdout:
        progress = parse_yt_dlp_progress_line(line)
        if progress is None:
            output.append(line)
        else:
            reporter.update(step, progress[0], progress[1], "bytes")
    process.wait()
    if process.returncode != 0 and group is not None and group.is_stopped:
        raise StepStopped(step)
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
