"""Stage transcribe-track: the notes of one separated track, on request, by its instrument.

`zapada-studio transcribe-track <work> --track <track> --instrument <instrument-id>` writes
`Transcription/midi/track-<track>.notes.json`, the same content in `track-<track>.mid` and its entry in
`Transcription/midi/tracks.json` (docs/formats.md, "Notes per track"), with its origin: the stems.json track, the drum
pieces, the curated unit of Other (`--track other/saxophone`, its curation.json file) or, for the part of a solo
instrument (zapada.works.parts.solo_part), the original mix (`audio.wav`), which gives its notes as well or better than
its separated track (docs/app.md, "Solo instrument"). By instrument:

- Drum kit (`drum-kit`): hits per piece over the 6 DrumSep tracks, in this process (zapada.transcription.drum_hits),
  and, for the whole kit, the percussion that plays beside it (a cowbell, congas, a shaker) from the whole drums track
  (zapada.transcription.percussion_hits.percussion_beside_kit).
- Percussion (`percussion`): split by DrumSep (percussion.json), each kept track on its own, every hit
  in the lane it was named after (zapada.transcription.percussion_outputs); otherwise every sound of the whole drums
  track (or of a curated unit) in its own lane (zapada.transcription.percussion_hits). In this process.
- With pitch: the engine of the instrument family (`track_notes.transcription_engine`: SwiftF0 with its segmentation,
  Basic Pitch, Transkun or YourMT3), each in its own subprocess (engines/pitch, engines/transkun or engines/yourmt3)
  whose progress events are forwarded; here the notes outside the instrument range are dropped, monophonic
  instruments keep a single voice and the amplitude becomes MIDI velocity. The one-line parts that can glide (voices,
  bowed strings, slide trombones..., `Instrument.can_glide`) keep SwiftF0's continuous pitch curve, whichever engine is
  active (SwiftF0 runs for it if it is not a candidate), and its glides (zapada.transcription.glides). Every note
  the engine gave is scored by the presence check (zapada.transcription.note_presence)
  instead of being discarded: notes where the track is silent, echoes of another track (backing vocals of the lead,
  a curated unit of its parent Other) and separation noise score low. All of them are kept with their score in
  `track-<track>.<engine>.candidates.json` (zapada.transcription.note_choices), so the person can move the
  sensitivity without transcribing again; the active notes are those seen with the track's sensitivity (0, the
  measured cut, if untouched). Before the presence check, the pieces of a held note the engine cut (same pitch, end
  to start, no new attack in the track's audio) are joined (zapada.transcription.held_notes). `--engine` transcribes
  with another engine that supports the instrument; the candidates of each engine stay saved.

Not part of the pipeline: the app queues it from the track row or the Part menu (zapada.works.parts).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np

from zapada.errors import CodedError, run_cli
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter, parse_line
from zapada.runtime import engine_environment, engines
from zapada.runtime.processes import hidden_window_options
from zapada.separation import stems
from zapada.separation.curated_tracks import read_curated_tracks
from zapada.separation.grouping import read_grouping_settings
from zapada.separation.percussion_tracks import (
    PercussionTracks,
    held_lanes,
    read_percussion_tracks,
    read_percussion_tracks_or_none,
)
from zapada.separation.stem_curation import StemCuration, is_stem_kept, read_stem_curation
from zapada.transcription import drum_hits, percussion_hits, percussion_outputs, section_split
from zapada.transcription.engine_choice import EngineScore, analyze_track, choose_engine, score_engine
from zapada.transcription.engine_levels import LEVEL_KEY, event_level
from zapada.transcription.glides import Glide, detect_glides
from zapada.transcription.held_notes import join_held_notes
from zapada.transcription.note_choices import (
    DEFAULT_SENSITIVITY,
    NoteCandidates,
    PresenceScores,
    candidate_record,
    choose_notes,
    chosen_fields,
    clamp_sensitivity,
    read_candidates,
    split_candidates,
    write_candidates,
    write_note_choice,
)
from zapada.transcription.note_presence import (
    BLEED_BELOW_DB,
    BLEED_SOURCES,
    MOTHER_BLEED_BELOW_DB,
    SharedReads,
    TrackAudio,
    analyze_samples,
    read_levels,
    read_mono,
    read_track_audio,
    score_notes,
)
from zapada.transcription.notes_io import MAX_PITCH, MIN_PITCH
from zapada.transcription.percussion_classifier import load_classifier
from zapada.transcription.pitch_curve import limit_curve
from zapada.transcription.section_polyphony import is_section
from zapada.transcription.track_notes import (
    BASIC_PITCH,
    CHOICE_USER,
    DRUM_HITS,
    DRUM_TRACK,
    ENGINE_CHOICE_AUTOMATIC,
    ENGINE_CHOICE_USER,
    HITS_MODES,
    INSTRUMENT_CHOICES,
    MONOPHONIC,
    ORIGIN_CURATED_UNIT,
    ORIGIN_DRUM_PIECES,
    ORIGIN_MIX,
    ORIGIN_PERCUSSION_TRACKS,
    ORIGIN_STEM,
    PERCUSSION_HITS,
    SWIFT_F0,
    TRANSKUN,
    UNKNOWN_INSTRUMENT_PROFILE,
    YOURMT3,
    available_engines,
    can_be_section,
    candidates_file,
    engine_candidates,
    engine_choice_of,
    is_curated_unit,
    is_drum_track,
    read_current_tracks_manifest,
    read_tracks_manifest,
    record_track,
    section_mode,
    track_midi_file,
    track_notes_file,
    track_source,
    transcription_engine,
    transcription_family,
    transcription_mode,
    write_track_midi,
    write_track_notes,
)
from zapada.works.parts import find_solo_part
from zapada.works.stages import TRACK_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths, load_work, relative_work_path, resolve_work_path

LOGGER = logging.getLogger(__name__)

# Version of the drum hits rule of zapada.transcription.drum_hits: it changes if what it detects changes (2: the
# percussion beside the kit).
DRUM_ENGINE_VERSION = "2"
# Version of the percussion rule of zapada.transcription.percussion_hits and its classifier (2: the tracks of
# percussion split by DrumSep, each on its own, and the floor of the onsets; 3: in those tracks, each hit on its
# attack, the hits without a rise of their own dropped and the open and muted congas told apart).
PERCUSSION_ENGINE_VERSION = "3"
MAX_VELOCITY = 127
PITCH_ENGINE_DIR = engines.ENGINES["pitch"].directory
TRANSKUN_ENGINE_DIR = engines.ENGINES["transkun"].directory
YOURMT3_ENGINE_DIR = engines.ENGINES["yourmt3"].directory
EVENTS_ENGINE_DIRS = {TRANSKUN: TRANSKUN_ENGINE_DIR, YOURMT3: YOURMT3_ENGINE_DIR}
ENGINE_DETAIL_LINES = 20
# The mix's level and the echo sources, read once for all the parts of the job (they run in threads of this process).
SHARED_READS = SharedReads()


@dataclass(frozen=True)
class EngineRequest:
    """What a note engine needs: which one (`track_notes.transcription_engine`), the track, the output JSON, the sheet's
    range (SwiftF0 searches the pitch only there), whether the pitch curve is requested (the parts that can glide) and
    whether it first measures if the track is a section (`track_notes.can_be_section`)."""

    engine: str
    audio: Path
    output: Path
    range_low: int | None
    range_high: int | None
    has_curve: bool
    checks_section: bool = False


NoteEngine = Callable[[EngineRequest, ProgressReporter], dict]


def filter_range(notes: list[dict], low: int | None, high: int | None) -> tuple[list[dict], int]:
    """The notes within the range (in real pitch) and how many were discarded; without a range, the format's (21 to
    108)."""
    floor = MIN_PITCH if low is None else max(MIN_PITCH, low)
    ceiling = MAX_PITCH if high is None else min(MAX_PITCH, high)
    kept = [note for note in notes if floor <= note["pitch"] <= ceiling]
    return kept, len(notes) - len(kept)


def velocity_from_amplitude(amplitude: float) -> int:
    """MIDI intensity from Basic Pitch's amplitude (0 to 1), the same computation Basic Pitch uses when writing MIDI."""
    return int(min(MAX_VELOCITY, max(1, round(MAX_VELOCITY * amplitude))))


