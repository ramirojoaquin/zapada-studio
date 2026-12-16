"""Settings > Audio without an interface: the buffer and its latency, the drivers and outputs PortAudio reports, the
device that is opened, how the choice is saved and when stuttering deserves a notice."""
import pytest
from fake_sound_library import FakeSoundLibrary
from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings
from zapada.audio import output_devices
from zapada.audio.output_devices import (
    AUTOMATIC_BUFFER,
    OutputSettings,
    buffer_milliseconds,
    list_host_apis,
    list_output_devices,
    resolve_device,
    valid_buffer,
)
from zapada.audio.stutter_watch import STUTTER_UNDERFLOWS, STUTTER_WINDOW_SECONDS, StutterWatch
from zapada.errors import CodedError


@pytest.fixture
def library() -> FakeSoundLibrary:
    return FakeSoundLibrary()


def test_automatic_is_512_frames_with_two_blocks_queued():
    automatic = OutputSettings()
    assert automatic.buffer_frames == AUTOMATIC_BUFFER and automatic.block_frames == 512
    assert automatic.suggested_latency(48_000) == pytest.approx(2 * 512 / 48_000)


def test_a_chosen_buffer_sets_the_block_and_the_latency_follows_it_at_the_work_rate():
    settings = OutputSettings(buffer_frames=1024)
    assert settings.block_frames == 1024
    assert settings.suggested_latency(44_100) == pytest.approx(2048 / 44_100)
    assert buffer_milliseconds(512, 48_000) == pytest.approx(10.666, abs=0.001)


def test_a_saved_buffer_that_is_not_a_choice_is_automatic():
    assert valid_buffer("2048") == 2048
    for value in ("300", "abc", None, -1):
        assert valid_buffer(value) == AUTOMATIC_BUFFER


def test_the_drivers_and_outputs_offered_are_the_ones_with_a_stereo_output(library):
    assert list_host_apis(library) == ["ALSA", "JACK Audio Connection Kit"]
    assert list_output_devices("", library) == ["HDMI", "default"]
    assert list_output_devices("JACK Audio Connection Kit", library) == ["system", "Broken output"]


def test_the_device_opened_follows_the_driver_and_the_output(library):
    assert resolve_device(OutputSettings(), library) is None
    assert resolve_device(OutputSettings("JACK Audio Connection Kit"), library) == 4
    assert resolve_device(OutputSettings("ALSA", "HDMI"), library) == 1
    assert resolve_device(OutputSettings("", "HDMI"), library) == 1


def test_an_output_or_driver_that_is_gone_fails_with_its_code(library):
    for settings in (OutputSettings("ALSA", "USB interface"), OutputSettings("ASIO")):
        with pytest.raises(CodedError) as caught:
            resolve_device(settings, library)
        assert caught.value.info.code == "mix-device-failed"


def test_without_portaudio_listing_fails_with_its_code(monkeypatch):
    def missing():
        raise CodedError("mix-device-failed", "PortAudio library not found")

    monkeypatch.setattr(output_devices, "sound_library", missing)
    with pytest.raises(CodedError):
        list_host_apis()


def test_the_output_is_saved_and_read_back(tmp_path):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings = AppSettings(store)
    assert settings.audio_output == OutputSettings()
    settings.audio_output = OutputSettings("JACK Audio Connection Kit", "system", 2048)
    store.sync()
    again = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert again.audio_output == OutputSettings("JACK Audio Connection Kit", "system", 2048)
    store.setValue("audio/output_buffer_frames", "77")
    assert settings.audio_output.buffer_frames == AUTOMATIC_BUFFER


def test_stuttering_is_noticed_once_when_underflows_repeat_within_the_window():
    watch = StutterWatch()
    assert not watch.add(STUTTER_UNDERFLOWS - 1, 0.0)
    assert not watch.add(1, STUTTER_WINDOW_SECONDS + 1.0)
    assert watch.add(STUTTER_UNDERFLOWS - 1, STUTTER_WINDOW_SECONDS + 2.0)
    assert not watch.add(STUTTER_UNDERFLOWS * 3, STUTTER_WINDOW_SECONDS + 3.0)
    assert watch.has_warned


def test_scattered_underflows_are_not_stuttering():
    watch = StutterWatch()
    assert not any(watch.add(1, second * 3.0) for second in range(30))
