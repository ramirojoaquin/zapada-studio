"""Notes per track (docs/formats.md, "Notes per track"): names, the tracks.json manifest and which sheet is transcribed
how. Light on purpose (without audio or models): the transcribe-track stage, the Part menu (zapada.works.parts) and the
app's job queue use it to enqueue it.
"""
from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import file_lock, write_text_atomically
from zapada.formats import NOTES_VERSION, TRACKS_MANIFEST_VERSION, check_format, is_outdated_format
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.instruments.percussion import piece_for_gm_note
from zapada.instruments.percussion_sounds import lane_of_note
from zapada.separation import stems
from zapada.transcription.notes_io import PERCUSSION_CHANNEL, note_entry, sort_notes, write_midi_file
from zapada.transcription.section_polyphony import is_section
from zapada.works.stages import TRACK_TRANSCRIPTION_STAGE, Resource
from zapada.works.work import WorkPaths

LOGGER = logging.getLogger(__name__)

SOURCE_PREFIX = "track-"
CANDIDATES_SUFFIX = ".candidates.json"
DRUM_TRACK = "drums"
# Who chose a part's sheet (`instrument_choice` of tracks.json): the person on purpose, or the automatic suggestion in
# force at that moment (which is recomputed when retranscribing).
CHOICE_USER = "user"
CHOICE_SUGGESTED = "suggested"
INSTRUMENT_CHOICES = (CHOICE_USER, CHOICE_SUGGESTED)
# Who chose a part's active engine (`engine_choice` of tracks.json): the person, in the part's Engine, or the automatic
# choice by score (zapada.transcription.engine_choice), which is recomputed when transcribing again.
ENGINE_CHOICE_USER = "user"
ENGINE_CHOICE_AUTOMATIC = "automatic"
ENGINE_CHOICES = (ENGINE_CHOICE_USER, ENGINE_CHOICE_AUTOMATIC)
DRUM_KIT = "drum-kit"
PERCUSSION = "percussion"
MONOPHONIC = "monophonic"
POLYPHONIC = "polyphonic"
DRUM_HITS = "drum-hits"
# Every sound of a percussion track in its own lane (zapada.transcription.percussion_hits): the `percussion` sheet.
PERCUSSION_HITS = "percussion-hits"
HITS_MODES = (DRUM_HITS, PERCUSSION_HITS)
# Families and sheets that play one note at a time (the rest of those with pitch are transcribed polyphonically).
MONOPHONIC_FAMILIES = frozenset({"bowed", "woodwind", "brass", "harmonica", "voice"})
BASS_INSTRUMENTS = frozenset({"bass-4-string", "bass-5-string", "bass-6-string", "fretless-bass"})
GUITAR_INSTRUMENTS = frozenset({"guitar", "guitar-7-string", "guitar-12-string"})
MONOPHONIC_INSTRUMENTS = BASS_INSTRUMENTS | {"timpani"}
# Families of monophonic sheets whose curated heads can be a section: see can_be_section.
SECTION_FAMILIES = frozenset({"bowed", "woodwind", "brass"})
POLYPHONIC_INSTRUMENTS = frozenset({"choir"})

# Note engines. Each runs in its own environment: Basic Pitch and SwiftF0 in engines/pitch (CPU),
# Transkun in engines/transkun and YourMT3 in engines/yourmt3 (GPU if there is one, which is why they take the queue's
# GPU slot).
BASIC_PITCH = "basic-pitch"
SWIFT_F0 = "swift-f0"
TRANSKUN = "transkun"
YOURMT3 = "yourmt3"
# The engines that run on a track of each transcription family when nobody asks for one: their notes are scored
# against the track's audio and the best one is the track's automatic engine (zapada.transcription.engine_choice). The
# first of each list is the family's prior, which wins only a tie (engine_choice.TIE_MARGIN); it is the engine the
# measurements in docs/app.md ("Transcription quality per family") chose before the scores existed: SwiftF0 plus its
# segmentation on voice, bass and brass, YourMT3 on violin and viola. Their alternatives are the CPU engines that
# can transcribe them; YourMT3 runs only on violin and viola (on the cello and the double bass it covered 0.10 and
# 0.669 against SwiftF0's 0.8 and 0.852, "YourMT3 on the bowed strings"), and Transkun, a piano model that covered 5 %
# of a separated guitar ("Presence threshold"), only on request or for the piano in its own stage (piano-stem). The
# guitar, the keyboards and the rest only have Basic Pitch.
ENGINE_CANDIDATES_BY_FAMILY = {"voice": (SWIFT_F0, BASIC_PITCH), "bass": (SWIFT_F0, BASIC_PITCH),
                               "brass": (SWIFT_F0, BASIC_PITCH), "bowed": (YOURMT3, SWIFT_F0, BASIC_PITCH),
                               "woodwind": (BASIC_PITCH, SWIFT_F0)}
