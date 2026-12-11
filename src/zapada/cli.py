"""The single entry point of Zapada Studio: `zapada-studio <command> [args]` (or `python -m zapada <command>`).

Each command is a pipeline step and its name is the id the app and the documentation use. Those that run in the app's
environment (fetch, analyze, ...) run their module like `python -m zapada.<module>`; those that run in an engine's
environment (separation, lyrics, Transkun, OMR) launch it with the interpreter of zapada.runtime.engines's table.
"""
from __future__ import annotations

import argparse
import os
import runpy
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from zapada.runtime import addons, engine_environment, engine_setup, engines, installers

DESCRIPTION = "zapada-studio: sacar temas de oído desde videos, audios, MIDI y partituras"
# Every PyTorch engine on the GPU reserves memory in expandable segments: less fragmentation and fewer out of memory
# failures when sharing the card (what torch's own error suggests). A value from the environment wins.
CUDA_ALLOCATOR_VARIABLE = "PYTORCH_CUDA_ALLOC_CONF"
CUDA_ALLOCATOR_DEFAULT = "expandable_segments:True"
# On Apple (mps) an operation the GPU does not implement falls back to the CPU instead of failing.
MPS_FALLBACK_VARIABLE = "PYTORCH_ENABLE_MPS_FALLBACK"
HELP_WORDS = ("-h", "--help", "help")
EXIT_USAGE = 1

Runner = Callable[[Sequence[str]], int]


@dataclass(frozen=True)
class Command:
    """A command: how it is written (for the help), what it does and what runs it with its arguments."""

    usage: str
    summary: str
    run: Runner


def exit_code_of(exit_request: SystemExit) -> int:
    code = exit_request.code
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    print(code, file=sys.stderr)
    return EXIT_USAGE


def run_module(module: str, arguments: Sequence[str]) -> int:
    """Runs a zapada module as the main program (like `python -m <module>`) and returns its exit code."""
    previous_arguments = sys.argv
    sys.argv = [module, *arguments]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exit_request:
        return exit_code_of(exit_request)
    finally:
        sys.argv = previous_arguments
    return 0


def module_command(usage: str, summary: str, module: str) -> Command:
    return Command(usage, summary, partial(run_module, module))


