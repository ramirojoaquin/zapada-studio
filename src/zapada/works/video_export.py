"""Exportación de video (VID-01 a VID-04): un MP4 H.264 con AAC de los visores del escenario y la mezcla actual,
armado aparte de la vista en vivo. Contrato en docs/formats.md ("Exportación de video").

El trabajo corre en 3 frentes a la vez:

- el audio: la mezcla con el mismo pipeline que el proxy de Optimizar (`mix_proxy.write_mix_range`), en un proceso
  propio, a un WAV intermedio;
- los cuadros: varios procesos de dibujo (`zapada.app.viewers.video_frames`), cada uno con sus escenas fuera de pantalla
  armadas una sola vez, dibujan cuadros sueltos en un búfer compartido; este proceso los pasa en orden a ffmpeg por
  un pipe (sin PNG en disco), que codifica la imagen sola;
- al final ffmpeg une imagen y audio sin recodificar la imagen.

Uso (lo encola la app como trabajo de CPU): python -m zapada.works.video_export <carpeta-obra> --output <archivo.mp4> ...
"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import multiprocessing
import os
import queue as queue_module
import signal
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from zapada.app.work.view_state import (
    MAX_STAGE_SLOTS,
    ROLL_MODES,
    VIEW_FILE_NAME,
    VIEWERS,
    clamp_lookahead,
    read_view_file,
)
from zapada.audio.equalizer import EqChain
from zapada.audio.mix_pipeline import MixPipeline, mix_speed
from zapada.audio.mix_proxy import eq_arguments, mix_source_paths, parse_eq, parse_gain, write_mix_range
from zapada.audio.mix_state import NO_CURATION, is_original_mix, load_mix_state, source_eqs, source_gains, source_pans
from zapada.audio.takes import read_takes, take_sources, take_videos
from zapada.audio.track_mix import open_sources
from zapada.errors import CodedError, ErrorInfo, tail_lines
from zapada.progress import PlannedStep, ProgressReporter
from zapada.separation.curated_tracks import read_curated_tracks
from zapada.separation.stems import OTHERS_STEM, read_manifest_or_none
from zapada.works import library
from zapada.works.parts import Part, available_parts
from zapada.works.pipeline import EXPORT_VIDEO_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

STAGE_ID = EXPORT_VIDEO_STAGE
PREPARE_STEP = "prepare-export"
AUDIO_STEP = "render-audio"
FRAMES_STEP = "render-frames"
MUX_STEP = "mux-video"
ORIENTATIONS = {"landscape": (1920, 1080), "portrait": (1080, 1920)}
DEFAULT_ORIENTATION = "landscape"
FRAME_RATES = (30, 60)
DEFAULT_FPS = 30
ENCODERS = ("auto", "nvenc", "libx264")
# Recuadro con el video de la cámara de las tomas: la esquina, su ancho (parte del ancho del cuadro) y el margen.
TAKE_VIDEO_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
DEFAULT_TAKE_VIDEO_CORNER = "bottom-right"
TAKE_VIDEO_WIDTH_SHARE = 0.3
TAKE_VIDEO_MARGIN_SHARE = 0.02
NVENC_ENCODER = "h264_nvenc"
X264_ENCODER = "libx264"
# La franja del video original arriba de los visores, como el escenario en pantalla (video 270 y visores 404).
VIDEO_BAND_SHARE = 0.4
# Partes del visor de piano en el orden del modo; por omisión las de la app (teclado 104, notas 300).
DEFAULT_PIANO_SIZES = {"scroll": (104, 300), "falling": (300, 104)}
BACKGROUND_COLOR = "0x0e1014"  # theme.BACKGROUND, sin importar Qt en este proceso
AUDIO_BITRATE = "192k"
FFMPEG_LOG_LINES = 20
RESULT_POLL_SECONDS = 0.5
# Búfer compartido: cuadros en vuelo por proceso de dibujo (uno dibujándose y otro esperando turno para el pipe).
SLOTS_PER_WORKER = 3
# Procesos de dibujo: medido en docs/app.md ("Exportar video"). Un cuadro de 1080p cuesta de 3 a 6 ms por visor y el
# pipe al encoder llega a unos 185 cuadros por segundo; con 2 procesos BAND sale igual de rápido que con 3 o 4 y con
# 360 MB menos de RAM, porque el cuello es el pipe y el encoder.
MAX_FRAME_WORKERS = 2


class ExportCancelled(Exception):
    """El trabajo se canceló (SIGTERM de la cola): se borran los intermedios y el archivo a medio escribir."""


@dataclass(frozen=True)
class ExportSlot:
    """Un visor del video y la pista de la parte que muestra (ya resuelta: nunca vacía)."""

    viewer: str
    part: str


@dataclass(frozen=True)
class FramePlan:
    """Todo lo que un proceso de dibujo necesita para armar sus escenas una vez y dibujar cualquier cuadro. Se pasa
    entre procesos, así que solo lleva valores simples."""

    work_root: Path
    width: int
    height: int
    fps: int
    start_seconds: float
    speed: float
    frame_count: int
    slots: tuple[ExportSlot, ...] = ()
    split_sizes: tuple[int, int] = (1, 1)
    piano_sizes: tuple[int, int] = DEFAULT_PIANO_SIZES["scroll"]
    roll_mode: str = "scroll"
    lookahead_seconds: float = 4.0
    main_sources: tuple[str, ...] = ()
    tablature_instrument: str = ""
    staff_key: str = ""
    # Opciones de los visores (cuerdas, digitación, batería, voz y pentagrama), las de view.json
    # (`stage.viewer_options`).
    viewer_options: dict[str, dict[str, str | int | bool | list[str]]] = field(default_factory=dict)
    # El aspecto del karaoke (los ajustes de la app, LYR-07); lo que falta vale lo de fábrica.
    karaoke_style: dict[str, str | int] = field(default_factory=dict)
    transpose: int = 0
    video_band_height: int = 0
    language: str = ""

    @property
    def frame_bytes(self) -> int:
        return self.width * self.height * 4

    def media_seconds(self, frame_index: int) -> float:
        """El instante de la obra que muestra el cuadro `frame_index` (VID: respeta la velocidad)."""
        return self.start_seconds + frame_index / self.fps * self.speed

    def stage_top(self) -> int:
        """Dónde empiezan los visores: debajo de la franja del video original (0 sin video)."""
        return self.video_band_height


@dataclass
class ExportRequest:
    """Lo que pide la persona (o el CLI): con None, el valor sale de view.json, de obra.json o de la obra."""

    work_root: Path
    output: Path
    orientation: str = DEFAULT_ORIENTATION
    fps: int = DEFAULT_FPS
    viewers: list[tuple[str, str]] | None = None
    split_sizes: tuple[int, int] | None = None
    piano_sizes: tuple[int, int] | None = None
    roll_mode: str | None = None
    lookahead_seconds: float | None = None
    source: str | None = None
    compare: str | None = None
    tablature_instrument: str | None = None
    play_along_track: str | None = None
    has_background_video: bool = False
    # Esquina del recuadro con el video de la cámara de las tomas; vacío es sin recuadro.
    take_video_corner: str = ""
    start_seconds: float | None = None
    end_seconds: float | None = None
    speed: float = 1.0
    pitch_semitones: int = 0
    # Afinación fina (cents y La de referencia) en semitonos: solo mueve el audio, los visores siguen por semitonos.
    fine_semitones: float = 0.0
    is_coupled: bool = False
    gains: dict[str, float] | None = None
    pans: dict[str, float] | None = None
    equalizers: dict[str, EqChain] | None = None
    is_original_audio: bool = False
    encoder: str = "auto"
    workers: int | None = None
    language: str = ""
    karaoke_style: dict[str, str | int] | None = None


@dataclass(frozen=True)
class AudioPlan:
    """La mezcla del video: los archivos y sus ganancias (o el audio original solo) y el tramo a renderizar."""

    source_paths: dict[str, str]
    gains: dict[str, float]
    pans: dict[str, float]
    sample_rate: int
    total_frames: int
    start_frame: int
    end_frame: int
    speed: float
    pitch_semitones: int
    is_coupled: bool
    output_frames: int
    fine_semitones: float = 0.0
    equalizers: dict[str, EqChain] = field(default_factory=dict)


@dataclass(frozen=True)
class TakeVideoPlan:
    """El video de una toma que entra en el recuadro: el archivo y el segundo de la obra en que empieza (puede ser
    negativo por la latencia de la cámara)."""

    path: Path
    start_seconds: float


@dataclass(frozen=True)
class ExportPlan:
    frames: FramePlan
    audio: AudioPlan
    background_video: Path | None
    duration_seconds: float
    take_videos: tuple[TakeVideoPlan, ...] = ()
    take_video_corner: str = ""
    encoder: str = X264_ENCODER
    worker_count: int = 1
    temporary_files: dict[str, Path] = field(default_factory=dict)


# Argumentos ---------------------------------------------------------------------------------------------------------


def parse_karaoke_value(text: str) -> tuple[str, str | int]:
    """Un valor del aspecto del karaoke, `nombre=valor` (`current_size=32`, `fill_color=#ffd166`): los tamaños y las
    líneas son enteros; los colores, texto."""
    from zapada.app.viewers.voice.karaoke_style import COLOR_FIELDS, LIMITS

    name, separator, value = text.partition("=")
    if not separator or name not in (*LIMITS, *COLOR_FIELDS):
        raise argparse.ArgumentTypeError(f"valor del karaoke inválido: {text!r} (se espera nombre=valor)")
    if name in COLOR_FIELDS:
        return name, value
    try:
        return name, int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"valor del karaoke inválido: {text!r} (se espera un entero)") from error


def parse_pair(text: str) -> tuple[int, int]:
    first, separator, second = text.partition(",")
    try:
        pair = (int(first), int(second))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"par inválido: {text!r} (se espera a,b)") from error
    if not separator or min(pair) < 0 or sum(pair) == 0:
        raise argparse.ArgumentTypeError(f"par inválido: {text!r} (enteros no negativos que no suman 0)")
    return pair


def parse_viewer(text: str) -> tuple[str, str]:
    viewer, _separator, part = text.partition(":")
    if not viewer:
        raise argparse.ArgumentTypeError(f"visor inválido: {text!r} (se espera visor[:parte])")
    return viewer, part


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=STAGE_ID, description="Exporta un video con los visores y la mezcla actual")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--orientation", choices=tuple(ORIENTATIONS), default=DEFAULT_ORIENTATION)
    parser.add_argument("--fps", type=int, choices=FRAME_RATES, default=DEFAULT_FPS)
    parser.add_argument("--viewer", type=parse_viewer, action="append", dest="viewers")
    parser.add_argument("--no-viewers", action="store_true", help="solo el video original, sin visores")
    parser.add_argument("--split-sizes", type=parse_pair)
    parser.add_argument("--piano-sizes", type=parse_pair)
    parser.add_argument("--roll-mode", choices=ROLL_MODES)
    parser.add_argument("--lookahead", type=float)
    parser.add_argument("--source")
    parser.add_argument("--compare")
    parser.add_argument("--tablature-instrument")
    parser.add_argument("--play-along-track")
    parser.add_argument("--background-video", action="store_true")
    parser.add_argument("--take-video", choices=TAKE_VIDEO_CORNERS, help="esquina del recuadro con la cámara de las tomas")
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
    parser.add_argument("--encoder", choices=ENCODERS, default="auto")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--language", default="")
    parser.add_argument("--karaoke", type=parse_karaoke_value, action="append",
                        help="aspecto del karaoke, nombre=valor (por omisión el de fábrica)")
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> ExportRequest:
    options = build_parser().parse_args(arguments)
    viewers = [] if options.no_viewers else options.viewers
    return ExportRequest(
        work_root=options.work_root, output=options.output.expanduser(), orientation=options.orientation,
        fps=options.fps, viewers=viewers, split_sizes=options.split_sizes, piano_sizes=options.piano_sizes,
        roll_mode=options.roll_mode, lookahead_seconds=options.lookahead, source=options.source,
        compare=options.compare, tablature_instrument=options.tablature_instrument,
        play_along_track=options.play_along_track, has_background_video=options.background_video,
        take_video_corner=options.take_video or "",
        start_seconds=options.start, end_seconds=options.end, speed=options.speed, pitch_semitones=options.pitch,
        fine_semitones=options.fine, is_coupled=options.coupled, gains=dict(options.gain) if options.gain else None,
        pans=dict(options.pan) if options.pan else None, equalizers=dict(options.eq) if options.eq else None,
        is_original_audio=options.original_audio, encoder=options.encoder, workers=options.workers,
        language=options.language, karaoke_style=dict(options.karaoke) if options.karaoke else None)


def build_arguments(request: ExportRequest) -> list[str]:
    """Argumentos del CLI para encolar la exportación (la inversa de `request_from_arguments`)."""
    arguments = [STAGE_ID, str(request.work_root), "--output", str(request.output),
                 "--orientation", request.orientation, "--fps", str(request.fps)]
    if request.viewers is not None:
        if not request.viewers:
            arguments.append("--no-viewers")
        for viewer, part in request.viewers:
            arguments += ["--viewer", f"{viewer}:{part}" if part else viewer]
    pairs = (("--split-sizes", request.split_sizes), ("--piano-sizes", request.piano_sizes))
    arguments += [item for flag, pair in pairs if pair is not None for item in (flag, f"{pair[0]},{pair[1]}")]
    texts = (("--roll-mode", request.roll_mode), ("--source", request.source), ("--compare", request.compare),
             ("--tablature-instrument", request.tablature_instrument),
             ("--play-along-track", request.play_along_track))
    arguments += [item for flag, value in texts if value for item in (flag, value)]
    numbers = (("--lookahead", request.lookahead_seconds), ("--start", request.start_seconds),
               ("--end", request.end_seconds))
    arguments += [item for flag, value in numbers if value is not None for item in (flag, repr(float(value)))]
    if request.has_background_video:
        arguments.append("--background-video")
    if request.take_video_corner:
        arguments += ["--take-video", request.take_video_corner]
    arguments += ["--speed", repr(float(request.speed)), "--pitch", str(request.pitch_semitones),
                  "--fine", repr(float(request.fine_semitones))]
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
    arguments += ["--encoder", request.encoder]
    if request.workers is not None:
        arguments += ["--workers", str(request.workers)]
    if request.language:
        arguments += ["--language", request.language]
    for name, value in sorted((request.karaoke_style or {}).items()):
        arguments += ["--karaoke", f"{name}={value}"]
    return arguments


# Plan ---------------------------------------------------------------------------------------------------------------


def frame_count(duration_seconds: float, fps: int) -> int:
    return max(1, round(duration_seconds * fps))


def video_band_height(height: int, has_viewers: bool) -> int:
    """Alto de la franja del video original: toda la imagen sin visores; si no, el 40 % (par, para el 4:2:0)."""
    if not has_viewers:
        return height
    return round(height * VIDEO_BAND_SHARE / 2) * 2


def background_video_path(paths: WorkPaths, document: dict) -> Path | None:
    """El video de fondo: el proxy de la obra (all-intra, saltos rápidos) si existe; si no, el original con video."""
    proxy = document.get("proxy")
    if proxy and Path(proxy).is_file():
        return Path(proxy)
    original = paths.find_original()
    if original is None or not has_video_stream(original):
        return None
    return original


def has_video_stream(path: Path) -> bool:
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                             "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=False)
    return result.returncode == 0 and "video" in result.stdout


def resolve_slots(request: ExportRequest, parts: list[Part], view_slots: list[tuple[str, str]],
                  play_along_track: str | None) -> tuple[ExportSlot, ...]:
    """Los visores del video con su parte resuelta (vacío es la parte del usuario), validados contra la obra."""
    from zapada.app.viewers.viewer_catalog import user_track, viewer_block_reason

    wanted = view_slots if request.viewers is None else request.viewers
    tracks = {part.track: part for part in parts}
    slots: list[ExportSlot] = []
    for viewer, part_track in wanted[:MAX_STAGE_SLOTS]:
        if viewer not in VIEWERS:
            raise CodedError("export-viewer-unavailable", viewer=viewer)
        track = part_track or user_track(parts, play_along_track)
        part = tracks.get(track)
        if part is None:
            raise CodedError("export-part-missing", part=track)
        if viewer_block_reason(viewer, part.instrument):
            raise CodedError("export-viewer-unsuitable", viewer=viewer, part=track)
        slots.append(ExportSlot(viewer, track))
    return tuple(slots)


def saved_mix(paths: WorkPaths, stem_names: tuple[str, ...]) -> tuple[dict[str, float], dict[str, float],
                                                                     dict[str, EqChain]] | None:
    """Las ganancias, los panoramas y los ecualizadores del estado del mezclador guardado en obra.json (como los arma el reproductor);
    None si suena el original."""
    curated = read_curated_tracks(paths.curation_file) if OTHERS_STEM in stem_names else None
    curated_mix = curated.mix() if curated is not None else NO_CURATION
    state = load_mix_state(paths)
    take_terms = tuple(take_sources(paths, read_takes(paths)))
    names = (*stem_names, *take_terms)
    present = {*names, *curated_mix.parents}
    state.tracks = {name: settings for name, settings in state.tracks.items() if name in present}
    if state.your_part.track not in (None, *present):
        state.your_part.track = None
    if not take_terms and is_original_mix(state, stem_names, curated_mix):
        return None
    return (source_gains(state, names, curated_mix), source_pans(state, names, curated_mix),
            source_eqs(state, names, curated_mix))


def plan_audio(request: ExportRequest, paths: WorkPaths) -> AudioPlan:
    """De dónde sale el sonido: las pistas con sus ganancias (la mezcla) o el audio original por el mismo pipeline."""
    import soundfile

    manifest = read_manifest_or_none(paths.stems_manifest_file)
    stem_names = () if manifest is None else tuple(
        stem.name for stem in manifest.stems if (paths.stems_dir / stem.file).is_file())
    if request.is_original_audio or not stem_names:
        mix = None
    elif request.gains is not None:
        mix = (request.gains, request.pans or {}, request.equalizers or {})
    else:
        mix = saved_mix(paths, stem_names)
    if mix is not None:
        gains, pans, eqs = mix
        curated = read_curated_tracks(paths.curation_file) if OTHERS_STEM in stem_names else None
        source_paths = mix_source_paths(paths, manifest, curated)
        sample_rate = manifest.sample_rate
        # Las tomas no alargan el video: la duración es la de las pistas de la obra.
        total_frames = max((soundfile.info(path).frames for path in source_paths.values()), default=0)
        source_paths.update({term: str(path) for term, path in take_sources(paths, read_takes(paths)).items()})
    else:
        if not paths.audio_file.is_file():
            raise CodedError("export-no-audio")
        info = soundfile.info(str(paths.audio_file))
        source_paths, gains, pans, eqs = {"original": str(paths.audio_file)}, {"original": 1.0}, {}, {}
        sample_rate, total_frames = info.samplerate, info.frames
    if total_frames <= 0:
        raise CodedError("export-no-audio")
    duration = total_frames / sample_rate
    start = 0.0 if request.start_seconds is None else request.start_seconds
    end = duration if request.end_seconds is None else min(request.end_seconds, duration)
    if start < 0 or end - start <= 0:
        raise CodedError("export-range-invalid", start=round(start, 2), end=round(end, 2))
    speed = mix_speed(request.speed, request.pitch_semitones + request.fine_semitones, request.is_coupled)
    start_frame, end_frame = round(start * sample_rate), round(end * sample_rate)
    return AudioPlan(source_paths, {name: float(gains.get(name, 0.0)) for name in source_paths},
                     {name: float(pans.get(name, 0.0)) for name in source_paths}, sample_rate,
                     total_frames, start_frame, end_frame, request.speed, request.pitch_semitones, request.is_coupled,
                     round((end_frame - start_frame) / speed), request.fine_semitones,
                     {name: eqs[name] for name in source_paths if eqs.get(name)})


def plan_take_videos(request: ExportRequest, paths: WorkPaths, audio: AudioPlan) -> tuple[TakeVideoPlan, ...]:
    """Los videos de cámara de las tomas que suenan en la mezcla, para el recuadro. Sin ninguno, `export-no-take-video`."""
    if not request.take_video_corner:
        return ()
    takes = [take for take in read_takes(paths) if audio.gains.get(take.term, 0.0) > 0.0]
    plans = tuple(TakeVideoPlan(path, take.video_start_seconds) for take in takes
                  if (path := take_videos(paths, [take]).get(take.term)) is not None)
    if not plans:
        raise CodedError("export-no-take-video")
    return plans


def build_plan(request: ExportRequest) -> ExportPlan:
    """Resuelve todo lo que no vino en el pedido (view.json, obra.json, las fuentes de la obra) y valida."""
    paths = WorkPaths(Path(request.work_root).expanduser().resolve())
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    view = read_view_file(paths.transcription_dir / VIEW_FILE_NAME)
    audio = plan_audio(request, paths)
    speed = mix_speed(audio.speed, audio.pitch_semitones + audio.fine_semitones, audio.is_coupled)
    start_seconds = audio.start_frame / audio.sample_rate
    duration = (audio.end_frame - audio.start_frame) / audio.sample_rate / speed
    width, height = ORIENTATIONS[request.orientation]
    parts = available_parts(paths.root)
    play_along_track = request.play_along_track or load_mix_state(paths).your_part.track
    slots = resolve_slots(request, parts, [(slot.viewer, slot.part) for slot in view.stage_slots], play_along_track)
    background = None
    if request.has_background_video:
        background = background_video_path(paths, document)
        if background is None:
            raise CodedError("export-no-video")
    if not slots and background is None:
        raise CodedError("export-nothing-to-show")
    available = library.list_available_sources(paths)
    first = request.source or (available[0] if available else "")
    main_sources = tuple(name for name in (first, request.compare) if name)
    roll_mode = request.roll_mode or view.roll_mode
    frames = FramePlan(
        work_root=paths.root, width=width, height=height, fps=request.fps, start_seconds=start_seconds, speed=speed,
        frame_count=frame_count(duration, request.fps), slots=slots,
        split_sizes=request.split_sizes or view.split_sizes,
        piano_sizes=request.piano_sizes or DEFAULT_PIANO_SIZES[roll_mode], roll_mode=roll_mode,
        lookahead_seconds=clamp_lookahead(request.lookahead_seconds if request.lookahead_seconds is not None
                                          else view.lookahead_seconds),
        main_sources=main_sources, tablature_instrument=request.tablature_instrument or view.tablature_instrument,
        staff_key=view.staff_key, viewer_options=view.viewer_options, karaoke_style=dict(request.karaoke_style or {}),
        transpose=audio.pitch_semitones,
        video_band_height=video_band_height(height, bool(slots)) if background else 0, language=request.language)
    output = request.output
    temporary = {"video": output.with_name(f".{output.stem}.video.mp4"),
                 "audio": output.with_name(f".{output.stem}.audio.wav"),
                 "part": output.with_name(f".{output.stem}.part.mp4")}
    return ExportPlan(frames, audio, background, frames.frame_count / request.fps,
                      take_videos=plan_take_videos(request, paths, audio), take_video_corner=request.take_video_corner,
                      temporary_files=temporary)


# Encoder ------------------------------------------------------------------------------------------------------------


def is_nvenc_working() -> bool:
    """NVENC sirve si ffmpeg lo tiene y la GPU acepta una sesión (sin driver o sin sesiones libres, no)."""
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                             "color=c=black:s=256x256:r=30:d=0.2", "-c:v", NVENC_ENCODER, "-f", "null", "-"],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        logger.info("NVENC no está disponible, se usa libx264: %s", tail_lines(result.stderr, 3))
    return result.returncode == 0


def choose_encoder(preference: str) -> str:
    if preference == "libx264":
        return X264_ENCODER
    if preference == "nvenc":
        return NVENC_ENCODER
    return NVENC_ENCODER if is_nvenc_working() else X264_ENCODER


def encoder_arguments(encoder: str, fps: int) -> list[str]:
    """Calidad constante, perfil High y un cuadro clave cada 2 s. NVENC: preset p5 con tune hq y VBR de calidad
    constante (`-cq`, con `-b:v 0` para que no lo limite una tasa), como recomienda la guía de NVIDIA para codificar
    sin apuro; libx264: crf 20 con el preset que midió la mejor relación entre tiempo y tamaño (docs/app.md)."""
    keyframes = ["-g", str(fps * 2)]
    if encoder == NVENC_ENCODER:
        return ["-c:v", NVENC_ENCODER, "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0",
                "-spatial-aq", "1", "-profile:v", "high", *keyframes]
    return ["-c:v", X264_ENCODER, "-preset", "veryfast", "-crf", "20", "-profile:v", "high", *keyframes]


COLOR_ARGUMENTS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
TO_YUV_FILTER = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"


def take_video_position(corner: str) -> tuple[str, str]:
    """Las expresiones x e y de `overlay` para una esquina, con el margen en proporción al ancho (`W`, `w`, `H`, `h` son
    los del cuadro y los del recuadro)."""
    margin = f"W*{TAKE_VIDEO_MARGIN_SHARE}"
    x = f"W-w-{margin}" if corner.endswith("right") else margin
    y = f"H-h-{margin}" if corner.startswith("bottom") else margin
    return x, y


def take_video_chain(source: str, take: TakeVideoPlan, frames: FramePlan) -> str:
    """El filtro que lleva el video de una toma al tiempo del video exportado: recorta lo que quedó antes del tramo
    (por la latencia o por el inicio del rango), lo retrasa hasta donde empieza en la obra, lo acelera con la
    velocidad y lo achica al ancho del recuadro."""
    cut = max(0.0, frames.start_seconds - take.start_seconds)
    delay = max(0.0, take.start_seconds - frames.start_seconds) / frames.speed
    width = round(frames.width * TAKE_VIDEO_WIDTH_SHARE / 2) * 2
    trim = f"trim=start={cut:.6f}," if cut > 0 else ""
    return (f"{source}{trim}setpts=(PTS-STARTPTS)/{frames.speed!r}+{delay:.6f}/TB,fps={frames.fps},"
            f"scale={width}:-2")


def video_command(plan: ExportPlan, output: Path) -> list[str]:
    """ffmpeg que recibe los cuadros BGRA por stdin, pone el video original en la franja de arriba (si hay) y el
    recuadro con la cámara de las tomas (si se pidió)."""
    frames = plan.frames
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{frames.width}x{frames.height}", "-r", str(frames.fps),
               "-i", "-"]
    steps: list[str] = []
    last = "[0:v]"
    next_input = 1
    if plan.background_video is not None:
        band = frames.video_band_height
        command += ["-ss", f"{frames.start_seconds:.6f}", "-i", str(plan.background_video)]
        steps.append(f"[1:v]setpts=(PTS-STARTPTS)/{frames.speed!r},fps={frames.fps},"
                     f"scale={frames.width}:{band}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                     f"pad={frames.width}:{band}:(ow-iw)/2:(oh-ih)/2:color={BACKGROUND_COLOR}[band]")
        steps.append(f"{last}[band]overlay=0:0:eof_action=pass[base]")
        last, next_input = "[base]", 2
    x, y = take_video_position(plan.take_video_corner or DEFAULT_TAKE_VIDEO_CORNER)
    for index, take in enumerate(plan.take_videos):
        command += ["-i", str(take.path)]
        steps.append(f"{take_video_chain(f'[{next_input + index}:v]', take, frames)}[take{index}]")
        steps.append(f"{last}[take{index}]overlay={x}:{y}:eof_action=pass[with{index}]")
        last = f"[with{index}]"
    if steps:
        command += ["-filter_complex", ";".join(steps) + f";{last}{TO_YUV_FILTER}[out]", "-map", "[out]"]
    else:
        command += ["-vf", TO_YUV_FILTER]
    command += ["-frames:v", str(frames.frame_count), *encoder_arguments(plan.encoder, frames.fps), *COLOR_ARGUMENTS,
                "-an", "-f", "mp4", str(output)]
    return command


def mux_command(plan: ExportPlan, video: Path, audio: Path, output: Path) -> list[str]:
    """Imagen tal cual y audio a AAC, con el largo exacto del video y el índice al principio (se reproduce mientras
    baja)."""
    return ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(video), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", AUDIO_BITRATE,
            "-t", f"{plan.duration_seconds:.6f}", "-movflags", "+faststart", "-f", "mp4", str(output)]


# Audio --------------------------------------------------------------------------------------------------------------


def render_audio(plan: AudioPlan, output: Path, progress: multiprocessing.Value, errors: multiprocessing.Queue) -> None:
    """Proceso del audio: la mezcla del tramo, del largo exacto del video, a un WAV flotante."""
    import soundfile

    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        sources = open_sources(plan.source_paths, plan.sample_rate)
        pipeline = MixPipeline(sources, plan.sample_rate, plan.total_frames, plan.speed,
                               plan.pitch_semitones + plan.fine_semitones,
                               plan.is_coupled, plan.gains, pans=plan.pans, eqs=plan.equalizers)
        try:
            with soundfile.SoundFile(str(output), "w", plan.sample_rate, 2, "FLOAT", format="WAV") as target:
                def report(seconds: float) -> None:
                    progress.value = seconds

                write_mix_range(pipeline, target, plan.start_frame, plan.end_frame, report)
                # El R3 puede dejar unos cuadros de menos al final: se completa con silencio al largo del video.
                missing = plan.output_frames - target.frames
                if missing > 0:
                    target.write(np.zeros((missing, 2), dtype=np.float32))
        finally:
            pipeline.close()
    except (CodedError, OSError, RuntimeError, ValueError) as error:
        logger.error("No se pudo renderizar el audio del video: %s", error)
        errors.put(ErrorInfo.from_exception(error))
        sys.exit(1)


# Cuadros ------------------------------------------------------------------------------------------------------------


class FramePipe:
    """Reparte los cuadros entre los procesos de dibujo y los entrega en orden. Cada proceso dibuja en un lugar del
    búfer compartido y avisa; un lugar se reusa recién cuando su cuadro salió hacia ffmpeg."""

    def __init__(self, plan: FramePlan, worker_count: int) -> None:
        from zapada.app.viewers.video_frames import run_frame_worker

        context = multiprocessing.get_context("spawn")
        self.plan = plan
        self.slot_count = max(2, worker_count * SLOTS_PER_WORKER)
        self.buffer = context.RawArray(ctypes.c_ubyte, self.slot_count * plan.frame_bytes)
        self.view = memoryview(np.frombuffer(self.buffer, dtype=np.uint8))
        self.tasks = context.Queue()
        self.results = context.Queue()
        self.workers = [context.Process(target=run_frame_worker, name=f"zapada-cuadros-{index}",
                                        args=(plan, self.buffer, self.tasks, self.results), daemon=True)
                        for index in range(worker_count)]
        for worker in self.workers:
            worker.start()

    def frames(self):
        """Los cuadros en orden, como memoryview del búfer (válido hasta pedir el siguiente)."""
        free = list(range(self.slot_count))
        ready: dict[int, int] = {}
        next_task = 0
        for index in range(self.plan.frame_count):
            while free and next_task < self.plan.frame_count:
                self.tasks.put((next_task, free.pop()))
                next_task += 1
            while index not in ready:
                frame_index, slot, failure = self._next_result()
                if failure:
                    raise CodedError("export-render-failed", failure)
                ready[frame_index] = slot
            slot = ready.pop(index)
            size = self.plan.frame_bytes
            yield self.view[slot * size:(slot + 1) * size]
            free.append(slot)

    def _next_result(self) -> tuple[int, int, str]:
        while True:
            try:
                return self.results.get(timeout=RESULT_POLL_SECONDS)
            except queue_module.Empty:
                dead = [worker for worker in self.workers if not worker.is_alive()]
                if dead:
                    raise CodedError("export-render-failed",
                                     f"el proceso {dead[0].name} terminó con código {dead[0].exitcode}") from None

    def close(self) -> None:
        for _worker in self.workers:
            self.tasks.put(None)
        for worker in self.workers:
            worker.join(timeout=2)
            if worker.is_alive():
                worker.terminate()
                worker.join()
        self.tasks.close()
        self.results.close()


class StderrTail:
    """Lee el stderr de ffmpeg en un hilo (para que no se llene el pipe), lo pasa al log y guarda el final."""

    def __init__(self, process: subprocess.Popen) -> None:
        self.lines: deque[str] = deque(maxlen=FFMPEG_LOG_LINES)
        self._thread = threading.Thread(target=self._read, args=(process,), name="ffmpeg-stderr", daemon=True)
        self._thread.start()

    def _read(self, process: subprocess.Popen) -> None:
        for raw in process.stderr:
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                self.lines.append(line)
                logger.warning("ffmpeg: %s", line)

    def text(self) -> str:
        self._thread.join(timeout=2)
        return "\n".join(self.lines)


def encode_frames(plan: ExportPlan, output: Path, reporter: ProgressReporter, on_frame) -> None:
    """Dibuja los cuadros en paralelo y los pasa a ffmpeg por stdin; avisa el avance y llama a `on_frame` en cada
    cuadro (el avance del audio, que corre en otro proceso)."""
    pipe = FramePipe(plan.frames, plan.worker_count)
    process = subprocess.Popen(video_command(plan, output), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    stderr = StderrTail(process)
    try:
        total = plan.frames.frame_count
        for index, frame in enumerate(pipe.frames()):
            try:
                process.stdin.write(frame)
            except BrokenPipeError as error:
                raise CodedError("export-encoder-failed", stderr.text(), encoder=plan.encoder) from error
            reporter.update(FRAMES_STEP, index + 1, total, "frames")
            on_frame()
        process.stdin.close()
        if process.wait() != 0:
            raise CodedError("export-encoder-failed", stderr.text(), encoder=plan.encoder)
    finally:
        pipe.close()
        if process.poll() is None:
            process.kill()
            process.wait()


# Orquestación -------------------------------------------------------------------------------------------------------


def frame_worker_count(requested: int | None, cpu_count: int | None) -> int:
    """Procesos de dibujo: los pedidos o, por omisión, hasta MAX_FRAME_WORKERS dejando núcleos al encoder y a la app."""
    if requested is not None:
        return max(1, requested)
    return max(1, min(MAX_FRAME_WORKERS, (cpu_count or 1) // 4))


class VideoExport:
    """La exportación entera. `step` es el paso en curso, el que muestra un error. Un corte (error o SIGTERM) no deja
    intermedios ni el archivo a medio escribir."""

    def __init__(self, request: ExportRequest, reporter: ProgressReporter) -> None:
        self.request = request
        self.reporter = reporter
        self.step = PREPARE_STEP

    def _start(self, step: str) -> None:
        self.step = step
        self.reporter.start(step)

    def run(self) -> Path:
        request, reporter = self.request, self.reporter
        self._start(PREPARE_STEP)
        plan = build_plan(request)
        plan = replace(plan, encoder=choose_encoder(request.encoder),
                       worker_count=frame_worker_count(request.workers, os.cpu_count()))
        logger.info("Exportando %s: %d cuadros de %dx%d a %d fps (%.2f s), encoder %s, %d procesos de dibujo",
                    request.output, plan.frames.frame_count, plan.frames.width, plan.frames.height, plan.frames.fps,
                    plan.duration_seconds, plan.encoder, plan.worker_count)
        try:
            request.output.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise CodedError("export-write-failed", str(error), path=str(request.output.parent)) from error
        temporary = plan.temporary_files
        context = multiprocessing.get_context("spawn")
        audio_progress = context.Value(ctypes.c_double, 0.0)
        audio_errors = context.Queue()
        audio_process = context.Process(target=render_audio, name="zapada-audio-del-video",
                                        args=(plan.audio, temporary["audio"], audio_progress, audio_errors),
                                        daemon=True)
        audio_start = plan.audio.start_frame / plan.audio.sample_rate
        audio_total = plan.audio.end_frame / plan.audio.sample_rate - audio_start

        def report_audio() -> None:
            if audio_process.is_alive():
                reporter.update(AUDIO_STEP, min(max(audio_progress.value - audio_start, 0.0), audio_total),
                                audio_total, "seconds")

        try:
            audio_process.start()
            reporter.done(PREPARE_STEP)
            reporter.start(AUDIO_STEP)
            self._start(FRAMES_STEP)
            encode_frames(plan, temporary["video"], reporter, report_audio)
            reporter.done(FRAMES_STEP)
            self.step = AUDIO_STEP
            audio_process.join()
            if audio_process.exitcode != 0:
                raise _audio_failure(audio_errors, audio_process.exitcode)
            reporter.update(AUDIO_STEP, audio_total, audio_total, "seconds")
            reporter.done(AUDIO_STEP)
            self._start(MUX_STEP)
            result = subprocess.run(mux_command(plan, temporary["video"], temporary["audio"], temporary["part"]),
                                    capture_output=True, text=True, check=False)
            if result.returncode != 0:
                raise CodedError("export-encoder-failed", tail_lines(result.stderr, FFMPEG_LOG_LINES), encoder="aac")
            try:
                temporary["part"].replace(request.output)
            except OSError as error:
                raise CodedError("export-write-failed", str(error), path=str(request.output)) from error
            reporter.done(MUX_STEP)
        finally:
            if audio_process.is_alive():
                audio_process.terminate()
                audio_process.join()
            for path in temporary.values():
                path.unlink(missing_ok=True)
        return request.output


def _audio_failure(errors: multiprocessing.Queue, exit_code: int | None) -> CodedError:
    try:
        info = errors.get(timeout=1)
    except queue_module.Empty:
        return CodedError("export-no-audio", f"el proceso del audio terminó con código {exit_code}")
    return CodedError(info.code or "export-no-audio", info.detail, **info.params)


def _raise_cancelled(_signal_number, _frame) -> None:
    raise ExportCancelled()


def main(arguments: list[str] | None = None) -> int:
    request = request_from_arguments(arguments)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _raise_cancelled)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(PREPARE_STEP, 1), PlannedStep(AUDIO_STEP, 2), PlannedStep(FRAMES_STEP, 12),
                   PlannedStep(MUX_STEP, 1)])
    export = VideoExport(request, reporter)
    try:
        output = export.run()
    except ExportCancelled:
        logger.info("Exportación cancelada: %s", request.output)
        return 1
    except CodedError as error:
        logger.error("No se pudo exportar el video %s: %s", request.output, error.info)
        reporter.fail(export.step, error.info)
        return 1
    except OSError as error:
        logger.error("No se pudo escribir el video %s: %s", request.output, error)
        reporter.fail(export.step, ErrorInfo("export-write-failed", {"path": str(request.output)}, str(error)))
        return 1
    logger.info("Video exportado: %s", output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
