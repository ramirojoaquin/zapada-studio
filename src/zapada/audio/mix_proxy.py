"""Optimize proxy: the mix of the current configuration (track gains, speed, transposition and mode)
rendered to a file, so playing it costs what reading a file costs. Without Qt.

The file lives in the proxies folder (`zapada.works.work.mix_proxy_path`), with the work's id and a configuration key
in the name: `<id>-mix-<key>.flac`. The key changes with anything that changes the sound (and with the tracks'
manifest), so a proxy never sounds with another configuration. The render uses the same pipeline as the live mix (the
same stretcher and the same settings) from the start of the work; the result lasts the work's length divided by the
speed.

Usage (the app enqueues it as a CPU job): python -m zapada.audio.mix_proxy <work-folder> --output <file>
--speed 0.8 --pitch 0 [--coupled] --gain vocals=1.0 --gain bass=0.5 ... [--pan vocals=-0.3 ...]
[--eq bass=<json> ...]"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from zapada.audio.equalizer import EqChain, chain_from_text, chain_to_text
from zapada.audio.limiter import PeakLimiter
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.mix_state import PART_TERM_SUFFIX, SUNG_TERM_SUFFIX, part_term
from zapada.audio.track_mix import open_sources
from zapada.audio.track_tree import shown_sections
from zapada.errors import CodedError, ErrorInfo
from zapada.files import atomic_destination
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.separation.curated_tracks import CuratedTracks, read_current_curated_tracks
from zapada.separation.grouping import read_grouping_settings
from zapada.separation.stems import OTHERS_STEM, StemsManifest, read_manifest
from zapada.transcription.section_split import line_files, section_of
from zapada.transcription.track_notes import read_current_tracks_manifest
from zapada.works.pipeline import MIX_PROXY_STAGE
from zapada.works.work import WorkPaths, resolve_work_path

logger = logging.getLogger(__name__)

RENDER_STEP = "render-mix"
RENDER_BLOCK_FRAMES = 16384
PROXY_SUBTYPE = "PCM_24"
KEY_LENGTH = 12
GAIN_DIGITS = 4


def proxy_key(gains: dict[str, float], speed: float, pitch_semitones: float, is_coupled: bool,
              manifest_stamp: int, pans: dict[str, float] | None = None,
              eqs: dict[str, EqChain] | None = None, sounds: dict[str, str] | None = None) -> str:
    """Configuration key: gains (rounded), pans (only those not at center, so the keys of mixes without pan do not
    change), equalizers (only those that are not flat), the sound chosen for each track that plays its MIDI (only
    those that were changed), speed, transposition (fine tuning included), mode and the manifest's date."""
    payload = {"gains": {name: round(gain, GAIN_DIGITS) for name, gain in sorted(gains.items())},
               "speed": round(speed, 6), "pitch": round(float(pitch_semitones), 4), "coupled": is_coupled,
               "stems": manifest_stamp}
    off_center = {name: round(pan, GAIN_DIGITS) for name, pan in sorted((pans or {}).items()) if pan != 0.0}
    if off_center:
        payload["pans"] = off_center
    if sounds:
        payload["sounds"] = dict(sorted(sounds.items()))
    if eqs:
        payload["eqs"] = {name: chain_to_text(chain) for name, chain in sorted(eqs.items()) if chain}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:KEY_LENGTH]


def build_arguments(work_root: Path, output: Path, speed: float, pitch_semitones: float, is_coupled: bool,
                    gains: dict[str, float], pans: dict[str, float] | None = None,
                    eqs: dict[str, EqChain] | None = None) -> list[str]:
    """CLI arguments to enqueue the render."""
    return [MIX_PROXY_STAGE, str(work_root), "--output", str(output),
            *mix_arguments(speed, repr(float(pitch_semitones)), is_coupled, gains, pans, eqs)]


