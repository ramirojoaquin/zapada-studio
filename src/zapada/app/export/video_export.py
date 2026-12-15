"""Video export: an H.264 or AV1 MP4 with AAC of the stage viewers and the current mix, built apart from the
live view. Contract in docs/formats.md ("Video export").

The job runs on 3 fronts at once:

- the audio: the mix with the same pipeline as the Optimize proxy (`mix_proxy.write_mix_range`), in its own process, to
  an intermediate WAV;
- the frames: several drawing processes (`zapada.app.viewers.video_frames`), each with its offscreen scenes built once,
  draw single frames into a shared buffer; this process passes them in order to ffmpeg through a pipe (without PNG on
  disk), which encodes the image alone;
- at the end ffmpeg joins image and audio without re-encoding the image.

Usage (the app queues it as a CPU job): python -m zapada.app.export.video_export <work-folder> --output <file.mp4>
...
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
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from zapada.app.ui import color_palettes
from zapada.app.viewers.viewer_catalog import user_track, viewer_block_reason, viewer_instrument
from zapada.app.viewers.voice.karaoke_style import COLOR_FIELDS, LIMITS
from zapada.audio.equalizer import EqChain
from zapada.audio.mix_pipeline import MixPipeline, mix_speed
from zapada.audio.mix_proxy import add_mix_options, mix_arguments, write_mix_range
from zapada.audio.mix_state import load_mix_state
from zapada.audio.track_mix import open_sources
from zapada.errors import CodedError, ErrorInfo, tail_lines
from zapada.progress import PlannedStep, ProgressReporter, cancellation_checkpoints, run_cancellable_job
from zapada.project import PROJECT_ROOT
from zapada.runtime.processes import hidden_window_options
from zapada.runtime.video_encoders import (
    ENCODER_ORDER,
    H264_FORMAT,
    VIDEO_FORMATS,
    choose_encoder,
    encoder_arguments,
    encoder_environment,
    pixel_format,
)
from zapada.works import library
from zapada.works.audio_plan import AudioPlan, AudioRequest, plan_audio
from zapada.works.parts import Part, available_parts
from zapada.works.pipeline import EXPORT_VIDEO_STAGE
from zapada.works.view_state import (
    MAX_STAGE_SLOTS,
    ROLL_MODES,
    VIEW_FILE_NAME,
    VIEWERS,
    clamp_lookahead,
    read_view_file,
)
from zapada.works.work import WorkPaths, playback_video, require_work_document

logger = logging.getLogger(__name__)

PREPARE_STEP = "prepare-export"
AUDIO_STEP = "render-audio"
FRAMES_STEP = "render-frames"
MUX_STEP = "mux-video"
ORIENTATIONS = {"landscape": (1920, 1080), "portrait": (1080, 1920)}
DEFAULT_ORIENTATION = "landscape"
FRAME_RATES = (30, 60)
DEFAULT_FPS = 30
# An encoder by name, for tests and measurements; the app asks for a format and the best encoder of it is chosen.
ENCODERS = tuple(encoder for order in ENCODER_ORDER.values() for encoder in order)
# What the video shows: the original video with the viewers over it, only the viewers or only the video.
OVERLAY_LAYOUT, VIEWERS_LAYOUT, VIDEO_LAYOUT = "overlay", "viewers", "video"
LAYOUTS = (OVERLAY_LAYOUT, VIEWERS_LAYOUT, VIDEO_LAYOUT)
# The viewers over the video: a band along one side, its size a share of the image across that side.
OVERLAY_POSITIONS = ("bottom", "top", "left", "right")
DEFAULT_OVERLAY_POSITION = "bottom"
# In portrait a band beside the video is a strip a few hundred pixels wide: only the top and the bottom are offered.
SIDE_POSITIONS = ("left", "right")
OVERLAY_SIZES = {"small": 0.25, "medium": 0.35, "large": 0.5}
DEFAULT_OVERLAY_SIZE = "medium"
# The smallest place (width, height in pixels of the video) where each viewer stays readable: the 52 white keys of the
# piano at 17 pixels, a few seconds of the roll and the tablature, and the rows of each. The rest, the default.
VIEWER_MINIMUM_SIZES = {"piano": (880, 160), "roll": (480, 160), "tablature": (640, 150)}
DEFAULT_VIEWER_MINIMUM_SIZE = (320, 120)
# The viewers let a little of the video through, without losing the contrast of the notes.
OVERLAY_OPACITY = 0.88
# The Zapada Studio mark (scripts/build-brand.py): small and semi-transparent, in the corner the viewers leave free.
WATERMARK_PATH = PROJECT_ROOT / "assets" / "brand" / "png" / "zapada-studio-watermark.png"
WATERMARK_WIDTH_SHARE = 0.16
WATERMARK_OPACITY = 0.7
MARGIN_SHARE = 0.025
# Video only: the drawing processes still send a tiny transparent frame per image, the clock and the progress of
# the encoding.
CLOCK_FRAME_SIZE = (2, 2)
# Parts of the piano viewer in mode order; by default those of the app (keyboard 104, notes 300).
DEFAULT_PIANO_SIZES = {"scroll": (104, 300), "falling": (300, 104)}
BACKGROUND_COLOR = "0x0e1014"  # theme.BACKGROUND, without importing Qt in this process
AUDIO_BITRATE = "192k"
FFMPEG_LOG_LINES = 20
RESULT_POLL_SECONDS = 0.5
# Shared buffer: frames in flight per drawing process (one being drawn and another waiting its turn for the pipe).
SLOTS_PER_WORKER = 3
# Drawing processes: measured in docs/app.md ("Export video"). A 1080p frame costs 3 to 6 ms per viewer and the pipe
# to the encoder reaches about 185 frames per second; with 2 processes it is as fast as with 3 or 4 and uses 360 MB less
# RAM, because the bottleneck is the pipe and the encoder.
MAX_FRAME_WORKERS = 2


@dataclass(frozen=True)
class ExportSlot:
    """A viewer of the video and the track of the part it shows (already resolved: never empty)."""

    viewer: str
    part: str


@dataclass(frozen=True)
class FramePlan:
    """Everything a drawing process needs to build its scenes once and draw any frame. It is passed between
    processes, so it only carries plain values."""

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
    # Options of the viewers (strings, fingering, drums, voice and staff), those of view.json (`stage.viewer_options`).
    viewer_options: dict[str, dict[str, str | int | bool | list[str]]] = field(default_factory=dict)
    # The look of the karaoke (the app settings); what is missing takes the factory value.
    karaoke_style: dict[str, str | int] = field(default_factory=dict)
    transpose: int = 0
    language: str = ""
    # The data palette (`color_palettes`) and the high contrast of the app: the drawing processes start from the
    # defaults, so without them the video would ignore what the user chose.
    palette: str = color_palettes.STANDARD
    is_high_contrast: bool = False

    @property
    def frame_bytes(self) -> int:
        return self.width * self.height * 4

    def media_seconds(self, frame_index: int) -> float:
        """The instant of the work frame `frame_index` shows (VID: it respects the speed)."""
        return self.start_seconds + frame_index / self.fps * self.speed


@dataclass
class ExportRequest:
    """What the person (or the CLI) asks for: with None, the value comes from view.json, from work.json or from the
    work."""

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
    layout: str = VIEWERS_LAYOUT
    overlay_position: str = DEFAULT_OVERLAY_POSITION
    overlay_size: str = DEFAULT_OVERLAY_SIZE
    has_watermark: bool = True
    start_seconds: float | None = None
    end_seconds: float | None = None
    speed: float = 1.0
    pitch_semitones: int = 0
    # Fine tuning (cents and reference A) in semitones: it only moves the audio, the viewers follow by semitones.
    fine_semitones: float = 0.0
    is_coupled: bool = False
    gains: dict[str, float] | None = None
    pans: dict[str, float] | None = None
    equalizers: dict[str, EqChain] | None = None
    is_original_audio: bool = False
    video_format: str = H264_FORMAT
    encoder: str = ""
    workers: int | None = None
    language: str = ""
    karaoke_style: dict[str, str | int] | None = None
    palette: str = color_palettes.STANDARD
    is_high_contrast: bool = False

    def audio_request(self) -> AudioRequest:
        """What this export asks of the sound."""
        return AudioRequest(self.start_seconds, self.end_seconds, self.speed, self.pitch_semitones,
                            self.fine_semitones, self.is_coupled, self.gains, self.pans, self.equalizers,
                            self.is_original_audio)


@dataclass(frozen=True)
class Composition:
    """Where each layer goes in the image: the original video fitted inside it and pushed to `video_anchor` (away
    from the viewers), the viewers in `viewers_box` (x, y, width and height) and the watermark in `watermark_corner`
    ("" without it)."""

    width: int
    height: int
    viewers_box: tuple[int, int, int, int]
    viewers_opacity: float = 1.0
    video_anchor: str = "center"
    watermark_corner: str = ""


@dataclass(frozen=True)
class ExportPlan:
    frames: FramePlan
    audio: AudioPlan
    background_video: Path | None
    duration_seconds: float
    composition: Composition
    encoder: str = ""
    worker_count: int = 1
    temporary_files: dict[str, Path] = field(default_factory=dict)


# Argumentos ---------------------------------------------------------------------------------------------------------


def parse_karaoke_value(text: str) -> tuple[str, str | int]:
    """A value of the karaoke look, `name=value` (`current_size=32`, `fill_color=#ffd166`): sizes and lines are
    integers; colors, text."""
    name, separator, value = text.partition("=")
    if not separator or name not in (*LIMITS, *COLOR_FIELDS):
        raise argparse.ArgumentTypeError(f"invalid karaoke value: {text!r} (expected name=value)")
    if name in COLOR_FIELDS:
        return name, value
    try:
        return name, int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid karaoke value: {text!r} (expected an integer)") from error


def parse_pair(text: str) -> tuple[int, int]:
    first, separator, second = text.partition(",")
    try:
        pair = (int(first), int(second))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid pair: {text!r} (expected a,b)") from error
    if not separator or min(pair) < 0 or sum(pair) == 0:
        raise argparse.ArgumentTypeError(f"invalid pair: {text!r} (non-negative integers that do not add up to 0)")
    return pair


def parse_viewer(text: str) -> tuple[str, str]:
    viewer, _separator, part = text.partition(":")
    if not viewer:
        raise argparse.ArgumentTypeError(f"invalid viewer: {text!r} (expected viewer[:part])")
    return viewer, part


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=EXPORT_VIDEO_STAGE,
                                     description="Exports a video with the viewers and the current mix")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--orientation", choices=tuple(ORIENTATIONS), default=DEFAULT_ORIENTATION)
    parser.add_argument("--fps", type=int, choices=FRAME_RATES, default=DEFAULT_FPS)
    parser.add_argument("--viewer", type=parse_viewer, action="append", dest="viewers")
    parser.add_argument("--layout", choices=LAYOUTS, default=VIEWERS_LAYOUT,
                        help="the viewers over the original video, only the viewers or only the video")
    parser.add_argument("--overlay-position", choices=OVERLAY_POSITIONS, default=DEFAULT_OVERLAY_POSITION)
    parser.add_argument("--overlay-size", choices=tuple(OVERLAY_SIZES), default=DEFAULT_OVERLAY_SIZE)
    parser.add_argument("--no-watermark", action="store_true", help="without the Zapada Studio mark")
    parser.add_argument("--split-sizes", type=parse_pair)
    parser.add_argument("--piano-sizes", type=parse_pair)
    parser.add_argument("--roll-mode", choices=ROLL_MODES)
    parser.add_argument("--lookahead", type=float)
    parser.add_argument("--source")
    parser.add_argument("--compare")
    parser.add_argument("--tablature-instrument")
    parser.add_argument("--play-along-track")
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    add_mix_options(parser, is_export=True)
    parser.add_argument("--format", choices=VIDEO_FORMATS, default=H264_FORMAT, dest="video_format",
                        help="h264 (plays everywhere) or av1 (lighter); the encoder is the best one of it that works")
    parser.add_argument("--encoder", choices=ENCODERS, default="", help="this encoder instead of the chosen one")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--language", default="")
    parser.add_argument("--palette", choices=color_palettes.PALETTE_NAMES, default=color_palettes.STANDARD)
    parser.add_argument("--high-contrast", action="store_true")
    parser.add_argument("--karaoke", type=parse_karaoke_value, action="append",
                        help="karaoke look, name=value (the factory one by default)")
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> ExportRequest:
    options = build_parser().parse_args(arguments)
    return ExportRequest(
        work_root=options.work_root, output=options.output.expanduser(), orientation=options.orientation,
        fps=options.fps, viewers=options.viewers, split_sizes=options.split_sizes, piano_sizes=options.piano_sizes,
        roll_mode=options.roll_mode, lookahead_seconds=options.lookahead, source=options.source,
        compare=options.compare, tablature_instrument=options.tablature_instrument,
        play_along_track=options.play_along_track, layout=options.layout,
        overlay_position=options.overlay_position, overlay_size=options.overlay_size,
        has_watermark=not options.no_watermark,
        start_seconds=options.start, end_seconds=options.end, speed=options.speed, pitch_semitones=options.pitch,
        fine_semitones=options.fine, is_coupled=options.coupled, gains=dict(options.gain) if options.gain else None,
        pans=dict(options.pan) if options.pan else None, equalizers=dict(options.eq) if options.eq else None,
        is_original_audio=options.original_audio, video_format=options.video_format, encoder=options.encoder,
        workers=options.workers,
        language=options.language, karaoke_style=dict(options.karaoke) if options.karaoke else None,
        palette=options.palette, is_high_contrast=options.high_contrast)


def build_arguments(request: ExportRequest) -> list[str]:
    """CLI arguments to queue the export (the inverse of `request_from_arguments`)."""
    arguments = [EXPORT_VIDEO_STAGE, str(request.work_root), "--output", str(request.output),
                 "--orientation", request.orientation, "--fps", str(request.fps)]
    for viewer, part in request.viewers or []:
        arguments += ["--viewer", f"{viewer}:{part}" if part else viewer]
    arguments += ["--layout", request.layout]
    if request.layout == OVERLAY_LAYOUT:
        arguments += ["--overlay-position", request.overlay_position, "--overlay-size", request.overlay_size]
    if not request.has_watermark:
        arguments.append("--no-watermark")
    pairs = (("--split-sizes", request.split_sizes), ("--piano-sizes", request.piano_sizes))
    arguments += [item for flag, pair in pairs if pair is not None for item in (flag, f"{pair[0]},{pair[1]}")]
    texts = (("--roll-mode", request.roll_mode), ("--source", request.source), ("--compare", request.compare),
             ("--tablature-instrument", request.tablature_instrument),
             ("--play-along-track", request.play_along_track))
    arguments += [item for flag, value in texts if value for item in (flag, value)]
    numbers = (("--lookahead", request.lookahead_seconds), ("--start", request.start_seconds),
               ("--end", request.end_seconds))
    arguments += [item for flag, value in numbers if value is not None for item in (flag, repr(float(value)))]
    arguments += mix_arguments(request.speed, str(request.pitch_semitones), request.is_coupled, request.gains,
                               request.pans, request.equalizers, fine_semitones=request.fine_semitones,
                               is_original_audio=request.is_original_audio)
    arguments += ["--format", request.video_format]
    if request.encoder:
        arguments += ["--encoder", request.encoder]
    if request.workers is not None:
        arguments += ["--workers", str(request.workers)]
    if request.language:
        arguments += ["--language", request.language]
    if request.palette != color_palettes.STANDARD:
        arguments += ["--palette", request.palette]
    if request.is_high_contrast:
        arguments.append("--high-contrast")
    for name, value in sorted((request.karaoke_style or {}).items()):
        arguments += ["--karaoke", f"{name}={value}"]
    return arguments


# Plan ---------------------------------------------------------------------------------------------------------------


def frame_count(duration_seconds: float, fps: int) -> int:
    return max(1, round(duration_seconds * fps))


def even(value: float) -> int:
    """The nearest even number: YUV 4:2:0 halves the color in both directions."""
    return round(value / 2) * 2


def overlay_box(width: int, height: int, position: str, size: str,
                video_size: tuple[int, int] | None = None) -> tuple[int, int, int, int]:
    """The band of the viewers over the video (x, y, width and height): along the side of `position`, across the
    share of `size`, grown to the edge of the fitted video when that leaves more room (`video_size` is the original
    video's width and height), so no empty strip separates the video from the viewers."""
    share = OVERLAY_SIZES[size]
    video_width, video_height = fitted_video_size(width, height, video_size) if video_size else (width, height)
    if position in ("top", "bottom"):
        band = max(even(height * share), height - video_height)
        return 0, 0 if position == "top" else height - band, width, band
    band = max(even(width * share), width - video_width)
    return 0 if position == "left" else width - band, 0, band, height


def fitted_video_size(width: int, height: int, video_size: tuple[int, int]) -> tuple[int, int]:
    """The size of the video scaled without distortion to fit `width` x `height`, like ffmpeg's
    force_original_aspect_ratio=decrease with force_divisible_by=2 (rounded down to even)."""
    video_width, video_height = video_size
    scale = min(width / video_width, height / video_height)
    return min(width, int(video_width * scale) // 2 * 2), min(height, int(video_height * scale) // 2 * 2)


def probe_video_size(path: Path) -> tuple[int, int] | None:
    """The displayed width and height of the first video stream of `path` (swapped when it is rotated a quarter
    turn), or None when ffprobe cannot read it (the band then keeps its share)."""
    try:
        completed = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-print_format", "json", "-show_entries",
             "stream=width,height:stream_side_data=rotation", str(path)],
            capture_output=True, text=True, check=False, **hidden_window_options())
    except OSError as error:
        logger.warning("ffprobe could not run on %s: %s", path, error)
        return None
    streams = json.loads(completed.stdout or "{}").get("streams") if completed.returncode == 0 else None
    if not streams or not streams[0].get("width") or not streams[0].get("height"):
        logger.warning("ffprobe gave no video size for %s: %s", path, tail_lines(completed.stderr, 3))
        return None
    stream = streams[0]
    rotation = next((int(side["rotation"]) for side in stream.get("side_data_list", []) if "rotation" in side), 0)
    size = (int(stream["width"]), int(stream["height"]))
    return (size[1], size[0]) if abs(rotation) % 180 == 90 else size