def events_to_notes(events: list[dict]) -> list[dict]:
    """The engine's events as notes, with the level of the engine's threshold (zapada.transcription.engine_levels)."""
    return [{"pitch": int(event["pitch"]), "start": float(event["start"]), "end": float(event["end"]),
             "velocity": velocity_from_amplitude(float(event["amplitude"])), "hand": None,
             LEVEL_KEY: event_level(event)}
            for event in events if event["end"] > event["start"]]


def engine_command(request: EngineRequest) -> tuple[Path, list[str]]:
    """The engine's folder and the command that runs it: Transkun and YourMT3 with their transcribe_events.py
    (engines/transkun, engines/yourmt3); Basic Pitch and SwiftF0 with engines/pitch/transcribe_pitch.py, which receives
    the engine, the range and whether the curve goes."""
    if request.engine in EVENTS_ENGINE_DIRS:
        directory, script, options = EVENTS_ENGINE_DIRS[request.engine], "transcribe_events.py", []
    else:
        directory, script = PITCH_ENGINE_DIR, "transcribe_pitch.py"
        options = ["--engine", request.engine] + (["--curve"] if request.has_curve else [])
        options += ["--section-check"] if request.checks_section else []
        options += ["--low", str(request.range_low)] if request.range_low is not None else []
        options += ["--high", str(request.range_high)] if request.range_high is not None else []
    python = engines.engine_interpreter()
    return directory, [str(python), str(directory / script), str(request.audio), str(request.output), *options]


def engine_process_environment() -> dict[str, str]:
    """The environment of a note engine process: src/ and the engine folders on its PYTHONPATH, no warnings."""
    return {**os.environ, "PYTHONWARNINGS": "ignore",
            "PYTHONPATH": engine_environment.append_engine_path(engines.prepend_path(engines.SOURCE_DIR))}