# Sheets that do not follow their family. The saxophones are woodwinds, but on URMP SwiftF0 gives them a note F1 of
# 0.895 against 0.772 from Basic Pitch ("Winds and violin of a funk work"); the double bass and the cello are bowed
# strings without YourMT3, with SwiftF0 first.
SAXOPHONE_INSTRUMENTS = frozenset({"soprano-sax", "alto-sax", "tenor-sax", "baritone-sax"})
ENGINE_CANDIDATES_BY_INSTRUMENT = {**dict.fromkeys(SAXOPHONE_INSTRUMENTS, (SWIFT_F0, BASIC_PITCH)),
                                   "double-bass": (SWIFT_F0, BASIC_PITCH), "cello": (SWIFT_F0, BASIC_PITCH)}
DEFAULT_ENGINE = BASIC_PITCH
ENGINE_RESOURCES = {TRANSKUN: Resource.GPU, YOURMT3: Resource.GPU}


# Where a transcribed track's audio comes from (`origin.kind` in tracks.json): a stems.json track, the drums' 6 pieces,
# the DrumSep tracks of percussion, a curated unit of Others, whose key carries a slash ("other/saxophone"), or the
# original mix of a solo instrument (zapada.works.parts.solo_part).
ORIGIN_STEM = "stem"
ORIGIN_MIX = "mix"
ORIGIN_DRUM_PIECES = "drum-pieces"
ORIGIN_CURATED_UNIT = "curated-unit"
# The kept DrumSep tracks of percussion drums, each transcribed on its own, and the whole drums track.
ORIGIN_PERCUSSION_TRACKS = "percussion-tracks"
UNIT_SEPARATOR = "/"


# A percussion instrument of the drums track is a node named `drums/<lane>` ("drums/congas"); the percussion beside a
# drum kit, grouped, is `drums/percussion`. Neither has a file of its own: their notes are the drums' notes of their
# lane (`derived_notes`). The DrumSep tracks of percussion drums keep their own ids and files ("toms") and hold the
# lane they were named after: their notes are the drums' notes of that lane too.
PERCUSSION_PREFIX = f"{DRUM_TRACK}{UNIT_SEPARATOR}"
# A track whose instrument is unknown (the `other` track with no units, a unit whose head names no sheet) is
# transcribed with the profile of the generic sheet (no range, no family engine) and records no instrument
# (`instrument: null` in tracks.json, docs/formats.md).
UNKNOWN_INSTRUMENT_PROFILE = "roll"
PERCUSSION_SET_TRACK = f"{PERCUSSION_PREFIX}percussion"
# The lane of percussion_pieces.toml each DrumSep piece holds.
PIECE_LANES = {"kick": "kick", "snare": "snare", "toms": "toms", "hi_hat": "hihat", "ride": "ride", "crash": "crash"}


def percussion_child(lane: str) -> str:
    """The node of a percussion instrument of the drums: "drums/congas"."""
    return f"{PERCUSSION_PREFIX}{lane}"


def is_percussion_child(track: str) -> bool:
    return track.startswith(PERCUSSION_PREFIX)


def is_derived_track(track: str) -> bool:
    """A node whose notes come from the drums' notes, never from a transcription of its own: a DrumSep piece, a
    percussion instrument or the percussion beside a kit."""
    return track in PIECE_LANES or is_percussion_child(track)


def is_curated_unit(track: str) -> bool:
    """A curated unit of "other" is named by its key ("other/saxophone"); stems.json tracks carry no slash, a section
    line (`other/trumpet~1`, zapada.transcription.section_split) is not a unit and neither is a percussion instrument
    of the drums ("drums/congas")."""
    return UNIT_SEPARATOR in track and "~" not in track and not is_percussion_child(track)