def is_band_size_fixed(orientation: str, position: str, video_size: tuple[int, int] | None) -> bool:
    """Whether the band fills the room the video leaves whatever its size (a landscape video in portrait): then the
    size choice changes nothing."""
    width, height = ORIENTATIONS[orientation]
    return video_size is not None and len(
        {overlay_box(width, height, position, size, video_size) for size in OVERLAY_SIZES}) == 1


def overlay_positions(orientation: str) -> tuple[str, ...]:
    """The sides the band of the viewers can take in `orientation`."""
    if orientation == "portrait":
        return tuple(position for position in OVERLAY_POSITIONS if position not in SIDE_POSITIONS)
    return OVERLAY_POSITIONS


def is_band_readable(width: int, height: int, viewers: list[str], weights: list[float]) -> bool:
    """Whether every viewer, stacked in a band of `width` x `height` with the share of `weights`, reaches its minimum
    size."""
    shares = weights[:len(viewers)] if len(weights) >= len(viewers) and sum(weights[:len(viewers)]) > 0 else (
        [1.0] * len(viewers))
    total = sum(shares)
    for viewer, share in zip(viewers, shares, strict=True):
        minimum_width, minimum_height = VIEWER_MINIMUM_SIZES.get(viewer, DEFAULT_VIEWER_MINIMUM_SIZE)
        if width < minimum_width or height * share / total < minimum_height:
            return False
    return True


