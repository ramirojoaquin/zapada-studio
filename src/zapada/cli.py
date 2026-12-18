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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from zapada.runtime import (
    addons,
    data_folders,
    device,
    engine_environment,
    engine_setup,
    engines,
    installers,
    processes,
    sound_downloads,
)

DESCRIPTION = "zapada-studio: learn songs by ear from videos, audio, MIDI and scores"
# Every PyTorch engine on the GPU reserves memory in expandable segments: less fragmentation and fewer out of memory
# failures when sharing the card (what torch's own error suggests). A value from the environment wins.
CUDA_ALLOCATOR_VARIABLE = "PYTORCH_CUDA_ALLOC_CONF"
CUDA_ALLOCATOR_DEFAULT = "expandable_segments:True"
# On Apple (mps) an operation the GPU does not implement falls back to the CPU instead of failing.
MPS_FALLBACK_VARIABLE = "PYTORCH_ENABLE_MPS_FALLBACK"
# NumPy asks the kernel for huge pages for every large array (madvise); on a machine whose memory is fragmented each of
# those allocations can stall while the kernel compacts memory. The note transcription allocates many of them per part
# (audio, spectrogram, masks), so it runs without that request (measured in docs/app.md, "Transcription per track"). A
# value from the environment wins.
NUMPY_HUGEPAGE_VARIABLE = "NUMPY_MADVISE_HUGEPAGE"
SMALL_PAGE_COMMANDS = ("transcribe-track", "transcribe-tracks")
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


MIX_OPTIONS = ("[--speed S] [--pitch N] [--coupled] [--gain <track>=<gain> ...] [--pan <track>=<pan> ...] "
               "[--eq <track>=<json> ...]")
EXPORT_MIX_OPTIONS = "[--fine F] [--original-audio] " + MIX_OPTIONS
# A usage longer than this puts its summary on the next line in the help.
LONG_USAGE = 60