def run_note_engine(request: EngineRequest, reporter: ProgressReporter) -> dict:
    """Runs the note engine in its environment and returns what it wrote. Its progress events are forwarded; the rest
    of its output goes to the log. If it fails without having reported the failure, it reports it here on the step in
    progress."""
    directory, command = engine_command(request)
    if not Path(command[0]).is_file():
        raise CodedError("command-not-run", command[0], tool=f"engines/{directory.name}")
    environment = engine_process_environment()
    current_step, has_failed = "load-model", False
    last_lines: deque[str] = deque(maxlen=ENGINE_DETAIL_LINES)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          env=environment, **hidden_window_options()) as engine:
        for line in engine.stdout:
            event = parse_line(line)
            if event is None:
                sys.stdout.write(line)
                last_lines.append(line.rstrip())
                continue
            reporter.forward(event)
            if event.get("event") == "start":
                current_step = event["step"]
            has_failed = has_failed or event.get("event") == "fail"
    if engine.returncode != 0:
        if not has_failed:
            reporter.fail(current_step, CodedError("pitch-engine-failed", "\n".join(last_lines),
                                                   exit_code=engine.returncode).info)
        raise CodedError("pitch-engine-failed", exit_code=engine.returncode)
    return json.loads(request.output.read_text(encoding="utf-8"))


def transcription_profile(instrument_id: str | None) -> Instrument:
    """The sheet a track is transcribed with: its instrument's, or the generic profile when it is unknown."""
    return find_instrument(instrument_id if instrument_id is not None else UNKNOWN_INSTRUMENT_PROFILE)


def find_instrument(instrument_id: str) -> Instrument:
    try:
        return load_catalog().get(instrument_id)
    except InstrumentNotFoundError as error:
        raise CodedError("instrument-unknown", str(error), instrument=instrument_id) from error


def is_track_audible(manifest: stems.StemsManifest, curation: StemCuration | None, track: str) -> bool:
    """A SW track has something to transcribe unless the curation sent it to Discarded; a child track (lead vocals, a
    drum piece) unless it is below the silence level. The drum kit without its own track is judged by its pieces."""
    if manifest.entry(track) is None:
        return track == DRUM_TRACK
    if track in stems.STEMS_FROM_MIX:
        return is_stem_kept(manifest, curation, track)
    return stems.is_child_stem_audible(manifest, track)


def check_track(paths: WorkPaths, track: str, instrument: Instrument) -> tuple[str, dict[str, Path], dict]:
    """The transcription mode, the track files to read (name to path) and the origin tracks.json saves; CodedError if
    the track or the sheet are no good. The part of a solo instrument with pitch reads the original mix instead."""
    mode, files, origin = check_separated_track(paths, track, instrument)
    if mode in HITS_MODES or not paths.audio_file.is_file():
        return mode, files, origin
    solo = find_solo_part(paths.root)
    if solo is None or solo.track != track:
        return mode, files, origin
    mix = {track: paths.audio_file}
    return mode, mix, {**origin_of(paths, ORIGIN_MIX, mix), "track": origin}


def check_separated_track(paths: WorkPaths, track: str,
                          instrument: Instrument) -> tuple[str, dict[str, Path], dict]:
    """check_track over the separated track itself."""
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    mode = transcription_mode(instrument)
    if manifest is None:
        raise CodedError("track-missing", track=track)
    if is_curated_unit(track):
        return check_curated_unit(paths, track, instrument, mode)
    if manifest.entry(track) is None and track != DRUM_TRACK:
        raise CodedError("track-missing", track=track)
    curation = read_stem_curation(paths.curation_file)
    if not is_transcribable(track, mode, curation):
        raise CodedError("instrument-not-transcribable", instrument=instrument.id, track=track)
    if not is_track_audible(manifest, curation, track):
        raise CodedError("track-silent", track=track)
    if mode == PERCUSSION_HITS and manifest.entry(track) is None:
        raise CodedError("track-missing", track=track)
    split = read_percussion_tracks_or_none(paths.percussion_tracks_file) if mode == PERCUSSION_HITS else None
    if split:
        files = percussion_track_files(paths, manifest, split)
        return mode, files, origin_of(paths, ORIGIN_PERCUSSION_TRACKS, files)
    if mode != DRUM_HITS:
        files = {track: paths.stems_dir / manifest.entry(track).file}
        return mode, files, origin_of(paths, ORIGIN_STEM, files)
    if any(manifest.entry(piece) is None for piece in stems.STEMS_FROM_DRUMS):
        raise CodedError("drums-not-separated")
    files = {piece: paths.stems_dir / manifest.entry(piece).file for piece in stems.STEMS_FROM_DRUMS}
    whole = manifest.entry(DRUM_TRACK)
    if track == DRUM_TRACK and whole is not None:
        files[DRUM_TRACK] = paths.stems_dir / whole.file
    return mode, files, origin_of(paths, ORIGIN_DRUM_PIECES, files)


def percussion_track_files(paths: WorkPaths, manifest: stems.StemsManifest,
                           split: PercussionTracks) -> dict[str, Path]:
    """The kept DrumSep tracks of percussion drums (`split`, from percussion.json), then the whole drums track (the
    floor of their hits)."""
    files = {track: paths.stems_dir / entry.file for track in split if (entry := manifest.entry(track)) is not None}
    files[DRUM_TRACK] = paths.stems_dir / manifest.entry(DRUM_TRACK).file
    return files


