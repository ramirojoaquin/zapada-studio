"""The video encoder of the FFmpeg the app runs: the graphics card's when it works, a free software one otherwise.

The installers ship an LGPL FFmpeg, so the app never uses libx264 (GPL). Two formats:

- H.264 ("Compatible"): NVENC (NVIDIA), Quick Sync (Intel), AMF (AMD) or VideoToolbox (macOS), and OpenH264
  (BSD-2-Clause) when the computer has none of them.
- AV1 ("Light"): the AV1 encoder of the card (NVENC from the RTX 40 series, Quick Sync from Arc, AMF from the RX 7000
  series) and SVT-AV1 (BSD-3-Clause-Clear) otherwise.

A listed encoder is not a working one (an FFmpeg with NVENC on a computer without an NVIDIA card, a card without AV1, a
driver without free sessions), so each candidate is probed by encoding a few frames and the first that works, in the
order of `ENCODER_ORDER`, is used. The video export and the proxy of the import build their arguments here.
"""
from __future__ import annotations

import functools
import logging
import math
import os
import subprocess
from collections.abc import Callable

from zapada.errors import CodedError, tail_lines
from zapada.runtime.processes import hidden_window_options

logger = logging.getLogger(__name__)

H264_FORMAT = "h264"
AV1_FORMAT = "av1"
VIDEO_FORMATS = (H264_FORMAT, AV1_FORMAT)
# How the formats are named to people (in error messages).
FORMAT_NAMES = {H264_FORMAT: "H.264", AV1_FORMAT: "AV1"}
OPENH264_ENCODER = "libopenh264"
SVTAV1_ENCODER = "libsvtav1"
# Graphics card first (faster and lighter on the CPU), the software encoder last: every build of the app has it.
ENCODER_ORDER = {
    H264_FORMAT: ("h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox", OPENH264_ENCODER),
    AV1_FORMAT: ("av1_nvenc", "av1_qsv", "av1_amf", SVTAV1_ENCODER),
}
SOFTWARE_ENCODERS = frozenset({OPENH264_ENCODER, SVTAV1_ENCODER})
# What the video is for: an export someone keeps or shares, or the all-intra proxy the player seeks in.
EXPORT_PURPOSE = "export"
PROXY_PURPOSE = "proxy"
LISTING_SECONDS = 30
PROBE_SECONDS = 30
# Probe: a few frames of a size every encoder accepts (Quick Sync and AMF refuse very small images).
PROBE_SIZE = (320, 240)
PROBE_FPS = 30
# OpenH264 has no constant quality mode in FFmpeg, it aims at a bitrate: bits per pixel and frame at 30 fps, measured
# in docs/app.md ("Export video"). The proxy, all key frames, gets more.
OPENH264_BITS_PER_PIXEL = {EXPORT_PURPOSE: 0.07, PROXY_PURPOSE: 0.3}
# SVT-AV1 writes its settings to stderr with no regard for `-v error`: level 1 leaves only its errors.
SVT_LOG_LEVEL = "1"


def encoder_environment() -> dict[str, str]:
    """The environment of an ffmpeg that encodes: the app's, with SVT-AV1 quiet."""
    return {**os.environ, "SVT_LOG": SVT_LOG_LEVEL}


def pixel_format(encoder: str) -> str:
    """The image the encoder takes: NV12 for the graphics cards (Quick Sync and AMF take nothing else), planar 4:2:0
    for the software ones."""
    return "yuv420p" if encoder in SOFTWARE_ENCODERS else "nv12"


@functools.cache
def listed_encoders() -> frozenset[str]:
    """The video encoders the FFmpeg says it has (none if it cannot even list them)."""
    try:
        listing = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 check=False, timeout=LISTING_SECONDS, **hidden_window_options())
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.warning("ffmpeg could not list its encoders: %s", error)
        return frozenset()
    # The legend (" V..... = Video") comes before the "------" line, the encoders after it.
    _legend, _separator, encoders = listing.stdout.partition("------")
    return frozenset(line.split()[1] for line in encoders.splitlines() if line.startswith(" V") and line.split()[1:])


@functools.cache
def is_encoder_working(encoder: str, purpose: str = EXPORT_PURPOSE) -> bool:
    """Whether the encoder encodes a few frames here with the arguments the app gives it: the card, its driver and a
    free session are all there."""
    width, height = PROBE_SIZE
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi",
               "-i", f"testsrc2=size={width}x{height}:rate={PROBE_FPS}:duration=0.2", "-pix_fmt", pixel_format(encoder),
               *encoder_arguments(encoder, width=width, height=height, fps=PROBE_FPS, purpose=purpose),
               "-f", "null", "-"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=PROBE_SECONDS,
                                env=encoder_environment(), **hidden_window_options())
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.info("The %s encoder could not be probed: %s", encoder, error)
        return False
    if result.returncode != 0:
        logger.info("The %s encoder does not work here: %s", encoder, tail_lines(result.stderr, 3))
    return result.returncode == 0