COMMANDS: dict[str, Command] = {
    "fetch": module_command("fetch <url|file> <work-folder> [--title T] [--force] [--audio-only] [--no-lyrics] "
                            "[--others-on-demand]",
                            "Downloads the video and builds the all-intra proxy and audio.wav", "zapada.works.fetch"),
    "app": module_command("app", "Opens the desktop app (library, player, piano roll)", "zapada.app"),
    "transcribe-piano-stem": Command("transcribe-piano-stem <work-folder> [--audio stem|mix]",
                                     "Transkun on the separated piano track, or on the mix of a solo piano (GPU)",
                                     engines.run_transkun_piano_stem),
    "separate-stems": Command("separate-stems <work-folder>",
                              "Separates the instruments into Transcription/stems (GPU)",
                              partial(engines.run_separation, "separate-stems")),
    "curate-stems": Command("curate-stems <work-folder>",
                            "Curates the 6 separated tracks and tells a drum kit from percussion (CPU)",
                            partial(engines.run_separation, "curate-stems")),
    "separate-vocals": Command("separate-vocals <work-folder>", "Splits the vocals into lead and backing vocals (GPU)",
                               partial(engines.run_separation, "separate-vocals")),
    "separate-drums": Command("separate-drums <work-folder>",
                              "Splits the drums into their 6 pieces, or percussion into its instruments (GPU)",
                              partial(engines.run_separation, "separate-drums")),
    "lyrics": Command("lyrics <work-folder> [--provided | --realign-verse <n> ...] [--replace-edited]",
                      "Lyrics of the lead vocals with Whisper (GPU): verses, words and syllables",
                      engines.run_lyrics),
    "separate-others": Command("separate-others <work-folder>", '53 head Mega on "other" and curation (GPU)',
                               partial(engines.run_separation, "separate-others")),
    "analyze": module_command("analyze <work-folder>", "CQT spectrogram for the app", "zapada.audio.analyze"),
    "analyze-track": module_command("analyze-track <work-folder> --track <track> [--force]",
                                    "CQT spectrogram of one separated track (analysis/tracks/<track>)",
                                    "zapada.audio.analyze_track"),
    "analyze-tracks": module_command("analyze-tracks <work-folder> [--force] [--workers <n>]",
                                     "CQT spectrograms of all the separated tracks, in parallel "
                                     "(analysis/tracks/<track>)",
                                     "zapada.audio.analyze_tracks"),
    "chords": module_command("chords <work-folder>",
                             "Chords at 2 levels, general and expanded, from the audio (NNLS Chroma ported to NumPy) "
                             "and the notes of the accompaniment and the bass, in analysis/chords.json",
                             "zapada.chords.analyze"),
    "structure": module_command("structure <work-folder> [--replace-edited]",
                                "Sections of the song (novelty on the self-similarity per bar) in "
                                "analysis/structure.json",
                                "zapada.structure.analyze"),
    "beats": Command("beats <work-folder>",
                     "Beats and downbeats of the audio (Beat This, GPU) in analysis/beats.json",
                     engines.run_beats),
    "import-score": Command("import-score <file> <output-folder>",
                            "Score (PDF, image or digital notation) to MusicXML and MIDI", engines.run_import_score),
    "set-tempo": module_command("set-tempo <work-folder> <quarter-notes-per-minute>",
                                "Changes the tempo of a score work and renders its audio again",
                                "zapada.score.set_tempo"),
    "score": Command("score <work-folder> [source]", "MIDI to MusicXML and PDF (draft)", engines.run_score),
    "mix-proxy": module_command(f"mix-proxy <work-folder> --output <file> {MIX_OPTIONS}",
                                "Renders the current track mix to a proxy (Optimize)", "zapada.audio.mix_proxy"),
    "transcribe-track": module_command(
        "transcribe-track <work-folder> --track <track> --instrument <id> [--engine <engine>] "
        "[--instrument-choice user|suggested]",
        "Notes of a separated track for its instrument", "zapada.transcription.track_transcription"),
    "transcribe-tracks": module_command("transcribe-tracks <work-folder> [--redo]",
                                        "Notes of every separated track, after the whole separation",
                                        "zapada.transcription.tracks_transcription"),
    "export-video": module_command(
        "export-video <work-folder> --output <file.mp4> [--orientation O] [--fps N] [--viewer <viewer[:part]> ...] "
        "[--layout overlay|viewers|video] [--overlay-position P] [--overlay-size S] [--no-watermark] "
        "[--split-sizes <a,b>] [--piano-sizes <a,b>] [--roll-mode M] [--lookahead S] [--source S] "
        "[--compare C] [--tablature-instrument I] [--play-along-track T] [--start S] [--end S] "
        f"{EXPORT_MIX_OPTIONS} [--format h264|av1] [--encoder E] [--workers N] [--language L] [--palette P] "
        "[--high-contrast] "
        "[--karaoke <name>=<value> ...]",
        "MP4 video of the viewers with the current mix; --palette picks a color-blind safe palette and --high-contrast "
        "draws thicker outlines (docs/formats.md)", "zapada.app.export.video_export"),
    "export-audio": module_command(
        "export-audio <work-folder> --output-dir <folder> --name <name> [--format wav|flac|mp3] [--mix] "
        f"[--track <track> ...] [--track-name <track>=<name> ...] [--start S] [--end S] {EXPORT_MIX_OPTIONS}",
        "Audio of the current mix and of separated tracks in 24-bit WAV, FLAC or MP3 (docs/formats.md)",
        "zapada.works.audio_export"),
    "export-work": module_command(
        "export-work <work-folder> --format midi|package --output <file> [--no-audio] "
        "[--track <track> ...] [--part-name <track>=<name> ...]",
        "MIDI of every part or .zapada package of the work",
        "zapada.works.export_job"),
    "export-score": Command(
        "export-score <work-folder> --output-dir <folder> --name <name> [--format pdf|musicxml|mxl|midi ...] "
        "[--track <track> ...] [--no-full-score] [--part-files] [--parts-container folder|zip|flat|single] "
        "[--part-name <track>=<name> ...] [--target <track>=<instrument> ...] [--tablature <track> ...] "
        "[--paper a4|letter] [--label <key>=<text> ...]",
        "The full score of the chosen parts and/or one score per part, as PDF, MusicXML 3.0, .mxl and/or MIDI "
        "(docs/formats.md)",
        engines.run_export_score),
    "sing-lyrics": module_command("sing-lyrics <work-folder>",
                                  "The lyrics sung by the CHiAKi voice over the lead vocals notes (CPU, "
                                  "singing/lead_vocals.flac)",
                                  "zapada.singing.sing_lyrics"),
    "render-parts": module_command("render-parts <work-folder> [--part <track>]",
                                   "MIDI audio of each part with the sound of its instrument (cached in midi/renders)",
                                   "zapada.audio.part_audio"),
    "install-piano-sound": Command("install-piano-sound",
                                   "Installs the open piano (Salamander) and builds sfizz (Linux and macOS)",
                                   installers.run_install_piano_sound),
    "install-sounds": Command("install-sounds [woodwinds|brass|strings|keys-and-mallets|drums|guitar|bass|double-bass"
                              "|synth]",
                              "Downloads the instrument sound libraries (all of them without arguments)",
                              sound_downloads.run_install_sounds),
    "install-tessdata": Command("install-tessdata", "Installs the full text model of Audiveris (tessdata)",
                                installers.run_install_tessdata),
    "install-desktop": Command("install-desktop", "Installs the launcher in the applications menu (Linux only)",
                               installers.run_install_desktop),
    "install-addon": Command("install-addon <audiveris|musescore|openutau> [--accept-terms]",
                             "Installs Audiveris (with its tessdata), MuseScore 4 or OpenUtau-Chiaki with the CHiAKi "
                             "voice (its terms accepted) in the data folder",
                             addons.run_install_addon),
    "configure-paths": Command("configure-paths [--library FOLDER] [--cache FOLDER]",
                               "Saves the library and temporary files folders chosen in the Windows installer",
                               data_folders.run_configure_paths),
    "install-engines": Command("install-engines [--variant auto|cpu|cuda|cuda13|rocm|xpu|mps] [--plan] "
                               "[--languages L] [--sounds P] [--top-up]",
                               "Downloads and installs the AI engine of the installed app (first start)",
                               engine_setup.run_install_engines),
    "check-engines": Command("check-engines [--variant V]",
                             "Checks that PyTorch computes on the device and every engine imports",
                             engine_setup.run_check_engines),
    "self-test": module_command("self-test [--show-first-start] [--unpack-sample <installer>]",
                                "Checks an installed app without a window: Qt, libmpv, Signalsmith Stretch, sfizz, "
                                "PortAudio, FFmpeg, uv, Deno with yt-dlp, FluidSynth, the steps, the engines and the "
                                "add-on unpackers", "zapada.app.self_test"),
    "build-stretch": Command("build-stretch", "Builds the pitch and tempo library from native/stretch (development)",
                             installers.run_build_stretch),
    "update-translations": Command("update-translations",
                                   "Extracts the interface texts to a .ts per language and compiles the finished "
                                   "ones (development)",
                                   installers.run_update_translations),
}