def is_transcribable(track: str, mode: str | None, curation: StemCuration | None) -> bool:
    """Whether a separated track can be read with a mode: the drum kit only over the drums (and its pieces) the
    curation took for a kit; the percussion only over the whole drums track, kit or not; a mode with pitch over any
    track but the kit drums and its pieces (the timpani reads the percussion, or one of its tracks, with pitch)."""
    if mode is None:
        return False
    is_percussion = curation is not None and curation.is_percussion
    is_kit_track = is_drum_track(track) and not is_percussion
    if mode == DRUM_HITS:
        return is_kit_track
    if mode == PERCUSSION_HITS:
        return track == DRUM_TRACK
    return not is_kit_track


def check_curated_unit(paths: WorkPaths, track: str, instrument: Instrument,
                       mode: str | None) -> tuple[str, dict[str, Path], dict]:
    """A curated unit of Others (a head or a family, like Winds) is transcribed from its curation.json file, as the
    curation left it (without curating again). The drums have no heads in Others."""
    curated = read_curated_tracks(paths.curation_file, read_grouping_settings())
    unit = curated.unit(track) if curated is not None else None
    if unit is None or not (paths.stems_dir / unit.file).is_file():
        raise CodedError("track-missing", track=track)
    if mode is None or mode == DRUM_HITS:
        raise CodedError("instrument-not-transcribable", instrument=instrument.id, track=track)
    files = {track: paths.stems_dir / unit.file}
    return mode, files, {**origin_of(paths, ORIGIN_CURATED_UNIT, files), "unit": unit.key, "name": unit.name}


def origin_of(paths: WorkPaths, kind: str, files: dict[str, Path]) -> dict:
    """The origin of some notes: what kind of track they came from and its files, relative to the work folder."""
    return {"kind": kind, "files": [relative_work_path(paths.root, path) for path in files.values()]}


def transcribe_drums(stem_files: dict[str, Path], track: str,
                     reporter: ProgressReporter) -> tuple[list[dict], dict[str, int] | None]:
    """Hits of the whole drums or of one piece; the 6 tracks are always read to discard the echo between them. The
    whole kit adds the percussion beside it from the whole drums track, with how many hits each of its lanes has (None
    for a piece alone or without the whole track)."""
    pieces = stems.STEMS_FROM_DRUMS
    with reporter.step("read-audio"):
        loaded = {}
        for piece in pieces:
            loaded[piece] = drum_hits.read_mono(stem_files[piece])
            reporter.update("read-audio", len(loaded), len(pieces), "tracks")
    reporter.device("detect-hits", CPU_DEVICE)
    with reporter.step("detect-hits"):
        results = drum_hits.detect_kit_hits(
            loaded, lambda done, total: reporter.update("detect-hits", done, total, "tracks"))
    wanted = pieces if track == DRUM_TRACK else (track,)
    notes = [note for piece in wanted for note in drum_hits.hits_to_notes(*results[piece])]
    if DRUM_TRACK not in stem_files:
        reporter.skip("find-sounds")
        return notes, None
    kit_pieces = {piece: np.array([hit.start for hit in results[piece][0]]) for piece in pieces}
    percussion, lanes = transcribe_percussion(stem_files[DRUM_TRACK], reporter, kit_pieces)
    return notes + percussion, lanes


def transcribe_percussion(audio: Path, reporter: ProgressReporter,
                          kit_pieces: dict[str, np.ndarray] | None = None) -> tuple[list[dict], dict[str, int]]:
    """Every sound of a percussion track in its lane: the notes and how many hits each lane has. With `kit_pieces`
    (the hit times of each piece of a drum kit), only the percussion beside the kit."""
    if kit_pieces is None:
        with reporter.step("read-audio"):
            samples, sample_rate = drum_hits.read_mono(audio)
    else:
        samples, sample_rate = drum_hits.read_mono(audio)
    reporter.device("find-sounds", CPU_DEVICE)
    with reporter.step("find-sounds"):
        classifier = load_classifier()
        result = percussion_hits.transcribe_percussion(
            samples, sample_rate, classifier,
            lambda done, total: reporter.update("find-sounds", done, total, "sounds"))
        if kit_pieces is not None:
            result = percussion_hits.percussion_beside_kit(result, kit_pieces)
    return percussion_hits.hits_to_notes(result.hits), result.lanes


def transcribe_percussion_tracks(paths: WorkPaths, stem_files: dict[str, Path],
                                 reporter: ProgressReporter) -> tuple[list[dict], dict[str, int]]:
    """Percussion split by DrumSep: each kept track on its own, every hit in the lane it was named after (or in the one
    of its 2 lanes the classifier hears in it, `percussion_outputs.transcribe_outputs`), with how many hits each lane
    has."""
    lanes = held_lanes(read_percussion_tracks(paths.percussion_tracks_file))
    tracks = [track for track in stem_files if track != DRUM_TRACK]
    classifier = load_classifier()
    with reporter.step("read-audio"):
        loaded = {}
        for track in tracks:
            loaded[track] = drum_hits.read_mono(stem_files[track])
            reporter.update("read-audio", len(loaded), len(tracks), "tracks")
        parent = drum_hits.read_mono(stem_files[DRUM_TRACK])
    reporter.device("find-sounds", CPU_DEVICE)
    with reporter.step("find-sounds"):
        return percussion_outputs.transcribe_outputs(
            loaded, lanes, parent, classifier,
            lambda done, total: reporter.update("find-sounds", done, total, "tracks"))


