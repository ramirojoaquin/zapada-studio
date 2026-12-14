"""The software H.264 encoder of the FFmpeg the app runs.

The installers ship an LGPL FFmpeg, which cannot contain libx264 (GPL); it has OpenH264 (BSD-2-Clause) instead. A
system FFmpeg, as in a checkout, usually has libx264. The proxy of the import and the video export ask here which of
the two to use and build their arguments for it.
"""
from __future__ import annotations

import functools
import logging
import subprocess

from zapada.runtime.processes import hidden_window_options

logger = logging.getLogger(__name__)

X264_ENCODER = "libx264"
OPENH264_ENCODER = "libopenh264"
LISTING_SECONDS = 30


@functools.cache
def find_software_h264_encoder() -> str:
    """`libx264` if the FFmpeg lists it, otherwise `libopenh264`. If the FFmpeg cannot even list its encoders, the
    answer is `libx264` and the step that uses it fails with FFmpeg's own message."""
    try:
        listing = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 check=False, timeout=LISTING_SECONDS, **hidden_window_options())
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.warning("ffmpeg could not list its encoders, assuming libx264: %s", error)
        return X264_ENCODER
    encoders = {line.split()[1] for line in listing.stdout.splitlines() if line.startswith(" V") and line.split()[1:]}
    if X264_ENCODER not in encoders and OPENH264_ENCODER in encoders:
        return OPENH264_ENCODER
    return X264_ENCODER


def software_h264_arguments(*, quality: int, preset: str, keyframe_interval: int, is_high_profile: bool = False,
                            is_fast_decode: bool = False) -> list[str]:
    """Arguments of `-c:v` for the encoder `find_software_h264_encoder` returns, at a constant quality (`quality` is
    the CRF of libx264; OpenH264 has no CRF and uses its own quality mode)."""
    keyframes = ["-g", str(keyframe_interval)]
    if find_software_h264_encoder() == OPENH264_ENCODER:
        return ["-c:v", OPENH264_ENCODER, "-rc_mode", "quality", "-profile:v", "high", *keyframes]
    profile = ["-profile:v", "high"] if is_high_profile else []
    tune = ["-tune", "fastdecode"] if is_fast_decode else []
    return ["-c:v", X264_ENCODER, "-preset", preset, "-crf", str(quality), *profile, *keyframes, *tune]
