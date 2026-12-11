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
import tempfile
import unicodedata
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path

from zapada.audio.soundfont import missing_renderer_reason, render_midi_to_wav
from zapada.errors import CodedError, ErrorInfo, run_cli, tail_lines
from zapada.files import atomic_destination, file_lock, write_json_atomically
from zapada.progress import PlannedStep, ProgressReporter, parse_line
from zapada.runtime import engines, locations
from zapada.transcription.midi_import import MIDI_SOURCE, import_midi_notes
from zapada.transcription.notes_io import read_notes_file
from zapada.works import library
from zapada.works.media import (
    MediaKind,
    UrlKind,
    classify_url,
    detect_media_kind,
    is_optical_score,
    parse_spotify_reference,
)
from zapada.works.media_convert import (
    FetchError,
    build_audio_command,
    build_audio_track_command,
    build_merge_command,
    build_proxy_command,
    build_remux_command,
    make_thumbnail,
    probe_media,
    run_ffmpeg_checked,
    summarize_probe,
)
from zapada.works.media_download import (
    DownloadGroup,
    download_stream,
    fetch_metadata,
    find_youtube_match,
    metadata_has_video,
)
from zapada.works.media_listing import download_thumbnail_bytes
from zapada.works.pipeline import AUDIO_MILESTONE
from zapada.works.spotify import SpotifyTrack
from zapada.works.spotify import fetch_track as fetch_spotify_track
from zapada.works.work import (
    WORK_FILE_UNREADABLE,
    WorkPaths,
    fold_pending_mode,
    read_work_document,
    update_work_document,
)

logger = logging.getLogger(__name__)

VIDEO_FORMAT = "bestvideo[vcodec^=avc1][height<=1080]/bestvideo[height<=1080]/bestvideo"
AUDIO_FORMAT = "bestaudio[acodec=opus]/bestaudio"
# Original de una obra de solo audio sacada de un archivo de video: su pista de audio, sin recodificar.
AUDIO_TRACK_ORIGINAL = "original.mka"

# Grupos de pasos: la interfaz muestra cada grupo como una fila y deja los pasos para desplegar (docs/formats.md).
GROUP_DOWNLOAD = "download"
GROUP_READ_FILE = "read-file"
GROUP_PREPARE_VIDEO = "prepare-video"
GROUP_READ_SCORE = "read-score"
# What fetch produces in obra.json. Redoing fetch replaces only these and keeps everything else the work gathered
# afterwards: the title and artist the user edited, its creation date (the library order), its mode, mixer, lyrics
# language and import choices.
FETCHED_FIELDS = ("version", "id", "source_url", "uploader", "duration", "fps", "width", "height", "kind", "original",
                  "proxy", "audio")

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


def slugify_filename(file_name: str) -> str:
    stem = Path(file_name).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", ascii_stem).strip("-")
    if not slug:
        raise FetchError("invalid-work-id", name=file_name)
    return slug


def proxy_path_for(work_id: str) -> Path:
    return locations.proxies_dir() / f"{work_id}-720-intra.mp4"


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
    group = DownloadGroup()

    def download_video() -> Path:
        with reporter.step("download-video"):
            return download_stream(url, VIDEO_FORMAT, "video", download_dir, reporter, info_file, group)

    def download_audio_and_extract() -> Path:
        with reporter.step("download-audio"):
            audio_file = download_stream(url, AUDIO_FORMAT, "audio", download_dir, reporter, info_file, group)
        extract_audio_wav(paths, audio_file, duration, force, reporter)
        return audio_file

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            video_future = executor.submit(download_video)
            audio_future = executor.submit(download_audio_and_extract)
            finished, _ = wait((video_future, audio_future), return_when=FIRST_EXCEPTION)
            failure = next((future.exception() for future in finished if future.exception() is not None), None)
            if failure is not None:
                group.stop()
                raise failure
            video_file, audio_file = video_future.result(), audio_future.result()
        with reporter.step("merge"), atomic_destination(paths.video_dir / "original.mkv") as destination:
            run_ffmpeg_checked(build_merge_command(video_file, audio_file, destination), "merge", duration, reporter)
    finally:
        shutil.rmtree(download_dir, ignore_errors=True)
        info_file.unlink(missing_ok=True)