def mix_arguments(speed: float, pitch: str, is_coupled: bool, gains: dict[str, float] | None,
                  pans: dict[str, float] | None, eqs: dict[str, EqChain] | None, *, fine_semitones: float | None = None,
                  is_original_audio: bool = False) -> list[str]:
    """The mix options shared by the proxy and the exports (`add_mix_options` reads them back): speed, pitch as the
    command line writes it, fine tuning and the original audio (exports only), and the gain, pan (only the off-center
    ones) and equalizer of each track."""
    arguments = ["--speed", repr(float(speed)), "--pitch", pitch]
    if fine_semitones is not None:
        arguments += ["--fine", repr(float(fine_semitones))]
    if is_coupled:
        arguments.append("--coupled")
    if is_original_audio:
        arguments.append("--original-audio")
    for name, gain in sorted((gains or {}).items()):
        arguments += ["--gain", f"{name}={gain!r}"]
    for name, pan in sorted((pans or {}).items()):
        if pan != 0.0:
            arguments += ["--pan", f"{name}={pan!r}"]
    return arguments + eq_arguments(eqs)


def add_mix_options(parser: argparse.ArgumentParser, *, is_export: bool) -> None:
    """Declares the options `mix_arguments` writes. An export takes the pitch in whole semitones plus `--fine`, and
    `--original-audio`; the proxy takes the whole pitch as one number."""
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--pitch", type=int if is_export else float, default=0)
    if is_export:
        parser.add_argument("--fine", type=float, default=0.0)
        parser.add_argument("--original-audio", action="store_true")
    parser.add_argument("--coupled", action="store_true")
    parser.add_argument("--gain", type=parse_gain, action="append")
    parser.add_argument("--pan", type=parse_gain, action="append")
    parser.add_argument("--eq", type=parse_eq, action="append")


def eq_arguments(eqs: dict[str, EqChain] | None) -> list[str]:
    """The `--eq track=<json>` of each track with an equalizer (the proxy and the export use them)."""
    arguments: list[str] = []
    for name, chain in sorted((eqs or {}).items()):
        if chain:
            arguments += ["--eq", f"{name}={chain_to_text(chain)}"]
    return arguments


def mix_source_paths(paths: WorkPaths, manifest: StemsManifest, curated: CuratedTracks | None,
                     line_files: dict[str, str] | None = None) -> dict[str, str]:
    """File of each source of the mix: the manifest's tracks that are on disk and, if the work has an Others curation,
    its units and heads folded in (those that sound by difference, docs/formats.md), and the lines of each section
    (`line_files`, from section_split.line_files) whose section is there. The live mix and the proxy render use it."""
    files = {stem.name: paths.stems_dir / stem.file for stem in manifest.stems}
    files = {name: path for name, path in files.items() if path.is_file()}
    if curated is not None and OTHERS_STEM in files:
        files.update({name: paths.stems_dir / file for name, file in curated.source_files().items()})
    lines = {line: resolve_work_path(paths.root, file) for line, file in (line_files or {}).items()}
    files.update({line: path for line, path in lines.items() if section_of(line) in files and path.is_file()})
    return {name: str(path) for name, path in files.items()}


def add_part_sources(sources: dict[str, str], paths: WorkPaths, gains: dict[str, float]) -> dict[str, str]:
    """`sources` plus the MIDI audio of each part the mix gives a gain (a name with the `part_term` suffix): the
    up-to-date render of the work's part, which Optimize and the exports mix with the recorded tracks. A sung track
    the mix gives a gain (`sung_term`) adds the lyrics sung by the synthetic voice."""
    sung = {name: paths.sung_track_file(name.removesuffix(SUNG_TERM_SUFFIX)) for name, gain in gains.items()
            if name.endswith(SUNG_TERM_SUFFIX) and gain > 0.0}
    sources = sources | {name: str(path) for name, path in sung.items() if path.is_file()}
    wanted = {name for name, gain in gains.items() if name.endswith(PART_TERM_SUFFIX) and gain > 0.0}
    if not wanted:
        return sources
    from zapada.audio.part_audio import current_renders  # loads soundfile and mido: only when a part is mixed

    renders = current_renders(paths.root)
    return sources | {part_term(track): str(path) for track, path in renders.items() if part_term(track) in wanted}


def parse_gain(text: str) -> tuple[str, float]:
    """A `track=value` of --gain or --pan."""
    name, separator, value = text.partition("=")
    if not separator or not name:
        raise argparse.ArgumentTypeError(f"invalid value: {text!r} (expected track=value)")
    return name, float(value)


