"""A stand-in for sounddevice's device list (Settings > Audio): drivers and outputs without PortAudio."""


class FakeDefault:
    hostapi = 0


class FakeSoundLibrary:
    """What sounddevice reports on a Linux machine with PipeWire: ALSA first, then JACK; a mono output and a sound
    card's own ALSA output (one stream at a time) are left out."""

    default = FakeDefault()

    def __init__(self) -> None:
        self.apis = [{"name": "ALSA", "default_output_device": 2},
                     {"name": "JACK Audio Connection Kit", "default_output_device": 4}]
        self.devices = [
            {"name": "Microphone", "hostapi": 0, "max_output_channels": 0},
            {"name": "HDMI", "hostapi": 0, "max_output_channels": 8},
            {"name": "default", "hostapi": 0, "max_output_channels": 128},
            {"name": "Mono speaker", "hostapi": 1, "max_output_channels": 1},
            {"name": "system", "hostapi": 1, "max_output_channels": 6},
            {"name": "Broken output", "hostapi": 1, "max_output_channels": 2},
            {"name": "HDA Intel PCH: ALC892 Analog (hw:0,0)", "hostapi": 0, "max_output_channels": 2},
        ]

    def query_hostapis(self, index: int | None = None):
        return self.apis if index is None else self.apis[index]

    def query_devices(self):
        return self.devices
