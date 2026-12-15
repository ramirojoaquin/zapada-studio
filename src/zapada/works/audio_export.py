"""Audio export: the current mix and/or separated tracks to 24-bit WAV, FLAC or MP3, of the whole work or of
the loop. Contract in docs/formats.md ("Audio export").

The mix sounds with the same computation as live, in the Optimize proxy and in the video export (`MixPipeline` and
`write_mix_range`): volumes, M and S, pan, equalizer, speed and transposition. A separated track comes out as it was
separated (without volume, pan or equalizer) with the same speed and transposition.

Usage (the app queues it as a CPU job): python -m zapada.works.audio_export <work-folder> --output-dir <folder>
    --name <name> --format wav|flac|mp3 [--mix] [--track <track> ...] [--start s] [--end s] ...
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from zapada.audio.equalizer import EqChain
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.mix_proxy import add_mix_options, mix_arguments, mix_source_paths, write_mix_range
from zapada.audio.track_mix import open_sources
from zapada.audio.track_tree import TrackNode, build_track_tree
from zapada.errors import CodedError
from zapada.files import atomic_destination
from zapada.progress import PlannedStep, ProgressReporter, run_cancellable_job
from zapada.separation.curated_tracks import CuratedTracks, read_current_curated_tracks
from zapada.separation.stems import read_manifest_or_none
from zapada.works.audio_plan import AudioPlan, AudioRequest, plan_audio
from zapada.works.stages import EXPORT_AUDIO_STAGE
from zapada.works.work import WorkPaths, require_work_document

logger = logging.getLogger(__name__)

WRITE_STEP = "write-audio"
DEFAULT_FORMAT = "wav"
UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")


@dataclass(frozen=True)
class AudioFormat:
    """An output format: libsndfile's container and subtype and the file extension."""

    container: str
    subtype: str
    extension: str


AUDIO_FORMATS = {
    "wav": AudioFormat("WAV", "PCM_24", ".wav"),
    "flac": AudioFormat("FLAC", "PCM_24", ".flac"),
    "mp3": AudioFormat("MP3", "MPEG_LAYER_III", ".mp3"),
}


@dataclass
class AudioExportRequest:
    """What the person (or the CLI) asks for. With `gains` as None, the mix state comes from work.json."""

    work_root: Path
    output_dir: Path
    name: str
    audio_format: str = DEFAULT_FORMAT
    is_mix: bool = False
    tracks: tuple[str, ...] = ()
    start_seconds: float | None = None
    end_seconds: float | None = None
    speed: float = 1.0
    pitch_semitones: int = 0
    fine_semitones: float = 0.0
    is_coupled: bool = False
    gains: dict[str, float] | None = None
    pans: dict[str, float] | None = None
    equalizers: dict[str, EqChain] | None = None
    is_original_audio: bool = False
    # Name of each track in its file name, in the person's language (the app passes them); without one, the id.
    track_names: dict[str, str] | None = None


@dataclass(frozen=True)
class AudioOutput:
    """A file to write: where, and what sounds in it."""

    path: Path
    plan: AudioPlan


def safe_name(name: str) -> str:
    """The name without folder separators or control characters (never empty)."""
    return UNSAFE_NAME.sub(" ", name).strip(" .") or "zapada"


@dataclass(frozen=True)
class ExportableTracks:
    """The tracks Export audio offers: the work's track tree (the mixer's, `build_track_tree`: each family with its
    children) and which of them have their own file on disk. A family exports its whole track; a child, itself."""

    tree: tuple[TrackNode, ...] = ()
    with_audio: frozenset[str] = frozenset()


def exportable_tracks(paths: WorkPaths) -> ExportableTracks:
    """The work's tracks for Export audio; empty if it was not separated. A broken curation.json leaves only the
    tracks of stems.json (logged)."""
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return ExportableTracks()
    curated: CuratedTracks | None = None
    try:
        curated = read_current_curated_tracks(paths.curation_file)
    except CodedError as error:
        logger.warning("Export audio lists the tracks of %s without its curation: %s", paths.root, error)
    files = mix_source_paths(paths, manifest, curated)
    return ExportableTracks(build_track_tree(manifest, curated=curated), frozenset(files))


