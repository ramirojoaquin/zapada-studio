"""`clean-audio` step: the original is not touched, the output goes apart with its report and the errors come out with a
code."""
from __future__ import annotations

import numpy as np
import pytest
import soundfile

from zapada.audio.clean_audio import CleanOptions
from zapada.cli import COMMANDS
from zapada.progress import parse_line
from zapada.works import clean_audio as step
from zapada.works.stages import CLEAN_AUDIO_STAGE
from zapada.works.work import WorkPaths

RATE = 22050


def write_work(tmp_path, with_audio: bool = True) -> WorkPaths:
    paths = WorkPaths(tmp_path / "obra")
    paths.transcription_dir.mkdir(parents=True)
    if with_audio:
        times = np.arange(RATE * 4) / RATE
        music = 0.3 * np.sin(2 * np.pi * 440 * times) * np.abs(np.sin(2 * np.pi * 1.5 * times))
        hum = 0.1 * np.sin(2 * np.pi * 50 * times)
        audio = np.stack([music + hum, music + hum], axis=1)
        audio[RATE, :] += 0.8
        soundfile.write(str(paths.audio_file), audio, RATE, subtype="PCM_16")
    return paths


def test_the_cleaning_is_written_apart_and_the_original_stays(tmp_path):
    paths = write_work(tmp_path)
    before = paths.audio_file.read_bytes()
    assert step.main([str(paths.root)]) == 0
    assert paths.audio_file.read_bytes() == before
    assert step.has_clean_audio(paths)
    info = soundfile.info(str(paths.clean_audio_file))
    assert (info.samplerate, info.channels, info.format) == (RATE, 2, "FLAC")
    report = step.read_clean_report(paths)
    assert report["source"] == "audio.wav" and report["result"]["hum_hz"] == 50.0
    assert report["result"]["clicks_removed"] >= 1
    assert report["result"]["hum_before_db"] - report["result"]["hum_after_db"] > 15
    assert not list(paths.transcription_dir.glob(".*.part"))


def test_a_new_cleaning_replaces_the_previous_one(tmp_path):
    paths = write_work(tmp_path)
    assert step.main([str(paths.root), "--no-noise", "--no-clicks"]) == 0
    assert step.read_clean_report(paths)["options"]["noise"] is False
    assert step.main([str(paths.root), "--no-noise"]) == 0
    assert step.read_clean_report(paths)["options"]["clicks"] is True


def test_discarding_removes_the_cleaning_and_keeps_the_original(tmp_path):
    paths = write_work(tmp_path)
    assert step.main([str(paths.root), "--no-noise"]) == 0
    assert step.discard_clean_audio(paths) is True
    assert not step.has_clean_audio(paths) and step.read_clean_report(paths) is None
    assert paths.audio_file.is_file()
    assert step.discard_clean_audio(paths) is False


def test_a_work_without_audio_fails_with_its_code(tmp_path, capsys):
    paths = write_work(tmp_path, with_audio=False)
    assert step.main([str(paths.root)]) == 1
    events = [parse_line(line) or {} for line in capsys.readouterr().out.splitlines()]
    assert any(event.get("error", {}).get("code") == "clean-audio-no-audio" for event in events)


def test_the_arguments_round_trip(tmp_path):
    options = CleanOptions(is_hum_removed=False, are_clicks_removed=False, mains_hz=60.0, noise_reduction=0.5)
    arguments = step.build_arguments(options, tmp_path)
    assert arguments[0] == CLEAN_AUDIO_STAGE
    root, parsed = step.options_from_arguments(arguments[1:])
    assert root == tmp_path and parsed == options


@pytest.mark.parametrize("amount", ["1.5", "-0.1"])
def test_the_amount_must_be_between_0_and_1(tmp_path, amount):
    with pytest.raises(SystemExit):
        step.options_from_arguments([str(tmp_path), "--amount", amount])


def test_the_command_is_registered():
    assert "clean-audio" in COMMANDS
