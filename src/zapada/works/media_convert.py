"""The import's external tools (ffmpeg and ffprobe): reading the media, remux, all-intra proxy, audio.wav and thumbnail,
with progress in seconds of media processed against the known duration, and the error of their steps."""
from __future__ import annotations

import json
import logging
import subprocess
import threading
from pathlib import Path

from zapada.errors import CodedError, tail_lines
from zapada.files import atomic_destination
from zapada.progress import ProgressReporter
from zapada.runtime.processes import hidden_window_options
from zapada.runtime.video_encoders import H264_FORMAT, PROXY_PURPOSE, choose_encoder, encoder_arguments, pixel_format
from zapada.works import library

logger = logging.getLogger(__name__)

COPYABLE_AUDIO_CODECS = {"opus", "aac", "mp3", "ac3", "eac3", "flac", "alac"}
HARMLESS_DECODE_MESSAGE = "Error parsing Opus packet header"
FFMPEG_TIME_KEY = "out_time_us="


class FetchError(CodedError):
    """Explicit failure of a fetch step, with its code (the app builds the message; see docs/formats.md)."""


def parse_frame_rate(text: str) -> float:
    numerator, _, denominator = text.partition("/")
    divisor = float(denominator) if denominator else 1.0
    if divisor == 0:
        raise FetchError("invalid-frame-rate", value=text)
    return round(float(numerator) / divisor, 3)


def run_command(command: list[str], operation: str) -> subprocess.CompletedProcess:
    """Runs an external tool; `operation` is the id of what it does (metadata, probe, ...) for the message."""
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False, **hidden_window_options())
    except OSError as error:
        raise FetchError("command-not-run", str(error), tool=command[0]) from error
    if completed.returncode != 0:
        raise FetchError("command-failed", tail_lines(completed.stderr, 5), operation=operation,
                         exit_code=completed.returncode)
    return completed


def parse_ffmpeg_progress_line(line: str) -> float | None:
    """Seconds of media already processed from a line of `ffmpeg -progress`; None if the line is another key."""
    if not line.startswith(FFMPEG_TIME_KEY):
        return None
    value = line[len(FFMPEG_TIME_KEY):].strip()
    if not value.lstrip("-").isdigit():
        return None
    return max(0.0, int(value) / 1_000_000)


def with_ffmpeg_progress(command: list[str]) -> list[str]:
    """The same ffmpeg reporting its progress on stdout (key=value pairs) and without the statistics line."""
    return [command[0], "-nostats", "-progress", "pipe:1", *command[1:]]


def run_ffmpeg(command: list[str], step: str, duration: float | None,
               reporter: ProgressReporter) -> tuple[int, str]:
    """Runs ffmpeg reporting seconds processed against `duration`; returns the code and its stderr.

    stderr is drained in a separate thread: YouTube's Opus can write thousands of warnings and fill the pipe.
    """
    try:
        process = subprocess.Popen(with_ffmpeg_progress(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, errors="replace", **hidden_window_options())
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
    """ffmpeg that must finish successfully (the step id is the error's operation); with `decoded_media` ("audio" or
    "video"), also without decoding errors in its stderr."""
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
    """Duration and format of a file; without video (`requires_video` false) width, height and frames stay at 0."""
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
    """Decoding warnings (except the known ones from YouTube's Opus) make the step fail that already decoded the whole
    file: the proxy (the whole video) and audio.wav (the whole audio) replace the separate verification."""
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


PROXY_HEIGHT = 720
# The size and rate the bitrate of OpenH264 is computed for: the source's are not known when the command is built.
PROXY_NOMINAL_SIZE = (1280, PROXY_HEIGHT)
PROXY_NOMINAL_FPS = 30


def choose_proxy_encoder() -> str:
    """The H.264 encoder of the proxy; `video-encoder-missing` if none works here."""
    return choose_encoder(H264_FORMAT, PROXY_PURPOSE)


def proxy_video_arguments() -> list[str]:
    """720p H.264, every frame a key frame (seeks land on any frame): the graphics card's encoder when it works,
    OpenH264 with more bitrate otherwise (`zapada.runtime.video_encoders`)."""
    encoder = choose_proxy_encoder()
    width, height = PROXY_NOMINAL_SIZE
    arguments = encoder_arguments(encoder, width=width, height=height, fps=PROXY_NOMINAL_FPS, purpose=PROXY_PURPOSE)
    return ["-vf", f"scale=-2:{PROXY_HEIGHT}", *arguments, "-pix_fmt", pixel_format(encoder)]


def build_proxy_command(original: Path, audio_codec: str, destination: Path) -> list[str]:
    audio_args = ["-c:a", "copy"] if audio_codec in COPYABLE_AUDIO_CODECS else ["-c:a", "aac", "-b:a", "192k"]
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(original), "-map", "0:v:0", "-map", "0:a:0",
        *proxy_video_arguments(), *audio_args, "-movflags", "+faststart", str(destination),
    ]


def build_audio_command(original: Path, destination: Path) -> list[str]:
    return [
        "ffmpeg", "-v", "error", "-y", "-i", str(original), "-vn", "-map", "0:a:0",
        "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", "-f", "wav", str(destination),
    ]


def build_audio_track_command(source: Path, destination: Path) -> list[str]:
    """The audio track of a video without re-encoding, in an audio-only container (Matroska accepts any codec)."""
    return ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-vn", "-map", "0:a:0", "-c:a", "copy", str(destination)]


def make_thumbnail(video: Path, target: Path, duration: float, is_still: bool = False) -> None:
    """The library thumbnail (analysis/thumb.jpg), written to a partial and renamed when done. An image (`is_still`, a
    site's cover art) is scaled whole: there is no 20 % frame to choose."""
    target.parent.mkdir(parents=True, exist_ok=True)
    seconds = 0.0 if is_still else library.thumbnail_seconds(duration)
    with atomic_destination(target) as partial:
        run_command(library.build_thumbnail_command("ffmpeg", video, partial, seconds), "thumbnail")