def create_original_from_file(source: Path, paths: WorkPaths, duration: float | None, force: bool,
                              reporter: ProgressReporter) -> None:
    """El remux y la extracción de audio.wav leen el archivo de origen a la vez: el audio queda listo sin esperar."""
    def remux() -> None:
        with reporter.step("remux"), atomic_destination(paths.video_dir / "original.mkv") as destination:
            run_ffmpeg_checked(build_remux_command(source, destination), "remux", duration, reporter)

    with ThreadPoolExecutor(max_workers=2) as executor:
        remux_future = executor.submit(remux)
        audio_future = executor.submit(extract_audio_wav, paths, source, duration, force, reporter)
        remux_future.result()
        audio_future.result()


def build_work_document(
    work_id: str, title: str, source_url: str, uploader: str, probe_summary: dict, proxy: Path | None,
    kind: MediaKind = MediaKind.VIDEO, original: str = "Video/original.mkv", artist: str = "",
) -> dict:
    return {
        "version": 1,
        "id": work_id,
        "title": title,
        "source_url": source_url,
        "uploader": uploader,
        "artist": artist,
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
        "artist": "",
    }


def artist_from_metadata(metadata: dict) -> str:
    """El artista que declara el sitio: `artist` (SoundCloud, Bandcamp, YouTube Music), si no `artists` o `creator`.
    Sin ninguno queda vacío: el canal que subió el video (`uploader`) no es el artista."""
    artists = metadata.get("artists")
    if metadata.get("artist"):
        return str(metadata["artist"])
    if isinstance(artists, list) and artists:
        return ", ".join(str(artist) for artist in artists)
    return str(metadata.get("creator") or "")


def identity_from_metadata(source: str, metadata: dict, title_override: str | None) -> dict:
    """Título, artista y canal de la ficha de yt-dlp. Con `track` y artista (YouTube Music, Bandcamp) el título es el
    nombre de la canción, sin el "Artista - " ni el "(Official Video)" que suele traer el título del video."""
    artist = artist_from_metadata(metadata)
    title = metadata.get("track") if artist and metadata.get("track") else metadata.get("title", metadata["id"])
    return {
        "id": metadata["id"],
        "title": title_override or title,
        "source_url": metadata.get("webpage_url", source),
        "uploader": metadata.get("uploader", ""),
        "artist": artist,
    }


def extract_audio_wav(paths: WorkPaths, source: Path, duration: float | None, force: bool,
                      reporter: ProgressReporter) -> None:
    """audio.wav desde `source` (el audio bajado, el archivo local o el original), leyéndolo entero: los errores de
    decodificación hacen fallar el paso. Al terminar avisa el hito "audio" (también si ya existía)."""
    if should_run(paths.audio_file, force):
        with reporter.step("audio-wav"), atomic_destination(paths.audio_file) as destination:
            run_ffmpeg_checked(build_audio_command(source, destination), "audio-wav", duration, reporter,
                               decoded_media="audio")
    else:
        reporter.skip("audio-wav")
    reporter.ready(AUDIO_MILESTONE)


def merge_fetched_fields(document: dict, fetched: dict) -> None:
    """`document` (obra.json as it is) with the FETCHED_FIELDS of `fetched`, in the order of a new obra.json. A new
    work takes all of `fetched`."""
    kept = {key: value for key, value in document.items() if key not in FETCHED_FIELDS}
    document.clear()
    document.update(fetched)
    document.update(kept)


def save_work_file(paths: WorkPaths, identity: dict, summary: dict, proxy: Path | None, kind: MediaKind,
                   original: Path, force: bool, reporter: ProgressReporter) -> None:
    """Writes obra.json, or with `force` updates what fetch produces in it (merge_fetched_fields). An unreadable
    obra.json is replaced: redoing fetch is how the user repairs it (the redo already backed it up)."""
    if not should_run(paths.work_file, force):
        reporter.skip("work-file")
        return
    with reporter.step("work-file"):
        fetched = build_work_document(
            identity["id"], identity["title"], identity["source_url"], identity["uploader"], summary, proxy,
            kind=kind, original=original.relative_to(paths.root).as_posix(), artist=identity.get("artist", ""))
        try:
            update_work_document(paths, lambda document: merge_fetched_fields(document, fetched),
                                 is_creation_allowed=True)
        except CodedError as error:
            if error.info.code != WORK_FILE_UNREADABLE:
                raise
            logger.warning("Replacing the unreadable %s: %s", paths.work_file, error)
            with file_lock(paths.work_file):
                write_json_atomically(paths.work_file, fetched)
        fold_pending_mode(paths)