def derived_notes(drum_notes: list[dict], track: str, beside_kit: bool = False,
                  lanes: tuple[str, ...] = ()) -> list[dict]:
    """The notes of a node derived from the drums' notes: a node that holds percussion lanes (`lanes`: a DrumSep track
    of percussion drums, named by 1 or 2 lanes, or a percussion instrument `drums/<lane>`) keeps the notes of them
    (`percussion_sounds.lane_of_note`), and beside a drum kit only those that are no kit piece; a DrumSep piece of a
    kit keeps the hits of its kit lane; `drums/percussion` (the percussion beside a kit), every note that is no kit
    piece. Raises ValueError for a track that is not derived."""
    def is_kit(note: dict) -> bool:
        return piece_for_gm_note(int(note["pitch"])) is not None

    if is_percussion_child(track) and not lanes and track != PERCUSSION_SET_TRACK:
        lanes = (track.removeprefix(PERCUSSION_PREFIX),)
    if lanes and is_derived_track(track):
        return [note for note in drum_notes if (not beside_kit or not is_kit(note))
                and (found := lane_of_note(int(note["pitch"]))) is not None and found.id in lanes]
    if track in PIECE_LANES:
        lane = PIECE_LANES[track]
        return [note for note in drum_notes
                if (piece := piece_for_gm_note(int(note["pitch"]))) is not None and piece.lane == lane]
    if track == PERCUSSION_SET_TRACK:
        return [note for note in drum_notes if not is_kit(note)]
    raise ValueError(f"the notes of {track!r} are not derived from the drums")


def track_source(track: str) -> str:
    """A track's note source: `track-<track>`, with a curated unit's slash as a hyphen (`track-other-saxophone`),
    because the source is also the name of its file."""
    return f"{SOURCE_PREFIX}{track.replace(UNIT_SEPARATOR, '-')}"


def track_notes_file(paths: WorkPaths, track: str) -> Path:
    return paths.notes_file(track_source(track))


def track_midi_file(paths: WorkPaths, track: str) -> Path:
    return paths.midi_file(track_source(track))


def candidates_file(paths: WorkPaths, track: str, engine: str) -> Path:
    """An engine's candidates for a track (zapada.transcription.note_choices):
    `track-<track>.<engine>.candidates.json`."""
    return paths.midi_dir / f"{track_source(track)}.{engine}{CANDIDATES_SUFFIX}"


def transcription_mode(instrument: Instrument) -> str | None:
    """How a sheet is transcribed: monophonic, polyphonic, drum-hits (the drum kit), percussion-hits (every percussion
    sound), or None if there is no way (a single unpitched instrument: congas, cajon...)."""
    if instrument.id == DRUM_KIT:
        return DRUM_HITS
    if instrument.id == PERCUSSION:
        return PERCUSSION_HITS
    if instrument.range_low is None and instrument.family == "percussion":
        return None
    if instrument.id in POLYPHONIC_INSTRUMENTS:
        return POLYPHONIC
    if instrument.family in MONOPHONIC_FAMILIES or instrument.id in MONOPHONIC_INSTRUMENTS:
        return MONOPHONIC
    return POLYPHONIC


def transcription_family(instrument: Instrument) -> str:
    """The family the engine is chosen with: the sheet's, except basses and guitars, which in the catalog are of the
    `fretted` family and are transcribed differently."""
    if instrument.id in BASS_INSTRUMENTS:
        return "bass"
    if instrument.id in GUITAR_INSTRUMENTS:
        return "guitar"
    return instrument.family


def engine_choice_of(entry: dict) -> str:
    """Who chose the active engine of a tracks.json entry: its `engine_choice`, or, in an entry written before it
    existed, the person whenever the active engine is not the recommended one (only the person could change it)."""
    choice = entry.get("engine_choice")
    if choice in ENGINE_CHOICES:
        return choice
    is_recommended = entry.get("engine") == entry.get("recommended_engine")
    return ENGINE_CHOICE_AUTOMATIC if is_recommended or "engine" not in entry else ENGINE_CHOICE_USER


def engine_candidates(instrument: Instrument, mode: str | None = None) -> tuple[str, ...]:
    """The engines that run on a sheet when nobody asks for one (ENGINE_CANDIDATES_BY_INSTRUMENT, otherwise
    ENGINE_CANDIDATES_BY_FAMILY, otherwise Basic Pitch), the prior first; none for the drums, the percussion and the
    sheets without a mode. SwiftF0 follows a single pitch: in a polyphonic `mode` (the sheet's, or the one a measured
    section gets) it does not run."""
    mode = transcription_mode(instrument) if mode is None else mode
    if mode is None or mode in HITS_MODES:
        return ()
    engines = (ENGINE_CANDIDATES_BY_INSTRUMENT.get(instrument.id)
               or ENGINE_CANDIDATES_BY_FAMILY.get(transcription_family(instrument), (DEFAULT_ENGINE,)))
    return tuple(engine for engine in engines if mode == MONOPHONIC or engine != SWIFT_F0) or (DEFAULT_ENGINE,)