COMMANDS: dict[str, Command] = {
    "fetch": module_command("fetch <url|archivo> <carpeta-obra> [--title T]",
                            "Baja el video, arma proxy all-intra y audio.wav", "zapada.works.fetch"),
    "app": module_command("app", "Abre la app de escritorio (biblioteca, reproductor, piano roll)", "zapada.app"),
    "transcribe-audio": Command("transcribe-audio <carpeta-obra>", "Audio a MIDI (Transkun, GPU)",
                                engines.run_transkun),
    "transcribe-piano-stem": Command("transcribe-piano-stem <carpeta-obra>",
                                     "Transkun sobre la pista de piano separada (GPU)",
                                     engines.run_transkun_piano_stem),
    "detect-mode": module_command("detect-mode <carpeta-obra>",
                                  "Detecta el modo (piano solo, banda u orquesta) y lo guarda en work.json",
                                  "zapada.works.detect_mode"),
    "separate-stems": Command("separate-stems <carpeta-obra>",
                              "Separa los instrumentos en Transcription/stems (GPU)",
                              partial(engines.run_separation, "separate-stems")),
    "curate-stems": Command("curate-stems <carpeta-obra>",
                            "Cura las 6 pistas separadas y distingue batería de percusión (CPU)",
                            partial(engines.run_separation, "curate-stems")),
    "separate-vocals": Command("separate-vocals <carpeta-obra>", "Separa la voz en voz principal y coros (GPU)",
                               partial(engines.run_separation, "separate-vocals")),
    "separate-drums": Command("separate-drums <carpeta-obra>", "Separa la batería en sus 6 piezas (GPU)",
                              partial(engines.run_separation, "separate-drums")),
    "lyrics": Command("lyrics <carpeta-obra> [--provided | --realign-verse <n>] [--replace-edited]",
                      "Letra de la voz principal con Whisper (GPU): versos, palabras y sílabas",
                      engines.run_lyrics),
    "separate-others": Command("separate-others <carpeta-obra>", 'Mega de 53 cabezas sobre "otros" y curación (GPU)',
                               partial(engines.run_separation, "separate-others")),
    "analyze": module_command("analyze <carpeta-obra>", "Espectrograma CQT para la app", "zapada.audio.analyze"),
    "analyze-track": module_command("analyze-track <carpeta-obra> --track <pista> [--force]",
                                    "Espectrograma CQT de una pista separada, a pedido (analysis/tracks/<pista>)",
                                    "zapada.audio.analyze_track"),
    "chords": module_command("chords <carpeta-obra>",
                             "Acordes del audio (NNLS Chroma y Chordino portados a NumPy) en analysis/chords.json",
                             "zapada.chords.analyze"),
    "structure": module_command("structure <carpeta-obra> [--replace-edited]",
                                "Secciones de la canción (novedad sobre la autosimilitud por compás) en "
                                "analysis/structure.json",
                                "zapada.structure.analyze"),
    "import-score": Command("import-score <archivo> <carpeta-salida>",
                            "Partitura (PDF, imagen o notación digital) a MusicXML y MIDI", engines.run_import_score),
    "set-tempo": module_command("set-tempo <carpeta-obra> <negras-por-minuto>",
                                "Cambia el tempo de una obra de partitura y vuelve a renderizar su audio",
                                "zapada.score.set_tempo"),
    "score": Command("score <carpeta-obra> [fuente]", "MIDI a MusicXML y PDF (borrador)", engines.run_score),
    "mix-proxy": module_command("mix-proxy <carpeta-obra> --output <archivo> ...",
                                "Renderiza la mezcla de pistas actual a un proxy (Optimizar)",
                                "zapada.audio.mix_proxy"),
    "transcribe-track": module_command(
        "transcribe-track <carpeta-obra> --track <pista> --instrument <id> [--engine <motor>]",
        "Notas de una pista separada según su instrumento", "zapada.transcription.track_transcription"),
    "transcribe-tracks": module_command("transcribe-tracks <carpeta-obra> [--redo]",
                                        "Notas de todas las pistas separadas, después de toda la separación",
                                        "zapada.transcription.tracks_transcription"),
    "export-video": module_command("export-video <carpeta-obra> --output <archivo.mp4> ...",
                                   "Video MP4 de los visores con la mezcla actual (docs/formats.md)",
                                   "zapada.app.export.video_export"),
    "export-audio": module_command(
        "export-audio <carpeta-obra> --output-dir <carpeta> --name <nombre> [--format wav|flac|mp3] [--mix] "
        "[--track <pista> ...]", "Audio de la mezcla actual y de pistas separadas en WAV 24 bits, FLAC o MP3 "
        "(docs/formats.md)", "zapada.works.audio_export"),
    "clean-audio": module_command(
        "clean-audio <carpeta-obra> [--no-hum] [--no-noise] [--no-clicks] [--mains 50|60] [--amount 0-1]",
        "Limpia el audio original sin IA (zumbido de red, ruido y clics) en un archivo aparte (docs/formats.md)",
        "zapada.works.clean_audio"),
    "export-work": module_command(
        "export-work <carpeta-obra> --format midi|daw|package --output <archivo> [--no-audio]",
        "MIDI de todas las partes, DAWproject o paquete .zapada de la obra",
        "zapada.works.export_job"),
    "render-parts": module_command("render-parts <carpeta-obra> [--part <pista>]",
                                   "Audio MIDI de cada parte con el sonido de su instrumento (caché en midi/renders)",
                                   "zapada.audio.part_audio"),
    "install-piano-sound": Command("install-piano-sound",
                                   "Instala el piano abierto (Salamander) y compila sfizz (Linux y macOS)",
                                   installers.run_install_piano_sound),
    "install-tessdata": Command("install-tessdata", "Instala el modelo de texto completo de Audiveris (tessdata)",
                                installers.run_install_tessdata),
    "install-desktop": Command("install-desktop", "Instala el lanzador en el menú de aplicaciones (solo Linux)",
                               installers.run_install_desktop),
    "install-addon": Command("install-addon <audiveris|musescore>",
                             "Installs Audiveris (with its tessdata) or MuseScore 4 in the data folder",
                             addons.run_install_addon),
    "install-engines": Command("install-engines [--variant auto|cpu|cuda|cuda13|rocm|xpu|mps] [--plan]",
                               "Downloads and installs the AI engine of the installed app (first start)",
                               engine_setup.run_install_engines),
    "check-engines": Command("check-engines [--variant V]",
                             "Checks that PyTorch computes on the device and every engine imports",
                             engine_setup.run_check_engines),
    "self-test": module_command("self-test [--show-first-start]",
                                "Checks an installed app without a window: Qt, libmpv, Rubber Band, sfizz, PortAudio, "
                                "FFmpeg and FluidSynth", "zapada.app.self_test"),
    "update-translations": Command("update-translations",
                                   "Extracts the interface texts to a .ts per language and compiles the finished "
                                   "ones (development)",
                                   installers.run_update_translations),
}


def usage_text() -> str:
    """The list of commands with their usage and summary, in columns."""
    width = max(len(command.usage) for command in COMMANDS.values())
    return "\n".join(f"  {command.usage.ljust(width)}  {command.summary}" for command in COMMANDS.values())


def build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog="zapada-studio", usage="zapada-studio <comando> [argumentos]   (zapada-studio <comando> -h: su ayuda)",
        description=f"{DESCRIPTION}\n\n{usage_text()}", formatter_class=argparse.RawDescriptionHelpFormatter)


def main(arguments: Sequence[str] | None = None) -> int:
    received = list(sys.argv[1:] if arguments is None else arguments)
    parser = build_parser()
    if not received:
        parser.print_help()
        return EXIT_USAGE
    if received[0] in HELP_WORDS:
        parser.print_help()
        return 0
    if received[0] not in COMMANDS:
        print(f"Comando desconocido: {received[0]}", file=sys.stderr)
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    engine_environment.activate()
    os.environ.setdefault(CUDA_ALLOCATOR_VARIABLE, CUDA_ALLOCATOR_DEFAULT)
    os.environ.setdefault(MPS_FALLBACK_VARIABLE, "1")
    return COMMANDS[received[0]].run(received[1:])