def bleed_source(paths: WorkPaths, track: str, audio: Path) -> tuple[Path, float] | None:
    """The track this one can bring echo from and how many dB below it is echo: the lead voice for the choirs
    (BLEED_SOURCES), the mother track Others for its curated units; None if there is none, it is not on disk or the
    notes are read from the mix (a solo instrument has nobody else to bring echo from)."""
    if audio == paths.audio_file:
        return None
    if is_curated_unit(track):
        source, below_db = paths.stem_file(stems.OTHERS_STEM), MOTHER_BLEED_BELOW_DB
    elif track in BLEED_SOURCES:
        source, below_db = paths.stem_file(BLEED_SOURCES[track]), BLEED_BELOW_DB
    else:
        return None
    return (source, below_db) if source.is_file() else None


def check_presence(paths: WorkPaths, track: str, audio: Path, track_audio: TrackAudio, instrument: Instrument,
                   notes: list[dict]) -> list[PresenceScores]:
    """How much each note passes the threshold tests (zapada.transcription.note_presence): falling where the track
    sounds (against its own level and the mix's), not being an echo of another track, having its own pitch and the
    engine's own threshold."""
    bleed = bleed_source(paths, track, audio)
    source, below_db = ((SHARED_READS.read(bleed[0], read_track_audio), bleed[1]) if bleed is not None
                        else (None, BLEED_BELOW_DB))
    return score_notes(notes, track_audio, mix_levels_of(paths), source, below_db, transcription_family(instrument))


def check_engine(instrument: Instrument, engine: str | None) -> None:
    """CodedError `engine-not-available` if the requested engine (--engine) does not transcribe the sheet."""
    if engine is not None and engine not in available_engines(instrument):
        raise CodedError("engine-not-available", engine=engine, instrument=instrument.id)


def previous_entry(paths: WorkPaths, track: str, instrument_id: str | None) -> dict:
    """The entry the track already had in tracks.json with this instrument; empty with another one or without an
    entry."""
    entry = read_current_tracks_manifest(paths)["tracks"].get(track)
    return entry if isinstance(entry, dict) and entry.get("instrument") == instrument_id else {}


def previous_choices(entry: dict) -> tuple[int, dict]:
    """The sensitivity and candidates of the track's previous entry (from zero if it had none)."""
    if not entry:
        return DEFAULT_SENSITIVITY, {}
    records = entry.get("candidates")
    return clamp_sensitivity(entry.get("sensitivity")), dict(records) if isinstance(records, dict) else {}


def build_plan(mode: str | None) -> list[PlannedStep]:
    """The steps depend only on the sheet's mode, so the plan comes out before checking the track."""
    if mode == DRUM_HITS:
        steps = (("check-track", 1), ("read-audio", 2), ("detect-hits", 10), ("find-sounds", 6), ("write-notes", 1))
    elif mode == PERCUSSION_HITS:
        steps = (("check-track", 1), ("read-audio", 1), ("find-sounds", 10), ("write-notes", 1))
    else:
        steps = (("check-track", 1), ("load-model", 1), ("read-audio", 1), ("transcribe", 10), ("find-notes", 3),
                 ("check-presence", 1), ("choose-engine", 2), ("write-notes", 1), (section_split.STEP_ID, 3))
    return [PlannedStep(step, weight, TRACK_TRANSCRIPTION_STAGE) for step, weight in steps]


def transcribe_track(work_root: Path, track: str, instrument_id: str | None, reporter: ProgressReporter,
                     note_engine: NoteEngine = run_note_engine, engine: str | None = None,
                     instrument_choice: str = CHOICE_USER) -> dict:
    """Transcribes the track with the requested engine (or with the sheet's candidates, keeping the best one), writes
    its tracks.json entry and returns it. `instrument_id` None is an unknown instrument (`UNKNOWN_INSTRUMENT_PROFILE`).
    `instrument_choice` is `user` if the person chose the instrument or `suggested` if it is the automatic suggestion;
    it stays in the entry so the Part menu knows whether a new suggestion replaces it."""
    started = time.monotonic()
    reporter.plan(build_plan(planned_mode(instrument_id)))
    with reporter.step("check-track"):
        paths, _ = load_work(work_root)
        instrument = transcription_profile(instrument_id)
        mode, stem_files, origin = check_track(paths, track, instrument)
        check_engine(instrument, engine)
        previous = previous_entry(paths, track, instrument_id)
    entry = {"source": track_source(track), "file": relative_work_path(paths.root, track_notes_file(paths, track)),
             "instrument": instrument_id, "instrument_choice": instrument_choice, "mode": mode,
             "stems": list(stem_files), "origin": origin}
    if mode in HITS_MODES:
        return transcribe_drum_track(paths, track, mode, stem_files, entry, started, reporter)
    return transcribe_pitched_track(paths, track, instrument, mode, stem_files, engine, previous, entry, reporter,
                                    note_engine)


def planned_mode(instrument_id: str | None) -> str | None:
    """The mode of a sheet for the plan, before checking anything (None for a sheet missing from the catalog:
    check-track fails)."""
    try:
        return transcription_mode(transcription_profile(instrument_id))
    except CodedError:
        return None