def readable_overlay_size(orientation: str, position: str, size: str, viewers: list[str],
                          split_sizes: tuple[int, int] | None = None) -> str:
    """`size`, or the first larger size of the band where every viewer is readable (the largest when none is)."""
    width, height = ORIENTATIONS[orientation]
    weights = [float(share) for share in split_sizes or ()]
    sizes = list(OVERLAY_SIZES)
    for candidate in sizes[sizes.index(size):]:
        _x, _y, band_width, band_height = overlay_box(width, height, position, candidate)
        if is_band_readable(band_width, band_height, viewers, weights):
            return candidate
    return sizes[-1]


# Where the original video goes when it does not fill the image: away from the band of the viewers.
VIDEO_ANCHORS = {"bottom": "top", "top": "bottom", "left": "right", "right": "left"}
# The corner of the watermark: the one the viewers leave free.
WATERMARK_CORNERS = {"bottom": "top-right", "right": "bottom-left"}


def compose(request: ExportRequest, width: int, height: int, layout: str,
            video_size: tuple[int, int] | None = None) -> Composition:
    """The place of each layer of the asked layout (`video_size`, the original video's, lets the band meet it)."""
    corner = "bottom-right"
    if layout == OVERLAY_LAYOUT:
        box = overlay_box(width, height, request.overlay_position, request.overlay_size, video_size)
        anchor = VIDEO_ANCHORS[request.overlay_position]
        corner = WATERMARK_CORNERS.get(request.overlay_position, corner)
        composition = Composition(width, height, box, OVERLAY_OPACITY, anchor)
    elif layout == VIDEO_LAYOUT:
        composition = Composition(width, height, (0, 0, *CLOCK_FRAME_SIZE), 0.0)
    else:
        composition = Composition(width, height, (0, 0, width, height))
    return replace(composition, watermark_corner=corner if request.has_watermark else "")