def output_path(request: AudioExportRequest, track: str | None = None) -> Path:
    """`<folder>/<name>.<ext>` for the mix and `<folder>/<name> - <track name>.<ext>` for a track."""
    extension = AUDIO_FORMATS[request.audio_format].extension
    base = safe_name(request.name)
    label = None if track is None else (request.track_names or {}).get(track, track)
    stem = base if label is None else f"{base} - {safe_name(label)}"
    return request.output_dir / f"{stem}{extension}"


def plan_outputs(request: AudioExportRequest) -> list[AudioOutput]:
    """The files that are written, with what sounds in each. It validates the request before writing anything."""
    if request.audio_format not in AUDIO_FORMATS:
        raise CodedError("audio-export-format-unsupported", format=request.audio_format)
    if not request.is_mix and not request.tracks:
        raise CodedError("audio-export-nothing")
    paths = WorkPaths(Path(request.work_root).expanduser().resolve())
    require_work_document(paths)
    base = AudioRequest(
        start_seconds=request.start_seconds, end_seconds=request.end_seconds, speed=request.speed,
        pitch_semitones=request.pitch_semitones, fine_semitones=request.fine_semitones, is_coupled=request.is_coupled,
        gains=request.gains, pans=request.pans, equalizers=request.equalizers,
        is_original_audio=request.is_original_audio)
    outputs: list[AudioOutput] = []
    if request.is_mix:
        outputs.append(AudioOutput(output_path(request), plan_audio(base, paths)))
    if request.tracks:
        # With explicit gains at zero except the track's, `plan_audio` lists all the work's sources.
        sources = plan_audio(replace(base, gains={}, pans={}, equalizers={}, is_original_audio=False), paths)
        for track in request.tracks:
            if track not in sources.source_paths:
                raise CodedError("audio-export-track-missing", track=track)
            path = output_path(request, track)
            if any(output.path == path for output in outputs):
                # 2 tracks with the same name (or one named like the mix) keep apart by their id.
                path = path.with_stem(f"{path.stem} ({safe_name(track)})")
            outputs.append(AudioOutput(path, replace(
                sources, source_paths={track: sources.source_paths[track]}, gains={track: 1.0}, pans={track: 0.0},
                equalizers={})))
    return outputs


def output_seconds(plan: AudioPlan) -> float:
    """The seconds of the work a file covers (what progress measures)."""
    return (plan.end_frame - plan.start_frame) / plan.sample_rate


def render_output(output: AudioOutput, audio_format: str, report_seconds) -> None:
    """Writes a file: first to `.<name>.part` and only when done renames it, so an interruption leaves nothing
    half-written or overwriting a previous file."""
    import soundfile

    plan, target = output.plan, output.path
    chosen = AUDIO_FORMATS[audio_format]
    try:
        sources = open_sources(plan.source_paths, plan.sample_rate)
        pipeline = MixPipeline(sources, plan.sample_rate, plan.total_frames, plan.speed,
                               plan.pitch_semitones + plan.fine_semitones, plan.is_coupled, plan.gains,
                               pans=plan.pans, eqs=plan.equalizers)
        try:
            with atomic_destination(target) as partial, soundfile.SoundFile(
                    str(partial), "w", plan.sample_rate, 2, chosen.subtype, format=chosen.container) as file:
                write_mix_range(pipeline, file, plan.start_frame, plan.end_frame, report_seconds)
        finally:
            pipeline.close()
    except OSError as error:
        raise CodedError("audio-export-write-failed", str(error), path=str(target)) from error


