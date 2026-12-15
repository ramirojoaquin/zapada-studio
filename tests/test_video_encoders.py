"""The video encoder: the graphics card's when it works, OpenH264 or SVT-AV1 otherwise, never libx264. The choice
runs on fake listings and probes; the last test asks the real FFmpeg."""
import subprocess

import pytest

from zapada.errors import CodedError
from zapada.runtime import video_encoders
from zapada.runtime.video_encoders import (
    AV1_FORMAT,
    ENCODER_ORDER,
    H264_FORMAT,
    OPENH264_ENCODER,
    PROXY_PURPOSE,
    SVTAV1_ENCODER,
    choose_encoder,
    encoder_arguments,
    openh264_bitrate,
    pixel_format,
)

LGPL_LISTING = frozenset({"libopenh264", "h264_nvenc", "h264_qsv", "h264_amf", "libsvtav1", "av1_nvenc", "av1_qsv",
                          "av1_amf", "mpeg4"})


def listing(*encoders: str):
    return lambda: frozenset(encoders)


def working(*encoders: str):
    probed: list[str] = []

    def is_working(encoder: str, purpose: str) -> bool:
        probed.append(encoder)
        return encoder in encoders

    is_working.probed = probed
    return is_working


def test_the_card_encoder_comes_first_when_it_works():
    card_and_openh264 = working("h264_nvenc", "libopenh264")
    assert choose_encoder(H264_FORMAT, "export", lambda: LGPL_LISTING, card_and_openh264) == "h264_nvenc"
    assert choose_encoder(AV1_FORMAT, "export", lambda: LGPL_LISTING, working("av1_qsv", "libsvtav1")) == "av1_qsv"


def test_a_listed_encoder_that_fails_its_probe_falls_back_in_order():
    # An NVIDIA card without AV1 (RTX 30) and an FFmpeg that lists every card's encoder.
    is_working = working("h264_nvenc", "libopenh264", "libsvtav1")
    assert choose_encoder(AV1_FORMAT, "export", lambda: LGPL_LISTING, is_working) == SVTAV1_ENCODER
    assert is_working.probed == ["av1_nvenc", "av1_qsv", "av1_amf", "libsvtav1"]
    no_card = working("libopenh264")
    assert choose_encoder(H264_FORMAT, PROXY_PURPOSE, lambda: LGPL_LISTING, no_card) == OPENH264_ENCODER
    assert no_card.probed == ["h264_nvenc", "h264_qsv", "h264_amf", "libopenh264"], "VideoToolbox is not listed"


def test_an_unlisted_encoder_is_never_probed_and_libx264_is_never_chosen():
    is_working = working("libx264", "h264_videotoolbox")
    chosen = choose_encoder(H264_FORMAT, "export", listing("libx264", "h264_videotoolbox"), is_working)
    assert chosen == "h264_videotoolbox"
    assert is_working.probed == ["h264_videotoolbox"]
    assert "libx264" not in {encoder for order in ENCODER_ORDER.values() for encoder in order}


def test_no_working_encoder_fails_with_its_code_and_format():
    with pytest.raises(CodedError) as raised:
        choose_encoder(H264_FORMAT, "export", listing("libx264", "h264_nvenc"), working("libx264"))
    assert raised.value.info.code == "video-encoder-missing" and raised.value.info.params == {"format": "H.264"}
    with pytest.raises(CodedError):
        choose_encoder(AV1_FORMAT, "export", listing(), working())


def test_the_listing_reads_the_video_encoders_and_survives_a_missing_ffmpeg(monkeypatch):
    text = (" Encoders:\n V..... = Video\n ------\n V....D libopenh264  OpenH264 (codec h264)\n"
            " A....D aac          AAC\n V....D libsvtav1    SVT-AV1 (codec av1)\n")
    video_encoders.listed_encoders.cache_clear()
    monkeypatch.setattr(video_encoders.subprocess, "run",
                        lambda *args, **options: subprocess.CompletedProcess(args, 0, text, ""))
    assert video_encoders.listed_encoders() == {"libopenh264", "libsvtav1"}
    video_encoders.listed_encoders.cache_clear()

    def fail(*args, **options):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(video_encoders.subprocess, "run", fail)
    assert video_encoders.listed_encoders() == frozenset()
    video_encoders.listed_encoders.cache_clear()


def test_the_probe_encodes_with_the_real_arguments_and_reports_a_failure(monkeypatch):
    commands = []

    def run(command, **options):
        commands.append((command, options["env"]))
        return subprocess.CompletedProcess(command, 1 if "av1_nvenc" in command else 0, "", "no AV1 on this card")

    video_encoders.is_encoder_working.cache_clear()
    monkeypatch.setattr(video_encoders.subprocess, "run", run)
    assert video_encoders.is_encoder_working("h264_nvenc") and not video_encoders.is_encoder_working("av1_nvenc")
    assert video_encoders.is_encoder_working("h264_nvenc", PROXY_PURPOSE)
    assert commands[2][0][commands[2][0].index("-bf") + 1] == "0", "the proxy probe uses the proxy's arguments"
    command, environment = commands[0]
    assert command[command.index("-pix_fmt") + 1] == "nv12" and "-cq" in command and command[-3:] == ["-f", "null",
                                                                                                    "-"]
    assert environment["SVT_LOG"] == "1"
    video_encoders.is_encoder_working.cache_clear()


def test_each_encoder_gets_constant_quality_and_key_frames_by_purpose():
    for encoder in {encoder for order in ENCODER_ORDER.values() for encoder in order}:
        export = encoder_arguments(encoder, width=1920, height=1080, fps=60)
        proxy = encoder_arguments(encoder, width=1280, height=720, fps=30, purpose=PROXY_PURPOSE)
        assert export[:2] == ["-c:v", encoder] and export[-2:] == ["-g", "120"], encoder
        assert proxy[-4:] == ["-g", "1", "-bf", "0"], encoder
    assert encoder_arguments("libsvtav1", width=1920, height=1080, fps=30)[2:6] == ["-preset", "8", "-crf", "36"]
    assert pixel_format("libopenh264") == "yuv420p" and pixel_format("h264_qsv") == "nv12"
    with pytest.raises(ValueError):
        encoder_arguments("libx264", width=1920, height=1080, fps=30)


def test_openh264_aims_at_the_measured_bitrate_and_more_for_the_proxy():
    assert openh264_bitrate(1920, 1080, 30, "export") == 4355
    assert openh264_bitrate(1920, 1080, 60, "export") == 6158
    assert openh264_bitrate(1280, 720, 30, PROXY_PURPOSE) == 8294
    arguments = encoder_arguments(OPENH264_ENCODER, width=1920, height=1080, fps=30)
    assert arguments == ["-c:v", "libopenh264", "-rc_mode", "bitrate", "-b:v", "4355k", "-profile:v", "high",
                         "-g", "60"]


def test_the_real_ffmpeg_has_a_working_encoder_of_some_format():
    """The FFmpeg of this machine: every listed candidate is probed for real and the chooser never returns libx264."""
    video_encoders.listed_encoders.cache_clear()
    video_encoders.is_encoder_working.cache_clear()
    chosen = []
    for video_format in (H264_FORMAT, AV1_FORMAT):
        try:
            chosen.append(choose_encoder(video_format))
        except CodedError as error:
            assert error.info.code == "video-encoder-missing"
    if not chosen:
        pytest.skip("this FFmpeg has no working H.264 or AV1 encoder of the app")
    assert "libx264" not in chosen