def resolve_slots(request: ExportRequest, parts: list[Part], view_slots: list[tuple[str, str]],
                  play_along_track: str | None) -> tuple[ExportSlot, ...]:
    """The viewers of the video with their resolved part (empty is the user's part), validated against the work."""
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
        if viewer_block_reason(viewer, viewer_instrument(part)):
            raise CodedError("export-viewer-unsuitable", viewer=viewer, part=track)
        slots.append(ExportSlot(viewer, track))
    return tuple(slots)


def build_plan(request: ExportRequest) -> ExportPlan:
    """Resolves everything that did not come in the request (view.json, work.json, the sources of the work) and
    validates."""
    paths = WorkPaths(Path(request.work_root).expanduser().resolve())
    document = require_work_document(paths)
    view = read_view_file(paths.transcription_dir / VIEW_FILE_NAME)
    audio = plan_audio(request.audio_request(), paths)
    speed = mix_speed(audio.speed, audio.pitch_semitones + audio.fine_semitones, audio.is_coupled)
    start_seconds = audio.start_frame / audio.sample_rate
    duration = (audio.end_frame - audio.start_frame) / audio.sample_rate / speed
    width, height = ORIENTATIONS[request.orientation]
    parts = available_parts(paths.root, with_groups=True)
    play_along_track = request.play_along_track or load_mix_state(paths).your_part.track
    slots = resolve_slots(request, parts, [(slot.viewer, slot.part) for slot in view.stage_slots], play_along_track)
    layout = request.layout
    if layout == OVERLAY_LAYOUT and request.overlay_position not in overlay_positions(request.orientation):
        raise CodedError("export-band-unsuitable")
    background = None
    if layout != VIEWERS_LAYOUT:
        background = playback_video(paths, document)
        if background is None:
            raise CodedError("export-no-video")
        if not slots:
            # Over the video with no viewer: the video alone.
            layout = VIDEO_LAYOUT
    elif not slots:
        raise CodedError("export-nothing-to-show")
    if layout == VIDEO_LAYOUT:
        slots = ()
    split_sizes = request.split_sizes or view.split_sizes
    if layout == OVERLAY_LAYOUT:
        request = replace(request, overlay_size=readable_overlay_size(
            request.orientation, request.overlay_position, request.overlay_size, [slot.viewer for slot in slots],
            split_sizes))
    video_size = probe_video_size(background) if layout == OVERLAY_LAYOUT and background else None
    composition = compose(request, width, height, layout, video_size)
    _x, _y, box_width, box_height = composition.viewers_box
    available = library.list_available_sources(paths)
    first = request.source or (available[0] if available else "")
    main_sources = tuple(name for name in (first, request.compare) if name)
    roll_mode = request.roll_mode or view.roll_mode
    frames = FramePlan(
        work_root=paths.root, width=box_width, height=box_height, fps=request.fps, start_seconds=start_seconds,
        speed=speed, frame_count=frame_count(duration, request.fps), slots=slots,
        split_sizes=split_sizes,
        piano_sizes=request.piano_sizes or DEFAULT_PIANO_SIZES[roll_mode], roll_mode=roll_mode,
        lookahead_seconds=clamp_lookahead(request.lookahead_seconds if request.lookahead_seconds is not None
                                          else view.lookahead_seconds),
        main_sources=main_sources, tablature_instrument=request.tablature_instrument or view.tablature_instrument,
        staff_key=view.staff_key, viewer_options=view.viewer_options, karaoke_style=dict(request.karaoke_style or {}),
        transpose=audio.pitch_semitones, language=request.language,
        palette=request.palette, is_high_contrast=request.is_high_contrast)
    output = request.output
    temporary = {"video": output.with_name(f".{output.stem}.video.mp4"),
                 "audio": output.with_name(f".{output.stem}.audio.wav"),
                 "part": output.with_name(f".{output.stem}.part.mp4")}
    return ExportPlan(frames, audio, background, frames.frame_count / request.fps, composition,
                      temporary_files=temporary)


