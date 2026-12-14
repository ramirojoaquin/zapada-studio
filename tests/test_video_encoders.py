"""The software H.264 encoder: libx264 if the FFmpeg has it, OpenH264 in the LGPL FFmpeg of the installers."""
import subprocess

import pytest

from zapada.runtime import video_encoders
from zapada.runtime.video_encoders import OPENH264_ENCODER, X264_ENCODER

LISTING = " V....D {} some H.264 encoder (codec h264)\n"


def fake_listing(monkeypatch, encoders: list[str], return_code: int = 0):
    video_encoders.find_software_h264_encoder.cache_clear()
    text = " Encoders:\n V..... = Video\n ------\n" + "".join(LISTING.format(name) for name in encoders)
    monkeypatch.setattr(video_encoders.subprocess, "run",
                        lambda *args, **options: subprocess.CompletedProcess(args, return_code, text, ""))
    yield
    video_encoders.find_software_h264_encoder.cache_clear()


@pytest.fixture
def with_x264(monkeypatch):
    yield from fake_listing(monkeypatch, ["libopenh264", "libx264", "h264_nvenc"])


@pytest.fixture
def without_x264(monkeypatch):
    yield from fake_listing(monkeypatch, ["libopenh264", "h264_nvenc"])


@pytest.fixture
def without_any(monkeypatch):
    yield from fake_listing(monkeypatch, ["h264_nvenc"])


def test_prefers_x264_when_the_ffmpeg_has_it(with_x264):
    assert video_encoders.find_software_h264_encoder() == X264_ENCODER


def test_falls_back_to_openh264_in_the_lgpl_ffmpeg(without_x264):
    assert video_encoders.find_software_h264_encoder() == OPENH264_ENCODER


def test_assumes_x264_when_no_software_encoder_is_listed(without_any):
    assert video_encoders.find_software_h264_encoder() == X264_ENCODER


def test_assumes_x264_when_ffmpeg_does_not_run(monkeypatch):
    video_encoders.find_software_h264_encoder.cache_clear()

    def fail(*args, **options):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(video_encoders.subprocess, "run", fail)
    assert video_encoders.find_software_h264_encoder() == X264_ENCODER
    video_encoders.find_software_h264_encoder.cache_clear()


def test_x264_arguments_keep_the_measured_settings(with_x264):
    arguments = video_encoders.software_h264_arguments(quality=20, preset="veryfast", keyframe_interval=120,
                                                       is_high_profile=True)
    assert arguments == ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high", "-g", "120"]
    proxy = video_encoders.software_h264_arguments(quality=18, preset="veryfast", keyframe_interval=1,
                                                   is_fast_decode=True)
    assert proxy == ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", "1", "-tune", "fastdecode"]


def test_openh264_arguments_use_quality_mode_and_the_same_key_frames(without_x264):
    arguments = video_encoders.software_h264_arguments(quality=20, preset="veryfast", keyframe_interval=60)
    assert arguments == ["-c:v", "libopenh264", "-rc_mode", "quality", "-profile:v", "high", "-g", "60"]