def transcribe_drum_track(paths: WorkPaths, track: str, mode: str, stem_files: dict[str, Path], entry: dict,
                          started: float, reporter: ProgressReporter) -> dict:
    """The drum kit (hits per piece over the DrumSep tracks) or the percussion (every sound of the whole track in its
    lane), written as they come (no candidates nor sensitivity)."""
    if mode == DRUM_HITS:
        (notes, lanes), version = transcribe_drums(stem_files, track, reporter), DRUM_ENGINE_VERSION
    elif entry["origin"]["kind"] == ORIGIN_PERCUSSION_TRACKS:
        notes, lanes = transcribe_percussion_tracks(paths, stem_files, reporter)
        version = PERCUSSION_ENGINE_VERSION
    else:
        notes, lanes = transcribe_percussion(stem_files[track], reporter)
        version = PERCUSSION_ENGINE_VERSION
    with reporter.step("write-notes"):
        write_track_notes(track_notes_file(paths, track), track_source(track), notes, None)
        write_track_midi(track_midi_file(paths, track), notes, mode)
        entry |= {"engine": mode, "engine_version": version, "notes": len(notes),
                  "dropped_out_of_range": 0, "seconds": round(time.monotonic() - started, 1),
                  "created": datetime.now().replace(microsecond=0).isoformat()}
        if lanes is not None:
            entry["lanes"] = lanes
        record_track(paths, track, entry)
    return entry


@dataclass(frozen=True)
class EngineRun:
    """What one engine wrote for the track (`raw`, the engine contract), how long it took and its mode (a measured
    section goes with several voices, except with SwiftF0)."""

    engine: str
    raw: dict
    seconds: float
    mode: str


def run_engines(instrument: Instrument, track: str, audio: Path, mode: str, requested: str | None,
                user_engine: str | None, polyphony: object, has_curve: bool, note_engine: NoteEngine,
                reporter: ProgressReporter, needs_curve_engine: bool = False) -> tuple[list[EngineRun], object]:
    """Runs the requested engine, or the sheet's candidates (`track_notes.engine_candidates`, plus the engine the
    person chose earlier, `user_engine`), and returns what each one wrote with the measured polyphony. A curated head
    that can be a section (`track_notes.can_be_section`) is first measured by Basic Pitch with --section-check: a
    section keeps only Basic Pitch, because SwiftF0 follows one pitch and YourMT3 does not separate the voices of a
    section (docs/app.md, "YourMT3 on the bowed strings"). Asked for SwiftF0, YourMT3 or Transkun, the track is not
    measured and the earlier measure stays. With `needs_curve_engine` (a part that can glide without an earlier SwiftF0
    curve) SwiftF0 runs too, for its pitch curve."""
    if requested is not None:
        engines_to_run = [requested]
    else:
        engines_to_run = list(engine_candidates(instrument))
        if user_engine is not None and user_engine not in engines_to_run:
            engines_to_run.append(user_engine)
    if needs_curve_engine and SWIFT_F0 not in engines_to_run and not is_measured_section(polyphony):
        engines_to_run.append(SWIFT_F0)
    checks_section = can_be_section(instrument, track) and BASIC_PITCH in engines_to_run
    runs: list[EngineRun] = []
    with tempfile.TemporaryDirectory(prefix="zapada-notes-") as scratch:
        def run(engine: str, is_check: bool) -> EngineRun:
            reporter.subject("transcribe", "instrument", [instrument.id], engine=engine)
            started = time.monotonic()
            raw = note_engine(EngineRequest(engine, audio, Path(scratch) / f"{engine}.json", instrument.range_low,
                                            instrument.range_high, has_curve, is_check), reporter)
            return EngineRun(str(raw.get("engine", engine)), raw, round(time.monotonic() - started, 1), mode)

        pending = engines_to_run
        if checks_section:
            check = run(BASIC_PITCH, True)
            polyphony = check.raw.get("polyphony")
            runs.append(check)
            pending = [engine for engine in engines_to_run if engine != BASIC_PITCH]
            pending = [engine for engine in pending if engine in section_engines(instrument, polyphony)
                       or engine == user_engine]
        runs.extend(run(engine, False) for engine in pending)
    return [replace(found, mode=section_mode(mode, polyphony, found.engine)) for found in runs], polyphony


def build_candidates(paths: WorkPaths, track: str, instrument: Instrument, run: EngineRun, audio: Path,
                     samples: np.ndarray, track_audio: TrackAudio, track_curve: TrackCurve) -> NoteCandidates:
    """An engine's notes inside the instrument range, the pieces of its held notes joined (held_notes, over the
    track's mono `samples`), scored by the presence check, as candidates, with the track's pitch curve and glides (or
    the engine's own curve, a voice's Basic Pitch contour, when the track has no SwiftF0 curve)."""
    notes, dropped = filter_range(events_to_notes(run.raw["events"]), instrument.range_low, instrument.range_high)
    notes = join_held_notes(notes, samples)
    scores = check_presence(paths, track, audio, track_audio, instrument, notes)
    if track_curve.curve is None and track_curve.is_wanted and run.mode == MONOPHONIC:
        track_curve = curve_of_track(engine_curve(run, instrument), track_curve.is_wanted)
    curve = track_curve.curve if run.mode == MONOPHONIC else None
    kept, discarded = split_candidates(notes, scores)
    return NoteCandidates(track_source(track), run.engine, str(run.raw.get("engine_version", "")), instrument.id,
                          run.mode, dropped, run.seconds, datetime.now().replace(microsecond=0).isoformat(), kept,
                          discarded, curve, track_curve.glides if curve is not None else ())