COLOR_ARGUMENTS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def to_yuv_filter(encoder: str) -> str:
    """BGRA to the BT.709 limited range YUV 4:2:0 the encoder takes (planar for software, NV12 for the cards)."""
    return f"scale=out_color_matrix=bt709:out_range=tv,format={pixel_format(encoder)}"


def video_command(plan: ExportPlan, output: Path) -> list[str]:
    """ffmpeg receiving the BGRA frames of the viewers through stdin and laying them over the original video (if
    any), with the watermark on top. The frames set the length: the video repeats its last image if it is shorter."""
    frames, composition = plan.frames, plan.composition
    width, height = composition.width, composition.height
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{frames.width}x{frames.height}", "-r", str(frames.fps),
               "-i", "-"]
    steps: list[str] = []
    last = "[0:v]"
    next_input = 1
    if plan.background_video is not None:
        x, y, *_size = composition.viewers_box
        command += ["-ss", f"{frames.start_seconds:.6f}", "-i", str(plan.background_video)]
        steps.append(f"[1:v]setpts=(PTS-STARTPTS)/{frames.speed!r},fps={frames.fps},"
                     f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                     f"pad={width}:{height}:{anchored_position(composition.video_anchor)}:color={BACKGROUND_COLOR},"
                     "tpad=stop=-1:stop_mode=clone[video]")
        steps.append(f"[0:v]format=rgba,colorchannelmixer=aa={composition.viewers_opacity!r}[viewers]")
        steps.append(f"[video][viewers]overlay={x}:{y}:shortest=1[base]")
        last = "[base]"
        next_input = 2
    if composition.watermark_corner:
        margin = even(min(width, height) * MARGIN_SHARE)
        mark_width = even(min(width, height) * WATERMARK_WIDTH_SHARE)
        command += ["-i", str(WATERMARK_PATH)]
        steps.append(f"[{next_input}:v]scale={mark_width}:-2,format=rgba,"
                     f"colorchannelmixer=aa={WATERMARK_OPACITY!r}[mark]")
        steps.append(f"{last}[mark]overlay={corner_position(composition.watermark_corner, margin)}[marked]")
        last = "[marked]"
    if steps:
        command += ["-filter_complex", ";".join(steps) + f";{last}{to_yuv_filter(plan.encoder)}[out]", "-map", "[out]"]
    else:
        command += ["-vf", to_yuv_filter(plan.encoder)]
    command += ["-frames:v", str(frames.frame_count),
                *encoder_arguments(plan.encoder, width=width, height=height, fps=frames.fps), *COLOR_ARGUMENTS,
                "-an", "-f", "mp4", str(output)]
    return command


