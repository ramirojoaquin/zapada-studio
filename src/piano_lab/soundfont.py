"""Render de un .mid a WAV con FluidSynth y un soundfont General MIDI: lo usan la app (en segundo plano, con QProcess)
y el fetch de una obra MIDI (sincrónico). Sin Qt."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

SOUNDFONT_CANDIDATES = (
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
    Path("/usr/share/sounds/sf2/default-GM.sf2"),
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
)
SAMPLE_RATE = 44100
OUTPUT_GAIN = 0.7


def find_soundfont_file() -> Path | None:
    return next((candidate for candidate in SOUNDFONT_CANDIDATES if candidate.is_file()), None)


def build_fluidsynth_command(fluidsynth: str, soundfont: Path, midi: Path, output: Path) -> list[str]:
    return [
        fluidsynth, "-ni", "-g", str(OUTPUT_GAIN), "-r", str(SAMPLE_RATE), "-T", "wav",
        "-F", str(output), str(soundfont), str(midi),
    ]


def missing_renderer_reason() -> str | None:
    """Por qué no se puede renderizar un MIDI en esta máquina (en español, para el CLI); None si se puede."""
    if shutil.which("fluidsynth") is None:
        return "fluidsynth no está instalado (sudo apt-get install fluidsynth)"
    if find_soundfont_file() is None:
        return "falta un soundfont General MIDI (sudo apt-get install fluid-soundfont-gm)"
    return None


def render_midi_to_wav(midi: Path, output: Path) -> None:
    """Renderiza `midi` a `output` (WAV 44100); lanza RuntimeError con el motivo si no se puede."""
    reason = missing_renderer_reason()
    soundfont = find_soundfont_file()
    fluidsynth = shutil.which("fluidsynth")
    if reason is not None or soundfont is None or fluidsynth is None:
        raise RuntimeError(reason or "falta fluidsynth")
    command = build_fluidsynth_command(fluidsynth, soundfont, midi, output)
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0 or not output.is_file():
        tail = "\n".join((completed.stdout + completed.stderr).strip().splitlines()[-3:])
        raise RuntimeError(f"fluidsynth falló (código {completed.returncode}): {tail}")