def read_existing_work(paths: WorkPaths, force: bool) -> dict | None:
    """The obra.json of a work fetched before, which a fetch without `force` reuses; None for a new work or a redo."""
    if paths.work_file.is_file() and not force:
        return read_work_document(paths)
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
        with reporter.step("proxy"), atomic_destination(proxy) as destination:
            run_ffmpeg_checked(build_proxy_command(original, probe_summary["audio_codec"], destination),
                               "proxy", duration, reporter, decoded_media="video")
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
    """Una URL que solo tiene audio (SoundCloud, Bandcamp...): se baja el audio, sin proxy; la miniatura es la
    carátula que da el sitio (COMP-24)."""
    skip_steps(reporter, ("download-video", "merge", "proxy"))
    original = paths.find_original()
    if original is None or force:
        original = download_audio_original(source, paths, reporter, info_file_for(paths))
    else:
        reporter.skip("download-audio")
    make_site_thumbnail(info_file_for(paths), library.thumbnail_file(paths), force, reporter)
    info_file_for(paths).unlink(missing_ok=True)
    finish_audio_work(paths, original, identity, force, reporter)


def make_site_thumbnail(info_file: Path, target: Path, force: bool, reporter: ProgressReporter) -> None:
    """La carátula del sitio (`thumbnail` de la ficha de yt-dlp) como miniatura de la obra. Es un adorno: si no hay
    ficha, enlace o imagen, la obra queda sin miniatura (la biblioteca dibuja el ícono) y el paso no falla."""
    if not should_run(target, force) or not info_file.is_file():
        reporter.skip("thumbnail")
        return
    with reporter.step("thumbnail"), tempfile.TemporaryDirectory(prefix="zapada-cover-") as folder:
        try:
            metadata = json.loads(info_file.read_text(encoding="utf-8"))
            cover_url = metadata.get("thumbnail") or ""
            if not cover_url:
                return
            cover = Path(folder) / "cover"
            cover.write_bytes(download_thumbnail_bytes(cover_url))
            make_thumbnail(cover, target, 0.0, is_still=True)
        except (FetchError, OSError, ValueError) as error:
            logger.warning("Sin carátula del sitio para %s: %s", target.parent.parent, error)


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
        with reporter.step("copy-source"), atomic_destination(original) as destination:
            if is_video_file:
                run_ffmpeg_checked(build_audio_track_command(local_file, destination), "copy-source", duration,
                                   reporter)
            else:
                shutil.copyfile(local_file, destination)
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
        with reporter.step("copy-source"), atomic_destination(original) as destination:
            shutil.copyfile(local_file, destination)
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
    run_engine_command(engines.omr_invocation("import_score",
                                              [str(score), str(paths.transcription_dir), "--work-folder"]),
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
    """Una partitura: el motor OMR la convierte a MusicXML, MIDI, notes.json y PDF; el audio se renderiza con
    FluidSynth."""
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
        with reporter.step("copy-source"), atomic_destination(original) as destination:
            shutil.copyfile(local_file, destination)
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


def render_midi_audio(paths: WorkPaths, force: bool, reporter: ProgressReporter, source: str = MIDI_SOURCE) -> None:
    """audio.wav de una obra con notas de `source` (MIDI o partitura). Sin FluidSynth o soundfont la obra igual se abre
    con sus notas: el aviso va por stderr y la app lo muestra al abrirla."""
    if not should_run(paths.audio_file, force):
        reporter.skip("render-midi")
    elif (reason := missing_renderer_reason()) is not None:
        print(f"Aviso: no se renderizó el audio del MIDI: {reason}", file=sys.stderr)
        reporter.skip("render-midi")
    else:
        with reporter.step("render-midi"), atomic_destination(paths.audio_file) as destination:
            render_midi_to_wav(paths.midi_file(source), destination)
    if paths.audio_file.is_file():
        reporter.ready(AUDIO_MILESTONE)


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
                "artist": ", ".join(track.artists),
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

    def run() -> int:
        fetch_work(parsed.source, parsed.work_dir, parsed.title, parsed.force, is_video_wanted=not parsed.audio_only,
                   is_lyrics_wanted=not parsed.no_lyrics)
        return 0

    return run_cli(run)


if __name__ == "__main__":
    sys.exit(main())