def anchored_position(anchor: str) -> str:
    """The x:y of `pad` that pushes the fitted video to one side (`top`, `bottom`, `left`, `right`) or centers it."""
    x = {"left": "0", "right": "ow-iw"}.get(anchor, "(ow-iw)/2")
    y = {"top": "0", "bottom": "oh-ih"}.get(anchor, "(oh-ih)/2")
    return f"{x}:{y}"


def corner_position(corner: str, margin: int) -> str:
    """The x:y of `overlay` for an image in a corner ("top-right", "bottom-left"...) at `margin` from the edges."""
    vertical, horizontal = corner.split("-")
    x = f"main_w-overlay_w-{margin}" if horizontal == "right" else str(margin)
    y = f"main_h-overlay_h-{margin}" if vertical == "bottom" else str(margin)
    return f"{x}:{y}"


def mux_command(plan: ExportPlan, video: Path, audio: Path, output: Path) -> list[str]:
    """Image as is and audio to AAC, with the exact length of the video and the index at the start (it plays while it
    downloads)."""
    return ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(video), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", AUDIO_BITRATE,
            "-t", f"{plan.duration_seconds:.6f}", "-movflags", "+faststart", "-f", "mp4", str(output)]


# Audio --------------------------------------------------------------------------------------------------------------


