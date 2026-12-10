"""Render de un .mid a WAV: el único lugar que decide con qué piano suena. Primero el piano abierto (Salamander Grand
Piano V3, SFZ, con sfizz_render) y, si no está instalado, un soundfont General MIDI del sistema con FluidSynth.
Lo usan la app (en segundo plano, con QProcess) y el fetch de una obra MIDI (sincrónico). Sin Qt."""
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

PIANO_SFZ_ENV = "ZAPADA_PIANO_SFZ"
SFIZZ_PROGRAM = "sfizz_render.exe" if sys.platform == "win32" else "sfizz_render"
# GeneralUser GS, en la carpeta de sonidos, es el General MIDI preferido (docs/licencias.md); si no está instalado se
# usan los del sistema.
GENERALUSER_SOUNDFONT = "gm/generaluser-gs/GeneralUser-GS.sf2"
SOUNDFONT_CANDIDATES = (
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
    Path("/usr/share/sounds/sf2/default-GM.sf2"),
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
)
SAMPLE_RATE = 44100
# Las muestras de Salamander están a 48 kHz: se renderiza a esa tasa para no remuestrear.
PIANO_SAMPLE_RATE = 48000
# Un piano con pedal sostenido superpone muchas notas con sus capas de resonancia; el tope por defecto (64) las corta.
PIANO_POLYPHONY = 256
PIANO_RESAMPLING_QUALITY = 3
OUTPUT_GAIN = 0.7
PEAK_TARGET_DBFS = -1.0
PEAK_TARGET = 10 ** (PEAK_TARGET_DBFS / 20)


def find_piano_sfz(environ: dict[str, str] | None = None) -> Path | None:
    """El SFZ del piano abierto: el de ZAPADA_PIANO_SFZ si está definida, si no el de la carpeta de sonidos."""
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
    """Código de por qué no se puede renderizar un MIDI en esta máquina; None si se puede."""
    if find_sfizz_render() is not None and find_piano_sfz() is not None:
        return None
    return missing_fallback_reason()


def build_render_command(midi: Path, output: Path) -> list[str]:
    """Comando que renderiza `midi` a `output`: el piano abierto con sfizz si está instalado, si no FluidSynth con el
    soundfont del sistema. Lanza CodedError con el motivo si no hay con qué."""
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
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0 or not output.is_file():
        raise CodedError(failure_code(command), tail_lines(completed.stdout + completed.stderr, 3),
                         exit_code=completed.returncode, **params)


def normalize_peak(wav: Path) -> None:
    """Escala el WAV para que su pico quede en PEAK_TARGET_DBFS: el piano abierto y el soundfont salen con niveles
    muy distintos según las notas, y así ninguno recorta ni queda bajo."""
    samples, sample_rate = soundfile.read(wav, dtype="float32", always_2d=True)
    peak = float(numpy.max(numpy.abs(samples))) if samples.size else 0.0
    if peak <= 0.0:
        return
    subtype = soundfile.info(wav).subtype
    soundfile.write(wav, samples * (PEAK_TARGET / peak), sample_rate, subtype=subtype)


def render_midi_to_wav(midi: Path, output: Path) -> None:
    """Renderiza `midi` a `output` (WAV normalizado a -1 dBFS); lanza CodedError con el motivo si no se puede."""
    run_renderer(build_render_command(midi, output), output)
    normalize_peak(output)
