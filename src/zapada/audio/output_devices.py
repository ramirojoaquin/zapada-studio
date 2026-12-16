"""The mixer's output: driver (PortAudio host API), device and buffer, chosen in Settings > Audio. Without Qt.

The empty driver and device are the system's default. The buffer is a block size in frames, with two blocks queued at
the device so that one late block is not heard; "Automatic" (0) is 512-frame blocks (21.3 ms queued at 48 kHz). It
used to queue one block (PortAudio's low latency, 10.7 ms): on a loaded machine a wait of the audio thread for the
GIL of 10 to 15 ms still emptied it about once every 25 seconds, and with two blocks it did not (docs/app.md,
"Audio output"). Only the drivers sounddevice reports are offered (ASIO only if the bundled PortAudio has it)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import ModuleType

from zapada.errors import CodedError

SYSTEM_DEFAULT = ""
AUTOMATIC_BUFFER = 0
BUFFER_CHOICES = (256, 512, 1024, 2048, 4096)
AUTOMATIC_BLOCK_FRAMES = 512
QUEUED_BLOCKS = 2
OUTPUT_CHANNELS = 2
# Sample rate shown next to the buffer when no work is loaded: the one the live outputs and most devices use.
DEFAULT_SAMPLE_RATE = 48_000
# mpv's audio output for each PortAudio driver (`--audio-device` is "<output>/<device>"); a driver mpv lacks (MME,
# DirectSound, ASIO, OSS) plays on mpv's automatic choice, the system's default output.
MPV_AUTOMATIC_DEVICE = "auto"
MPV_OUTPUTS = {"ALSA": "alsa", "PulseAudio": "pulse", "JACK Audio Connection Kit": "jack", "Core Audio": "coreaudio",
               "Windows WASAPI": "wasapi"}
# A sound card's own ALSA output, as PortAudio names it ("HDA Intel PCH: ALC892 Analog (hw:0,0)"). It takes one stream
# at a time, and every sound of the app (the mixer, the live piano and voices, mpv) opens its own on the chosen output:
# the first would lock the others out, so it is not offered. The card stays reachable through a sound server (the
# PulseAudio or JACK driver, or ALSA's "default" on PipeWire) or ALSA's shared outputs ("default", "dmix").
ALSA_HARDWARE_NAME = re.compile(r"\(hw:\d+,\d+\)$")
# mpv's jack-port is a POSIX extended regular expression over the JACK port names ("<client>:<port>").
EXTENDED_REGEX_SPECIAL = re.compile(r"([.\[\]()*+?{}|^$\\])")


@dataclass(frozen=True, slots=True)
class OutputSettings:
    host_api: str = SYSTEM_DEFAULT
    device: str = SYSTEM_DEFAULT
    buffer_frames: int = AUTOMATIC_BUFFER

    @property
    def block_frames(self) -> int:
        return self.buffer_frames or AUTOMATIC_BLOCK_FRAMES

    def suggested_latency(self, sample_rate: int) -> float:
        """The output latency asked from PortAudio, in seconds: two blocks. It is also the latency assumed when the
        driver reports none (JACK, PulseAudio before it starts)."""
        return QUEUED_BLOCKS * self.block_frames / sample_rate

    def as_order(self) -> tuple[str, str, str, int]:
        """The "output" order the audio processes (mixer, live piano, live voices) take."""
        return ("output", self.host_api, self.device, self.buffer_frames)


def valid_buffer(frames: object) -> int:
    """A saved buffer, or Automatic if it is not one of the choices."""
    try:
        value = int(frames)
    except (TypeError, ValueError):
        return AUTOMATIC_BUFFER
    return value if value in BUFFER_CHOICES else AUTOMATIC_BUFFER


def buffer_milliseconds(frames: int, sample_rate: int) -> float:
    return 1000.0 * frames / sample_rate


@dataclass(frozen=True, slots=True)
class OutputDevice:
    name: str
    host_api: str
    index: int


def sound_library() -> ModuleType:
    """sounddevice (PortAudio); CodedError if the system has no PortAudio."""
    try:
        import sounddevice
    except OSError as error:
        raise CodedError("mix-device-failed", str(error)) from error
    return sounddevice


def _host_api_names(library: ModuleType) -> list[str]:
    return [api["name"] for api in library.query_hostapis()]


def output_devices(library: ModuleType | None = None) -> list[OutputDevice]:
    """Every device with a stereo output that the app's outputs can share, with the name of its driver."""
    library = library or sound_library()
    names = _host_api_names(library)
    return [OutputDevice(entry["name"], names[entry["hostapi"]], index)
            for index, entry in enumerate(library.query_devices())
            if entry["max_output_channels"] >= OUTPUT_CHANNELS and not is_exclusive_output(entry["name"])]