@dataclass(frozen=True)
class TrackCurve:
    """The pitch curve a track keeps (SwiftF0's, limited to the sheet's range) and its glides; `is_wanted` says whether
    the part keeps one at all (a one-line part that can glide)."""

    curve: dict | None
    glides: tuple[Glide, ...]
    is_wanted: bool


def engine_curve(run: EngineRun, instrument: Instrument) -> dict | None:
    """The pitch curve an engine wrote, limited to the sheet's range; None if it wrote none."""
    curve = run.raw.get("pitch_curve")
    return limit_curve(curve, instrument.range_low, instrument.range_high) if isinstance(curve, dict) else None


def curve_of_track(curve: dict | None, is_wanted: bool) -> TrackCurve:
    return TrackCurve(curve, tuple(detect_glides(curve)), is_wanted)


def find_track_curve(paths: WorkPaths, instrument: Instrument, runs: list[EngineRun], records: dict,
                     is_wanted: bool) -> TrackCurve:
    """The track's pitch curve: SwiftF0's from this transcription, or from its earlier candidates; without either,
    none here (each engine may still bring its own, `build_candidates`)."""
    if not is_wanted:
        return TrackCurve(None, (), False)
    swift = next((run for run in runs if run.engine == SWIFT_F0 and run.mode == MONOPHONIC), None)
    curve = engine_curve(swift, instrument) if swift is not None else earlier_swift_curve(paths, records)
    return curve_of_track(curve, True)


def earlier_swift_curve(paths: WorkPaths, records: dict) -> dict | None:
    """The pitch curve of the track's earlier SwiftF0 candidates, None if there are none or they have no curve."""
    record = records.get(SWIFT_F0)
    if not isinstance(record, dict) or not isinstance(record.get("file"), str):
        return None
    try:
        return read_candidates(resolve_work_path(paths.root, record["file"])).pitch_curve
    except CodedError as error:
        LOGGER.warning("The earlier SwiftF0 curve of %s cannot be read: %s", paths.root, error)
        return None


def earlier_candidates(paths: WorkPaths, records: dict, fresh: dict[str, NoteCandidates]) -> dict[str, NoteCandidates]:
    """The candidates of the engines transcribed earlier for the track (its tracks.json records) that did not run now;
    one whose file cannot be read is left out of the comparison."""
    found = {}
    for engine, record in records.items():
        if engine in fresh or not isinstance(record, dict) or not isinstance(record.get("file"), str):
            continue
        try:
            found[engine] = read_candidates(resolve_work_path(paths.root, record["file"]))
        except CodedError as error:
            LOGGER.warning("The earlier %s candidates of %s are left out of the engine choice: %s", engine,
                           paths.root, error)
    return found


def score_engines(samples: np.ndarray, mix_levels: np.ndarray | None, instrument: Instrument,
                  candidates: dict[str, NoteCandidates]) -> dict[str, EngineScore]:
    """Each engine's notes at the default sensitivity scored against the track (zapada.transcription.engine_choice);
    none with fewer than 2 engines, which have nothing to compare."""
    if len(candidates) < 2:
        return {}
    is_monophonic = all(found.mode == MONOPHONIC for found in candidates.values())
    reference = analyze_track(samples, mix_levels, transcription_family(instrument), is_monophonic,
                              instrument.range_low, instrument.range_high)
    return {engine: score_engine(choose_notes(found, DEFAULT_SENSITIVITY).notes, reference)
            for engine, found in candidates.items()}


def section_engines(instrument: Instrument, polyphony: object) -> tuple[str, ...]:
    """The engines that run on a sheet by themselves, in the order of its prior: only Basic Pitch on a measured section
    (SwiftF0 follows one pitch and YourMT3 does not separate the voices, docs/app.md, "YourMT3 on the bowed
    strings")."""
    if is_measured_section(polyphony):
        return (BASIC_PITCH,)
    return engine_candidates(instrument)


def is_measured_section(polyphony: object) -> bool:
    """Whether a measured polyphony (None if the track was not measured) says the track is a section."""
    return isinstance(polyphony, int | float) and is_section(polyphony)


def decide_engine(instrument: Instrument, requested: str | None, previous: dict, scores: dict[str, EngineScore],
                  ran: list[str], polyphony: object) -> tuple[str, str, str]:
    """The track's automatic engine (the best score, or the only engine that ran, or the earlier one), its active
    engine and who chose it: the requested one is the person's; otherwise the one the person chose earlier, if it ran
    again, and the automatic one if not."""
    if scores:
        recommended = choose_engine({engine: score.score for engine, score in scores.items()},
                                    section_engines(instrument, polyphony))
    elif requested is None:
        recommended = ran[0]
    else:
        recommended = previous.get("recommended_engine") or transcription_engine(instrument)
    if requested is not None:
        return recommended, requested, ENGINE_CHOICE_USER
    user_engine = user_chosen_engine(previous)
    if user_engine is not None and user_engine in ran:
        return recommended, user_engine, ENGINE_CHOICE_USER
    return recommended, recommended, ENGINE_CHOICE_AUTOMATIC