def transcription_engine(instrument: Instrument) -> str | None:
    """The prior engine of a sheet (the first of `engine_candidates`, what the queue and the jobs announce before the
    scores exist), `drum-hits` for the drums, `percussion-hits` for the percussion or None if there is no way."""
    mode = transcription_mode(instrument)
    if mode is None or mode in HITS_MODES:
        return mode
    return engine_candidates(instrument, mode)[0]


def can_be_section(instrument: Instrument, track: str) -> bool:
    """Whether the track can be a section of several voices even if its sheet is monophonic: the curated heads of the
    SECTION_FAMILIES families (the violin of a funk work is several violins). Its engine measures the polyphony
    (zapada.transcription.section_polyphony) before transcribing."""
    return (is_curated_unit(track) and transcription_mode(instrument) == MONOPHONIC
            and transcription_family(instrument) in SECTION_FAMILIES)


def section_mode(mode: str, polyphony: float | None, engine: str) -> str:
    """The mode of a track with its polyphony measured: a section goes with several voices, except with SwiftF0, which
    follows a single pitch."""
    if mode == MONOPHONIC and polyphony is not None and is_section(polyphony) and engine != SWIFT_F0:
        return POLYPHONIC
    return mode


def available_engines(instrument: Instrument) -> list[str]:
    """The engines that can transcribe a sheet (the part viewer's "Engine"): SwiftF0 follows a single pitch, so only on
    the monophonic ones; YourMT3, trained on bowed strings, only on that family; Basic Pitch and Transkun on all those
    with pitch. The drums, the percussion and sheets without a mode have none."""
    mode = transcription_mode(instrument)
    if mode is None or mode in HITS_MODES:
        return []
    return (([SWIFT_F0] if mode == MONOPHONIC else [])
            + ([YOURMT3] if transcription_family(instrument) == "bowed" else []) + [BASIC_PITCH, TRANSKUN])


def option_argument(arguments: list[str], option: str) -> str | None:
    """The value of an option in CLI arguments built with build_arguments (None if they do not have it)."""
    if option not in arguments:
        return None
    index = arguments.index(option) + 1
    return arguments[index] if index < len(arguments) else None


def instrument_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--instrument")


def engine_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--engine")


def requested_engines(arguments: list[str]) -> tuple[str, ...]:
    """The engines a transcribe-track job runs: the request with --engine, or the candidates of its sheet
    (`engine_candidates`, the prior first; none if the sheet is not in the catalog: the job fails right away with
    `instrument-unknown`)."""
    engine = engine_argument(arguments)
    if engine is not None:
        return (engine,)
    instrument_id = instrument_argument(arguments)
    try:
        instrument = load_catalog().get(instrument_id or UNKNOWN_INSTRUMENT_PROFILE)
    except InstrumentNotFoundError:
        return ()
    mode = transcription_mode(instrument)
    return (mode,) if mode in HITS_MODES else engine_candidates(instrument)


def requested_engine(arguments: list[str]) -> str | None:
    """The engine a transcribe-track job announces: the request with --engine or the prior of its sheet (None if the
    sheet is not in the catalog)."""
    engines = requested_engines(arguments)
    return engines[0] if engines else None


def transcription_resource(arguments: list[str]) -> Resource:
    """What a transcribe-track job competes for in the queue: the GPU if one of its engines is Transkun or YourMT3,
    otherwise the CPU."""
    return Resource.GPU if any(ENGINE_RESOURCES.get(engine) == Resource.GPU
                               for engine in requested_engines(arguments)) else Resource.CPU


def is_drum_track(track: str) -> bool:
    return track == DRUM_TRACK or track in stems.STEMS_FROM_DRUMS


def read_tracks_manifest(paths: WorkPaths) -> dict:
    """tracks.json as a dictionary; an empty one if the work has not transcribed tracks yet. One of an older format
    raises `outdated-format`."""
    path = paths.tracks_manifest_file
    if not path.is_file():
        return empty_tracks_manifest()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CodedError("tracks-manifest-unreadable", str(error), path=str(path)) from error
    if not isinstance(payload, dict):
        raise CodedError("tracks-manifest-unreadable", f"not an object: {type(payload).__name__}", path=str(path))
    check_format(payload, TRACKS_MANIFEST_VERSION, path)
    if not isinstance(payload.get("tracks"), dict):
        raise CodedError("tracks-manifest-unreadable", "tracks is not an object", path=str(path))
    return payload