def is_exclusive_output(name: str) -> bool:
    return ALSA_HARDWARE_NAME.search(name) is not None


def list_host_apis(library: ModuleType | None = None) -> list[str]:
    """The drivers that have at least one stereo output, in PortAudio's order (the system's default first)."""
    devices = output_devices(library)
    return list(dict.fromkeys(device.host_api for device in devices))


def default_host_api(library: ModuleType | None = None) -> str:
    library = library or sound_library()
    return _host_api_names(library)[library.default.hostapi]


def list_output_devices(host_api: str, library: ModuleType | None = None) -> list[str]:
    """Names of the stereo outputs of a driver (the system's default driver if empty)."""
    library = library or sound_library()
    host_api = host_api or default_host_api(library)
    return [device.name for device in output_devices(library) if device.host_api == host_api]


def resolve_device(settings: OutputSettings, library: ModuleType | None = None) -> int | None:
    """The PortAudio index to open: None for the system's default output; the driver's default output for a driver
    without a device. CodedError "mix-device-failed" if the driver or the device is no longer there."""
    if settings.host_api == SYSTEM_DEFAULT and settings.device == SYSTEM_DEFAULT:
        return None
    library = library or sound_library()
    names = _host_api_names(library)
    host_api = settings.host_api or default_host_api(library)
    if host_api not in names:
        raise CodedError("mix-device-failed", f"The driver {host_api} is not available")
    if settings.device == SYSTEM_DEFAULT:
        index = library.query_hostapis(names.index(host_api))["default_output_device"]
        if index < 0:
            raise CodedError("mix-device-failed", f"{host_api} has no default output")
        return index
    for device in output_devices(library):
        if device.host_api == host_api and device.name == settings.device:
            return device.index
    raise CodedError("mix-device-failed", f"The output {settings.device} ({host_api}) is not connected")



@dataclass(frozen=True, slots=True)
class MpvAudioOutput:
    """mpv's `audio-device` and `jack-port` (empty: JACK's physical outputs)."""
    device: str = MPV_AUTOMATIC_DEVICE
    jack_port: str = ""


def mpv_audio_output(settings: OutputSettings, mpv_devices: list[dict]) -> MpvAudioOutput:
    """Where mpv (the original audio, before separating) sounds so it matches `settings`. `mpv_devices` is mpv's
    `audio-device-list` (name and description of each). mpv is not PortAudio, so the device is found by name: an ALSA
    output is the same ALSA device name, a JACK device is a JACK client whose ports mpv connects to, and any other
    device is mpv's entry with the same name or description; one mpv does not list plays on mpv's automatic
    choice."""
    if settings.host_api == SYSTEM_DEFAULT and settings.device == SYSTEM_DEFAULT:
        return MpvAudioOutput()
    output = MPV_OUTPUTS.get(settings.host_api, "")
    if output == "jack":
        client = EXTENDED_REGEX_SPECIAL.sub(r"\\\1", settings.device)
        return MpvAudioOutput(output, f"^{client}:" if settings.device != SYSTEM_DEFAULT else "")
    if output and settings.device == SYSTEM_DEFAULT:
        return MpvAudioOutput(output)
    if output == "alsa":
        return MpvAudioOutput(f"alsa/{settings.device}")
    return MpvAudioOutput(_find_mpv_device(settings.device, mpv_devices, output))


def _find_mpv_device(device: str, mpv_devices: list[dict], output: str) -> str:
    """mpv's device named like the PortAudio one (PulseAudio's sinks) or described like it (MME cuts names at 31
    characters, so a prefix counts), preferring the driver's own mpv output."""
    if device == SYSTEM_DEFAULT:
        return MPV_AUTOMATIC_DEVICE
    candidates = sorted(mpv_devices, key=lambda entry: not str(entry.get("name", "")).startswith(f"{output}/"))
    matchers = (lambda entry: str(entry.get("name", "")).endswith(f"/{device}"),
                lambda entry: str(entry.get("description", "")) == device,
                lambda entry: str(entry.get("description", "")).startswith(device))
    for is_match in matchers:
        for entry in candidates:
            if is_match(entry):
                return str(entry["name"])
    return MPV_AUTOMATIC_DEVICE