def user_chosen_engine(previous: dict) -> str | None:
    """The engine the person chose for the track earlier (`track_notes.engine_choice_of`), None if it was automatic."""
    if engine_choice_of(previous) == ENGINE_CHOICE_USER and isinstance(previous.get("engine"), str):
        return previous["engine"]
    return None


def transcribe_pitched_track(paths: WorkPaths, track: str, instrument: Instrument, mode: str,
                             stem_files: dict[str, Path], requested: str | None, previous: dict,
                             entry: dict, reporter: ProgressReporter, note_engine: NoteEngine) -> dict:
    """A track with pitch: the notes of each engine that runs (`run_engines`) inside the instrument range, scored by
    the presence check and kept as candidates; with 2 engines or more, each one scored against the track's audio and
    the best one chosen (`decide_engine`). The active notes are those of the active engine seen with the track's
    sensitivity. A section instrument is then split into its lines."""
    has_curve = instrument.can_glide and mode == MONOPHONIC
    audio = stem_files[track]
    sensitivity, records = previous_choices(previous)
    needs_curve_engine = has_curve and (requested is None or earlier_swift_curve(paths, records) is None)
    runs, polyphony = run_engines(instrument, track, audio, mode, requested, user_chosen_engine(previous),
                                  previous.get("polyphony"), has_curve, note_engine, reporter, needs_curve_engine)
    with reporter.step("check-presence"):
        samples = read_mono(audio)
        track_audio = analyze_samples(samples)
        track_curve = find_track_curve(paths, instrument, runs, records, has_curve)
        fresh = {run.engine: build_candidates(paths, track, instrument, run, audio, samples, track_audio,
                                              track_curve)
                 for run in runs}
    reporter.device("choose-engine", CPU_DEVICE)
    with reporter.step("choose-engine"):
        compared = {**(earlier_candidates(paths, records, fresh) if requested is not None else {}), **fresh}
        scores = score_engines(samples, mix_levels_of(paths), instrument, compared)
        recommended, active, engine_choice = decide_engine(instrument, requested, previous, scores, list(fresh),
                                                           polyphony)
    with reporter.step("write-notes"):
        new_records = {}
        for engine, found in fresh.items():
            path = candidates_file(paths, track, engine)
            write_candidates(path, found)
            new_records[engine] = candidate_record(paths, path, found)
        candidates = fresh.get(active) or compared[active]
        choice = write_note_choice(paths, track, candidates, sensitivity)
        engine_scores = ({**previous.get("engine_scores", {}), **{engine: score.to_dict()
                                                                  for engine, score in scores.items()}}
                         if requested is not None and isinstance(previous.get("engine_scores"), dict)
                         else {engine: score.to_dict() for engine, score in scores.items()})
        entry |= {**chosen_fields(candidates, choice, sensitivity),
                  **({"polyphony": polyphony} if polyphony is not None else {}),
                  "recommended_engine": recommended, "engine_choice": engine_choice,
                  **({"engine_scores": engine_scores} if engine_scores else {}),
                  "candidates": {**records, **new_records},
                  "seconds": round(sum(run.seconds for run in runs), 1), "created": candidates.created}
        record_track(paths, track, entry)
    with reporter.step(section_split.STEP_ID):
        if section_split.is_section_instrument(instrument, track, has_curated_children(paths, track)):
            section_split.split_section(paths, track)
    return read_tracks_manifest(paths)["tracks"][track]


def mix_levels_of(paths: WorkPaths) -> np.ndarray | None:
    """The mix's level (read once per process), None without a mix."""
    return SHARED_READS.read(paths.audio_file, read_levels) if paths.audio_file.is_file() else None


def has_curated_children(paths: WorkPaths, track: str) -> bool:
    """Whether the track is a curated family with instruments (Winds), split or not: those are not split into lines."""
    if not is_curated_unit(track):
        return False
    curated = read_curated_tracks(paths.curation_file)
    unit = curated.unit(track) if curated is not None else None
    return unit is not None and unit.is_family


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=TRACK_TRANSCRIPTION_STAGE,
                                     description="Transcribes a separated track for its instrument")
    parser.add_argument("work", type=Path, help="work folder")
    parser.add_argument("--track", required=True,
                        help="track of stems.json (bass, lead_vocals, snare...), drums or a curated unit "
                             "(other/saxophone)")
    parser.add_argument("--instrument", default=None,
                        help="id of the instrument entry (without it, the instrument is unknown)")
    parser.add_argument("--engine",
                        help="an engine other than the one the entry recommends (swift-f0, basic-pitch, transkun, "
                             "yourmt3)")
    parser.add_argument("--instrument-choice", choices=INSTRUMENT_CHOICES, default=CHOICE_USER,
                        help="who chose the entry: user (on purpose, the default) or suggested (the automatic "
                             "suggestion)")
    options = parser.parse_args(arguments)
    entry = transcribe_track(options.work, options.track, options.instrument, ProgressReporter(),
                             engine=options.engine, instrument_choice=options.instrument_choice)
    print(f"Done: {entry['file']} ({entry['notes']} notes, {entry['seconds']} s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(lambda: main(sys.argv[1:])))