def empty_tracks_manifest() -> dict:
    return {"version": TRACKS_MANIFEST_VERSION, "tracks": {}}


def read_current_tracks_manifest(paths: WorkPaths) -> dict:
    """tracks.json as the work shows it and as the step that writes it reads it: one of an older format has no
    decisions to keep and counts as empty (the step writes it again in the current format; until then the work shows
    its tracks as the separation left them and the Reprocess notice offers the step)."""
    try:
        return read_tracks_manifest(paths)
    except CodedError as error:
        if not is_outdated_format(error):
            raise
        LOGGER.info("Taking %s as empty until its step is made again: %s", paths.tracks_manifest_file, error)
        return empty_tracks_manifest()


def update_tracks_manifest(paths: WorkPaths, change: Callable[[dict], None]) -> None:
    """Reads tracks.json under its inter-process lock, applies `change` and writes it back atomically: the parts that
    transcribe-tracks runs in parallel threads, a transcribe-track subprocess and the app (a note choice) all update it,
    and none may lose another's entry."""
    with file_lock(paths.tracks_manifest_file):
        manifest = read_current_tracks_manifest(paths)
        change(manifest)
        write_text_atomically(paths.tracks_manifest_file, json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")


def record_track(paths: WorkPaths, track: str, entry: dict) -> None:
    """Adds or replaces the entry of one track in tracks.json; the others stay as they are."""
    update_tracks_manifest(paths, lambda manifest: manifest["tracks"].update({track: entry}))


def write_track_notes(path: Path, source: str, notes: list[dict], pitch_curve: dict | None) -> None:
    """A track's notes.json: the usual format, without pedal, plus the pitch curve if it is a voice."""
    payload = {"version": NOTES_VERSION, "source": source, "notes": [note_entry(note) for note in sort_notes(notes)],
               "pedal": []}
    if pitch_curve is not None:
        payload["pitch_curve"] = pitch_curve
    write_text_atomically(path, json.dumps(payload, ensure_ascii=False, indent=1))


def write_track_midi(path: Path, notes: list[dict], mode: str) -> None:
    """A track's .mid, with the same notes as its notes.json: fixed tempo of 120 quarter notes per minute like any
    `<source>.mid`, and the drums and the percussion on General MIDI's percussion channel 10."""
    write_midi_file(path, sort_notes(notes), [], channel=PERCUSSION_CHANNEL if mode in HITS_MODES else 0)


def build_arguments(work_root: Path, track: str, instrument_id: str | None, engine: str | None = None,
                    instrument_choice: str = CHOICE_USER) -> list[str]:
    """CLI arguments to enqueue the stage (the app's job queue uses them); without an engine, every candidate of the
    sheet and the automatic choice among them; without an instrument (None), an unknown one. `instrument_choice` says
    whether the sheet was chosen by the person or is the suggested one (it stays in tracks.json)."""
    return ([TRACK_TRANSCRIPTION_STAGE, str(work_root), "--track", track]
            + (["--instrument", instrument_id] if instrument_id is not None else [])
            + ["--instrument-choice", instrument_choice]
            + (["--engine", engine] if engine is not None else []))


def track_argument(arguments: list[str]) -> str | None:
    return option_argument(arguments, "--track")


def backup_track_outputs(paths: WorkPaths, track: str, now: datetime | None = None,
                         engines: tuple[str, ...] = ()) -> Path | None:
    """Before redoing a track: copies its notes, its .mid, the candidates of the engines being redone (`engines`) and
    tracks.json to backups/<date>-transcribe-track-<track>/ (a curated unit's slash as a hyphen), with their paths
    relative to the work. Returns the folder, or None if there was nothing. Raises OSError if the copy fails."""
    if not track_notes_file(paths, track).is_file():
        return None
    candidates = tuple(candidates_file(paths, track, engine) for engine in engines)
    files = [path for path in (track_notes_file(paths, track), track_midi_file(paths, track), *candidates,
                               paths.tracks_manifest_file) if path.is_file()]
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = paths.backups_dir / f"{stamp}-{TRACK_TRANSCRIPTION_STAGE}-{track.replace(UNIT_SEPARATOR, '-')}"
    for path in files:
        destination = target / path.relative_to(paths.root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return target
