"""Rendering a .mid to WAV: the only place that decides which piano it sounds with. First the open piano (Salamander
Grand Piano V3, SFZ, with sfizz_render) and, if it is not installed, a General MIDI soundfont with FluidSynth.
Used by the app (in the background, with QProcess) and by the fetch of a MIDI work (synchronous). Without Qt."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy
import soundfile

from zapada.audio.instrument_sounds import PIANO_SAMPLED_SOUND, sounds_dir
from zapada.errors import CodedError, tail_lines
from zapada.runtime import bundle, locations
from zapada.runtime.processes import hidden_window_options

PIANO_SFZ_ENV = "ZAPADA_PIANO_SFZ"
SFIZZ_PROGRAM = "sfizz_render.exe" if sys.platform == "win32" else "sfizz_render"
# GeneralUser GS, in the sounds folder, is the preferred General MIDI (docs/licenses.md); without it, the one an
# installed app brings and then the system ones.
GENERALUSER_SOUNDFONT = "gm/generaluser-gs/GeneralUser-GS.sf2"
SOUNDFONT_CANDIDATES = (
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
    Path("/usr/share/sounds/sf2/default-GM.sf2"),
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
)
SAMPLE_RATE = 44100
# Salamander's samples are at 48 kHz: rendering at that rate avoids resampling.
PIANO_SAMPLE_RATE = 48000
# A piano with the sustain pedal overlaps many notes with their resonance layers; the default cap (64) cuts them.
PIANO_POLYPHONY = 256
PIANO_RESAMPLING_QUALITY = 3
OUTPUT_GAIN = 0.7
PEAK_TARGET_DBFS = -1.0
PEAK_TARGET = 10 ** (PEAK_TARGET_DBFS / 20)


def find_piano_sfz(environ: dict[str, str] | None = None) -> Path | None:
    """The SFZ of the open piano: ZAPADA_PIANO_SFZ if set, otherwise the one in the sounds folder."""
    configured = (os.environ if environ is None else environ).get(PIANO_SFZ_ENV)
    candidate = Path(configured).expanduser() if configured else sounds_dir(environ) / PIANO_SAMPLED_SOUND
    return candidate if candidate.is_file() else None


def find_sfizz_render() -> str | None:
    found = shutil.which("sfizz_render")
    if found is not None:
        return found
    installed = locations.bin_dir() / SFIZZ_PROGRAM
    return str(installed) if installed.is_file() else None


def find_soundfont_file(environ: dict[str, str] | None = None) -> Path | None:
    """GeneralUser GS if it was installed, then the soundfont an installed app brings, then the system ones."""
    candidates = (sounds_dir(environ) / GENERALUSER_SOUNDFONT, *bundle.soundfont_candidates(environ),
                  *SOUNDFONT_CANDIDATES)
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def build_sfizz_command(sfizz_render: str, sfz: Path, midi: Path, output: Path,
                        sample_rate: int = PIANO_SAMPLE_RATE, polyphony: int = PIANO_POLYPHONY,
                        resampling_quality: int = PIANO_RESAMPLING_QUALITY) -> list[str]:
    return [
        sfizz_render, "--sfz", str(sfz), "--midi", str(midi), "--wav", str(output),
        "--samplerate", str(sample_rate), "--quality", str(resampling_quality), "--polyphony", str(polyphony),
    ]


def build_fluidsynth_command(fluidsynth: str, soundfont: Path, midi: Path, output: Path,
                             sample_rate: int = SAMPLE_RATE) -> list[str]:
    return [
        fluidsynth, "-ni", "-g", str(OUTPUT_GAIN), "-r", str(sample_rate), "-T", "wav",
        "-F", str(output), str(soundfont), str(midi),
    ]


def missing_fallback_reason() -> str | None:
    if shutil.which("fluidsynth") is None:
        return "fluidsynth-missing"
    if find_soundfont_file() is None:
        return "soundfont-missing"
    return None


def missing_renderer_reason() -> str | None:
    """The code of why a MIDI cannot be rendered on this machine; None if it can."""
    if find_sfizz_render() is not None and find_piano_sfz() is not None:
        return None
    return missing_fallback_reason()


def build_render_command(midi: Path, output: Path) -> list[str]:
    """The command that renders `midi` to `output`: the open piano with sfizz if installed, otherwise FluidSynth with
    a General MIDI soundfont. Raises CodedError with the reason if there is nothing to render with."""
    sfizz_render, sfz = find_sfizz_render(), find_piano_sfz()
    if sfizz_render is not None and sfz is not None:
        return build_sfizz_command(sfizz_render, sfz, midi, output)
    reason = missing_fallback_reason()
    fluidsynth, soundfont = shutil.which("fluidsynth"), find_soundfont_file()
    if reason is not None or fluidsynth is None or soundfont is None:
        raise CodedError(reason or "fluidsynth-missing")
    return build_fluidsynth_command(fluidsynth, soundfont, midi, output)


def is_sfizz_command(command: list[str]) -> bool:
    """Whether the renderer is sfizz (`sfizz_render`, or `sfizz_render.exe` on Windows) and not FluidSynth."""
    return Path(command[0]).stem == Path(SFIZZ_PROGRAM).stem


def failure_code(command: list[str]) -> str:
    return "sfizz-failed" if is_sfizz_command(command) else "fluidsynth-failed"


def run_renderer(command: list[str], output: Path, **params: str | int | float) -> None:
    """Runs a render command; raises CodedError (with `params` added) if it fails or writes nothing."""
    completed = subprocess.run(command, capture_output=True, text=True, check=False, **hidden_window_options())
    if completed.returncode != 0 or not output.is_file():
        raise CodedError(failure_code(command), tail_lines(completed.stdout + completed.stderr, 3),
                         exit_code=completed.returncode, **params)


def normalize_peak(wav: Path) -> None:
    """Scales the WAV so its peak lands on PEAK_TARGET_DBFS: the open piano and the soundfont come out at very
    different levels depending on the notes, and this way neither clips nor stays quiet."""
    samples, sample_rate = soundfile.read(wav, dtype="float32", always_2d=True)
    peak = float(numpy.max(numpy.abs(samples))) if samples.size else 0.0
    if peak <= 0.0:
        return
    subtype = soundfile.info(wav).subtype
    soundfile.write(wav, samples * (PEAK_TARGET / peak), sample_rate, subtype=subtype)


def render_midi_to_wav(midi: Path, output: Path) -> None:
    """Renders `midi` to `output` (WAV normalized to -1 dBFS); raises CodedError with the reason if it cannot."""
    run_renderer(build_render_command(midi, output), output)
    normalize_peak(output)