def render_audio(plan: AudioPlan, output: Path, progress: multiprocessing.Value, errors: multiprocessing.Queue) -> None:
    """Audio process: the mix of the span, with the exact length of the video, to a float WAV."""
    # soundfile loads libsndfile: only the audio process needs it.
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
                # The stretcher can leave a few frames short at the end: they are padded with silence up to the
                # length of the video.
                missing = plan.output_frames - target.frames
                if missing > 0:
                    target.write(np.zeros((missing, 2), dtype=np.float32))
        finally:
            pipeline.close()
    except (CodedError, OSError, RuntimeError, ValueError) as error:
        logger.error("Could not render the audio of the video: %s", error)
        errors.put(ErrorInfo.from_exception(error))
        sys.exit(1)


# Cuadros ------------------------------------------------------------------------------------------------------------


class FramePipe:
    """Splits the frames among the drawing processes and hands them over in order. Each process draws into a slot of
    the shared buffer and says so; a slot is reused only once its frame went out to ffmpeg."""

    def __init__(self, plan: FramePlan, worker_count: int) -> None:
        # The drawing workers import Qt and every viewer; this process only spawns them and stays without Qt widgets.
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

    def frames(self, raise_if_cancelled: Callable[[], None]):
        """The frames in order, as a memoryview of the buffer (valid until the next one is asked for)."""
        free = list(range(self.slot_count))
        ready: dict[int, int] = {}
        next_task = 0
        for index in range(self.plan.frame_count):
            while free and next_task < self.plan.frame_count:
                self.tasks.put((next_task, free.pop()))
                next_task += 1
            while index not in ready:
                frame_index, slot, failure = self._next_result(raise_if_cancelled)
                if failure:
                    raise CodedError("export-render-failed", failure)
                ready[frame_index] = slot
            slot = ready.pop(index)
            size = self.plan.frame_bytes
            yield self.view[slot * size:(slot + 1) * size]
            free.append(slot)

    def _next_result(self, raise_if_cancelled: Callable[[], None]) -> tuple[int, int, str]:
        while True:
            raise_if_cancelled()
            try:
                return self.results.get(timeout=RESULT_POLL_SECONDS)
            except queue_module.Empty:
                dead = [worker for worker in self.workers if not worker.is_alive()]
                if dead:
                    raise CodedError("export-render-failed",
                                     f"the process {dead[0].name} ended with code {dead[0].exitcode}") from None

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
    """Reads the ffmpeg stderr in a thread (so the pipe does not fill up), passes it to the log and keeps the end."""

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