def usage_text() -> str:
    """The list of commands with their usage and summary, in columns."""
    width = max(len(command.usage) for command in COMMANDS.values() if len(command.usage) <= LONG_USAGE)
    lines = []
    for command in COMMANDS.values():
        if len(command.usage) <= LONG_USAGE:
            lines.append(f"  {command.usage.ljust(width)}  {command.summary}")
        else:
            lines.append(f"  {command.usage}\n  {' ' * width}  {command.summary}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog="zapada-studio", usage="zapada-studio <command> [arguments]   (zapada-studio <command> -h: its help)",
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
        print(f"Unknown command: {received[0]}", file=sys.stderr)
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    processes.disable_error_dialogs()
    processes.cancel_when_stdin_closes_from_environment()
    processes.exit_with_parent_from_environment()
    device.lower_priority_from_environment()
    engine_environment.activate()
    os.environ.setdefault(CUDA_ALLOCATOR_VARIABLE, CUDA_ALLOCATOR_DEFAULT)
    os.environ.setdefault(MPS_FALLBACK_VARIABLE, "1")
    if received[0] in SMALL_PAGE_COMMANDS:
        os.environ.setdefault(NUMPY_HUGEPAGE_VARIABLE, "0")
    return run_command(received[0], received[1:])


def run_command(name: str, arguments: Sequence[str]) -> int:
    """Runs a command and, if it was a versioned step of a work that finished well, records the version it ran
    (zapada.works.step_versions)."""
    started_at = time.time()
    exit_code = COMMANDS[name].run(arguments)
    if exit_code == 0 and arguments:
        # Imported here: the steps' graph loads the separation modules, and most commands do not need it.
        from zapada.works.step_versions import STEP_VERSIONS, record_step_run
        if name in STEP_VERSIONS:
            record_step_run(Path(arguments[0]), name, started_at)
    return exit_code