def parse_eq(text: str) -> tuple[str, EqChain]:
    """A `track=<json>` of --eq."""
    name, separator, value = text.partition("=")
    if not separator or not name:
        raise argparse.ArgumentTypeError(f"invalid value: {text!r} (expected track=json)")
    try:
        return name, chain_from_text(value)
    except CodedError as error:
        raise argparse.ArgumentTypeError(f"invalid equalizer in {text!r}: {error.info.detail}") from error


def render_proxy(work_root: Path, output: Path, speed: float, pitch_semitones: float, is_coupled: bool,
                 gains: dict[str, float], reporter: ProgressReporter, pans: dict[str, float] | None = None,
                 eqs: dict[str, EqChain] | None = None) -> None:
    """Renders the mix to a temporary next to `output` and renames it at the end; a cut leaves nothing half done."""
    import soundfile

    paths = WorkPaths(work_root)
    manifest = read_manifest(paths.stems_manifest_file)
    curated = read_current_curated_tracks(paths.curation_file, read_grouping_settings())
    tracks_manifest = read_current_tracks_manifest(paths)
    files = mix_source_paths(paths, manifest, curated, line_files(tracks_manifest,
                                                                  shown_sections(curated, tracks_manifest)))
    sources = open_sources(add_part_sources(files, paths, gains), manifest.sample_rate)
    total = max((source.frames for source in sources.values()), default=0)
    pipeline = MixPipeline(sources, manifest.sample_rate, total, speed, pitch_semitones, is_coupled, gains,
                          pans=pans, eqs=eqs)
    total_seconds = total / manifest.sample_rate
    try:
        with (atomic_destination(output) as temporary,
              soundfile.SoundFile(str(temporary), "w", manifest.sample_rate, 2, PROXY_SUBTYPE,
                                  format="FLAC") as target):
            write_mix_range(pipeline, target, 0, total, lambda seconds: reporter.update(
                RENDER_STEP, min(seconds, total_seconds), total_seconds, "seconds"))
    finally:
        pipeline.close()


def write_mix_range(pipeline: MixPipeline, target, start_frame: int, end_frame: int,
                    report_seconds: Callable[[float], None]) -> None:
    """Writes to `target` (an open soundfile) the stretch of the work from `start_frame` to `end_frame` at the
    pipeline's speed: it lasts exactly the stretch divided by the speed (its frame p is the work's sample start + p *
    speed). `report_seconds` receives the work position already written, in seconds. The Optimize proxy and the video
    export use it, so they sound the same. The mix goes through the output limiter (`PeakLimiter`, the one of the live
    output) and its delay is compensated: the file keeps its exact length."""
    pipeline.seek(start_frame)
    limiter = PeakLimiter(pipeline.sample_rate)
    remaining = round((end_frame - start_frame) / pipeline.speed)
    to_skip = limiter.delay_frames
    while remaining > 0:
        block = limiter.process(pipeline.read(min(RENDER_BLOCK_FRAMES, remaining)))
        remaining -= block.shape[1]
        skipped = min(to_skip, block.shape[1])
        to_skip -= skipped
        target.write(np.ascontiguousarray(block[:, skipped:].T))
        report_seconds(pipeline.media_frame() / pipeline.sample_rate)
    target.write(np.ascontiguousarray(limiter.flush()[:, to_skip:].T))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=MIX_PROXY_STAGE,
                                     description="Renders the current track mix to a proxy")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    add_mix_options(parser, is_export=False)
    options = parser.parse_args(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(RENDER_STEP)])

    def render() -> None:
        reporter.start(RENDER_STEP)
        render_proxy(options.work_root, options.output, options.speed, float(options.pitch), options.coupled,
                     dict(options.gain or []), reporter, dict(options.pan or []), dict(options.eq or []))
        reporter.done(RENDER_STEP)

    return run_cancellable_job(render, reporter, lambda: RENDER_STEP, f"the mix proxy {options.output}",
                               lambda error: ErrorInfo("mix-proxy-write-failed", {"path": str(options.output)},
                                                       str(error)))


if __name__ == "__main__":
    sys.exit(main())