def export_audio(request: AudioExportRequest, reporter: ProgressReporter) -> list[Path]:
    """Writes all the request's files and returns their paths."""
    outputs = plan_outputs(request)
    totals = [output_seconds(output.plan) for output in outputs]
    total = sum(totals)
    reporter.start(WRITE_STEP)
    finished = 0.0
    for output, seconds in zip(outputs, totals, strict=True):
        def report(position: float, offset: float = finished, plan: AudioPlan = output.plan) -> None:
            done = min(max(position - plan.start_frame / plan.sample_rate, 0.0), output_seconds(plan))
            reporter.update(WRITE_STEP, offset + done, total, "seconds")

        render_output(output, request.audio_format, report)
        finished += seconds
    reporter.update(WRITE_STEP, total, total, "seconds")
    reporter.done(WRITE_STEP)
    return [output.path for output in outputs]


# Argumentos ---------------------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=EXPORT_AUDIO_STAGE,
                                     description="Exports the mix, separated tracks or both to audio")
    parser.add_argument("work_root", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--format", choices=tuple(AUDIO_FORMATS), default=DEFAULT_FORMAT, dest="audio_format")
    parser.add_argument("--mix", action="store_true", help="the current mix in one file")
    parser.add_argument("--track", action="append", default=[], help="a separated track in its own file")
    parser.add_argument("--track-name", action="append", default=[], type=parse_track_name,
                        help="track=name: the name of a track in its file name")
    parser.add_argument("--start", type=float)
    parser.add_argument("--end", type=float)
    add_mix_options(parser, is_export=True)
    return parser


def request_from_arguments(arguments: list[str] | None = None) -> AudioExportRequest:
    options = build_parser().parse_args(arguments)
    return AudioExportRequest(
        work_root=options.work_root, output_dir=options.output_dir.expanduser(), name=options.name,
        audio_format=options.audio_format, is_mix=options.mix, tracks=tuple(options.track),
        start_seconds=options.start, end_seconds=options.end, speed=options.speed, pitch_semitones=options.pitch,
        fine_semitones=options.fine, is_coupled=options.coupled, gains=dict(options.gain) if options.gain else None,
        pans=dict(options.pan) if options.pan else None, equalizers=dict(options.eq) if options.eq else None,
        is_original_audio=options.original_audio, track_names=dict(options.track_name) or None)


def parse_track_name(text: str) -> tuple[str, str]:
    """A `track=name` of --track-name."""
    track, separator, name = text.partition("=")
    if not separator or not track or not name.strip():
        raise argparse.ArgumentTypeError(f"invalid value: {text!r} (expected track=name)")
    return track, name


def build_arguments(request: AudioExportRequest) -> list[str]:
    """CLI arguments to queue the export (the inverse of `request_from_arguments`)."""
    arguments = [EXPORT_AUDIO_STAGE, str(request.work_root), "--output-dir", str(request.output_dir),
                 "--name", request.name, "--format", request.audio_format]
    if request.is_mix:
        arguments.append("--mix")
    for track in request.tracks:
        arguments += ["--track", track]
        name = (request.track_names or {}).get(track)
        if name:
            arguments += ["--track-name", f"{track}={name}"]
    numbers = (("--start", request.start_seconds), ("--end", request.end_seconds))
    arguments += [item for flag, value in numbers if value is not None for item in (flag, repr(float(value)))]
    return arguments + mix_arguments(request.speed, str(request.pitch_semitones), request.is_coupled, request.gains,
                                     request.pans, request.equalizers, fine_semitones=request.fine_semitones,
                                     is_original_audio=request.is_original_audio)


def main(arguments: list[str] | None = None) -> int:
    request = request_from_arguments(arguments)
    reporter = ProgressReporter()
    reporter.plan([PlannedStep(WRITE_STEP)])

    def export() -> None:
        written = export_audio(request, reporter)
        logger.info("Audio exported: %s", ", ".join(str(path) for path in written))

    return run_cancellable_job(export, reporter, lambda: WRITE_STEP, f"the audio export to {request.output_dir}")


if __name__ == "__main__":
    sys.exit(main())