def encode_frames(plan: ExportPlan, output: Path, reporter: ProgressReporter, on_frame,
                  raise_if_cancelled: Callable[[], None]) -> None:
    """Draws the frames in parallel and passes them to ffmpeg through stdin; reports progress and calls `on_frame` on
    each frame (the progress of the audio, which runs in another process). A cancel stops it between frames."""
    pipe = FramePipe(plan.frames, plan.worker_count)
    process = subprocess.Popen(video_command(plan, output), stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=encoder_environment(), **hidden_window_options())
    stderr = StderrTail(process)
    try:
        total = plan.frames.frame_count
        for index, frame in enumerate(pipe.frames(raise_if_cancelled)):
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


# Orchestration --------------------------------------------------------------------------------------------------------


def frame_worker_count(requested: int | None, cpu_count: int | None) -> int:
    """Drawing processes: the asked ones or, by default, up to MAX_FRAME_WORKERS leaving cores to the encoder and the
    app."""
    if requested is not None:
        return max(1, requested)
    return max(1, min(MAX_FRAME_WORKERS, (cpu_count or 1) // 4))


class VideoExport:
    """The whole export. `step` is the current step, the one an error shows. A cut (error or SIGTERM) leaves neither
    intermediate files nor the half written file."""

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
        plan = replace(plan, encoder=request.encoder or choose_encoder(request.video_format),
                       worker_count=frame_worker_count(request.workers, os.cpu_count()))
        logger.info("Exporting %s: %d frames of %dx%d at %d fps (%.2f s), encoder %s, %d drawing processes",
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
        audio_process = context.Process(target=render_audio, name="zapada-video-audio",
                                        args=(plan.audio, temporary["audio"], audio_progress, audio_errors),
                                        daemon=True)
        audio_start = plan.audio.start_frame / plan.audio.sample_rate
        audio_total = plan.audio.end_frame / plan.audio.sample_rate - audio_start

        def report_audio() -> None:
            if audio_process.is_alive():
                reporter.update(AUDIO_STEP, min(max(audio_progress.value - audio_start, 0.0), audio_total),
                                audio_total, "seconds")

        try:
            # The frame pipe and the audio process work through multiprocessing queues: the cancel waits for a
            # checkpoint there (progress.cancellation_checkpoints says why).
            with cancellation_checkpoints() as raise_if_cancelled:
                audio_process.start()
                reporter.done(PREPARE_STEP)
                reporter.start(AUDIO_STEP)
                self._start(FRAMES_STEP)
                encode_frames(plan, temporary["video"], reporter, report_audio, raise_if_cancelled)
                reporter.done(FRAMES_STEP)
                self.step = AUDIO_STEP
                while audio_process.is_alive():
                    raise_if_cancelled()
                    audio_process.join(RESULT_POLL_SECONDS)
            if audio_process.exitcode != 0:
                raise _audio_failure(audio_errors, audio_process.exitcode)
            reporter.update(AUDIO_STEP, audio_total, audio_total, "seconds")
            reporter.done(AUDIO_STEP)
            self._start(MUX_STEP)
            result = subprocess.run(mux_command(plan, temporary["video"], temporary["audio"], temporary["part"]),
                                    capture_output=True, text=True, check=False, **hidden_window_options())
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
        return CodedError("export-no-audio", f"the audio process ended with code {exit_code}")
    return CodedError(info.code or "export-no-audio", info.detail, **info.params)


def main(arguments: list[str] | None = None) -> int:
    request = request_from_arguments(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(PREPARE_STEP, 1), PlannedStep(AUDIO_STEP, 2), PlannedStep(FRAMES_STEP, 12),
                   PlannedStep(MUX_STEP, 1)])
    export = VideoExport(request, reporter)

    def run() -> None:
        logger.info("Video exported: %s", export.run())

    return run_cancellable_job(run, reporter, lambda: export.step, f"the video {request.output}",
                               lambda error: ErrorInfo("export-write-failed", {"path": str(request.output)},
                                                       str(error)))


if __name__ == "__main__":
    sys.exit(main())