def choose_encoder(video_format: str, purpose: str = EXPORT_PURPOSE,
                   listed: Callable[[], frozenset[str]] = listed_encoders,
                   is_working: Callable[[str, str], bool] = is_encoder_working) -> str:
    """The first encoder of the format that FFmpeg lists and that works with the purpose's arguments;
    `video-encoder-missing` if none does."""
    available = listed()
    for encoder in ENCODER_ORDER[video_format]:
        if encoder in available and is_working(encoder, purpose):
            logger.info("Video encoder for %s: %s", video_format, encoder)
            return encoder
    raise CodedError("video-encoder-missing", f"listed: {', '.join(sorted(available)) or 'none'}",
                     format=FORMAT_NAMES[video_format])


def openh264_bitrate(width: int, height: int, fps: int, purpose: str) -> int:
    """The bitrate OpenH264 aims at, in kb/s: the bits per pixel of the purpose, growing with the square root of the
    frame rate (at 60 fps each frame changes less than at 30)."""
    bits_per_second = width * height * 30 * OPENH264_BITS_PER_PIXEL[purpose] * math.sqrt(fps / 30)
    return round(bits_per_second / 1000)


def encoder_arguments(encoder: str, *, width: int, height: int, fps: int, purpose: str = EXPORT_PURPOSE) -> list[str]:
    """Arguments from `-c:v` on: constant quality where the encoder has it, a key frame every 2 s in an export and on
    every frame of the proxy (its seeks land on any frame)."""
    is_proxy = purpose == PROXY_PURPOSE
    # All intra has no B-frames, which the card encoders refuse to combine with a 1-frame group.
    keyframes = ["-g", "1", "-bf", "0"] if is_proxy else ["-g", str(fps * 2)]
    # NVENC: the `hq` tune turns on look-ahead and B-frame planning, and the driver rejects it with a 1-frame group
    # (error -22 at the first frame, measured on an RTX 3070 with driver 620). The `ll` tune (low latency) takes it and
    # writes only IDR frames; the export keeps `hq`.
    nvenc_tune = "ll" if is_proxy else "hq"
    if encoder == "h264_nvenc":
        # Preset p5 with constant quality VBR (`-cq`, with `-b:v 0` so no rate limits it), as the NVIDIA guide
        # recommends for unhurried encoding.
        return ["-c:v", encoder, "-preset", "p5", "-tune", nvenc_tune, "-rc", "vbr", "-cq", "18" if is_proxy else "21",
                "-b:v", "0", "-spatial-aq", "1", "-profile:v", "high", *keyframes]
    if encoder == "av1_nvenc":
        return ["-c:v", encoder, "-preset", "p5", "-tune", nvenc_tune, "-rc", "vbr", "-cq", "30", "-b:v", "0",
                "-spatial-aq", "1", *keyframes]
    # Quick Sync, AMF and VideoToolbox take a 1-frame group with no B-frames as it is (their FFmpeg wrappers map `-g`
    # to the encoder's GOP size, and Quick Sync makes every I frame an IDR with its default `idr_interval 0`); not
    # run here, written from their documentation.
    if encoder == "h264_qsv":
        return ["-c:v", encoder, "-preset", "slow", "-global_quality", "22", "-profile:v", "high", *keyframes]
    if encoder == "av1_qsv":
        return ["-c:v", encoder, "-preset", "slow", "-global_quality", "28", *keyframes]
    if encoder == "h264_amf":
        return ["-c:v", encoder, "-usage", "transcoding", "-quality", "quality", "-rc", "cqp", "-qp_i", "18",
                "-qp_p", "20", "-qp_b", "22", "-profile:v", "high", *keyframes]
    if encoder == "av1_amf":
        return ["-c:v", encoder, "-usage", "transcoding", "-quality", "quality", "-rc", "cqp", "-qp_i", "100",
                "-qp_p", "110", *keyframes]
    if encoder == "h264_videotoolbox":
        # `-allow_sw`: Apple's own software encoder where the Mac has no hardware one (a virtual machine).
        return ["-c:v", encoder, "-q:v", "65", "-allow_sw", "1", "-profile:v", "high", *keyframes]
    if encoder == OPENH264_ENCODER:
        bitrate = openh264_bitrate(width, height, fps, purpose)
        return ["-c:v", encoder, "-rc_mode", "bitrate", "-b:v", f"{bitrate}k", "-profile:v", "high", *keyframes]
    if encoder == SVTAV1_ENCODER:
        return ["-c:v", encoder, "-preset", "8", "-crf", "36", *keyframes]
    raise ValueError(f"unknown video encoder: {encoder}")
