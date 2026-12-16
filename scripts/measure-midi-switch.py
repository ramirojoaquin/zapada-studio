"""Measures how long a track takes to sound as MIDI after the switch (Original to MIDI, or a solo that plays a
percussion instrument as MIDI), with the real live voices host, libsfizz and the catalog's SFZ sounds, on a synthetic
band of `--seconds` of notes: piano, bass, guitar, flute, the whole drums and 3 percussion instruments
derived from them.

- on demand: every voice starts loading at the switch, all at once (how the app worked before preloading); the mix
  is heard changing when its first voice is ready, a soloed track when its own voice is.
- preloaded: the voices load while the work opens, LOADING_WORKERS at a time; the switch only gives the voice its gain,
  heard in the next audio block. Also the case of a switch before the preload ended: the wanted voice goes first.

It prints the seconds of each case and the memory the preloaded voices take (resident, in this process; the app's
voices process holds the same). Usage: PYTHONPATH=src python scripts/measure-midi-switch.py [--seconds 240]"""
from __future__ import annotations

import argparse
import time

import numpy as np

from zapada.audio import live_voices_host
from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.instrument_sounds import resolve_sound
from zapada.audio.live_piano import BLOCK_FRAMES
from zapada.audio.live_voices import VoiceSpec, build_voice_events, read_voice_notes
from zapada.audio.live_voices_host import VoicesHost, load_voice_synth, measure_voice_level
from zapada.audio.playback_clock import ClockState

BAND = {"piano": "piano", "bass": "bass-4-string", "guitar": "guitar", "flute": "flute", "drums": "drum-kit",
        "drums/congas": "drum-kit", "drums/cowbell": "drum-kit", "drums/shakers": "drum-kit"}
DRUM_PITCHES = {"drums": [36, 38, 42, 46, 49, 51, 60, 63, 56, 70], "drums/congas": [63, 64],
                "drums/cowbell": [56], "drums/shakers": [70]}
POLL_SECONDS = 0.005
PRELOAD_WORKERS = live_voices_host.LOADING_WORKERS


def resident_mb() -> float:
    with open("/proc/self/status", encoding="utf-8") as status:
        return next(int(line.split()[1]) / 1024 for line in status if line.startswith("VmRSS"))


def band_voices(seconds: float) -> dict[str, tuple[VoiceSpec, object]]:
    generator = np.random.default_rng(7)
    voices = {}
    for track, instrument in BAND.items():
        sound = resolve_sound(instrument)
        if sound.sfz is None:
            raise SystemExit(f"the SFZ of {instrument} is not installed")
        pitches = (generator.choice(DRUM_PITCHES[track], int(seconds * 6)) if track in DRUM_PITCHES
                   else generator.integers(48, 72, int(seconds * 5)))
        starts = np.sort(generator.uniform(0.0, seconds, len(pitches)))
        notes = [{"start": float(start), "end": float(start) + 0.25, "pitch": int(pitch), "velocity": 90}
                 for start, pitch in zip(starts, pitches, strict=True)]
        voices[track] = (VoiceSpec(sound), build_voice_events(read_voice_notes(notes, []), sound.sound, 0))
    return voices


def start_host(voices: dict, workers: int, wanted: tuple[str, ...] = ()) -> tuple[VoicesHost, float]:
    live_voices_host.LOADING_WORKERS = workers
    host = VoicesHost(load_voice_synth, lambda *_arguments: None, measure_voice_level)
    host.handle(("clock", ClockState(0.0, time.monotonic(), 1.0, True), 600.0))
    host.handle(("wanted", wanted))
    began = time.perf_counter()
    for track, (spec, events) in voices.items():
        host.handle(("voice", track, spec, events))
        host.handle(("events", track, events))
    return host, began


def wait_ready(host: VoicesHost, began: float, tracks) -> dict[str, float]:
    ready: dict[str, float] = {}
    while not set(tracks) <= set(ready):
        reply = host.report(0.0)
        if reply is None:
            time.sleep(POLL_SECONDS)
        elif reply[0] == "voice_ready":
            ready[reply[1]] = time.perf_counter() - began
        else:
            raise SystemExit(f"a voice failed: {reply}")
    return ready


def switch_seconds(host: VoicesHost, track: str) -> float:
    """From the gain order to the first block of the voice with sound: what the switch costs once it is loaded, plus
    the block that is already on its way to the output."""
    output = np.zeros((BLOCK_FRAMES, 2), dtype=np.float32)
    began = time.perf_counter()
    host.handle(("levels", track, 1.0, 0.0))
    while True:
        host.engine.render(output, time.monotonic())
        if np.any(output):
            return time.perf_counter() - began + BLOCK_FRAMES / SAMPLE_RATE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=240.0, help="length of the parts, in seconds")
    options = parser.parse_args()
    voices = band_voices(options.seconds)
    tracks = tuple(voices)

    host, began = start_host(voices, workers=len(voices))
    on_demand = wait_ready(host, began, tracks)
    host.close()
    print(f"On demand, all at once: the mix changes after {min(on_demand.values()):.1f} s; each track as a solo:")
    for track, seconds in sorted(on_demand.items(), key=lambda pair: pair[1]):
        print(f"  {track}: {seconds:.1f} s")

    before = resident_mb()
    host, began = start_host(voices, workers=PRELOAD_WORKERS)
    preloaded = wait_ready(host, began, tracks)
    loaded = resident_mb()
    print(f"Preloaded ({PRELOAD_WORKERS} at a time): every voice ready "
          f"{max(preloaded.values()):.1f} s after the work opens, +{loaded - before:.0f} MB resident")
    for track in tracks:
        print(f"  switch of {track}: {switch_seconds(host, track) * 1000:.1f} ms")
    host.close()

    for track in ("piano", "drums/congas"):
        host, began = start_host(voices, workers=PRELOAD_WORKERS, wanted=(track,))
        first = wait_ready(host, began, (track,))
        host.close()
        print(f"Switch of {track} before the preload ended (it goes first): {first[track]:.1f} s")


if __name__ == "__main__":
    main()
