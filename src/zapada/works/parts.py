"""Part menu, without interface: which parts a work has, with which instrument, whether they already have
notes and whether they can be transcribed.

A part is a separated track that can be shown with notes. Rules:

- Without separation, the work has a single part, `mix` (piano over the mix, stage transcribe-audio): the works imported
  before every work was separated.
- The separated piano uses its own stage (transcribe-piano-stem, source piano-stem).
- Solo instrument (`solo_part`): when, after the separation, a single part has real sound, the work is of that
  instrument alone and the part is transcribed from the original mix, not from its separated track (measured in
  docs/app.md, "Solo instrument": the mix gives the same notes or better). The piano alone is the `audio` source of
  the mix (stage transcribe-audio, Transkun as always); any other part with pitch keeps its track name and its stage,
  which read `audio.wav` (`Part.is_solo`). The drum kit alone keeps its 6 DrumSep pieces: its hits need them.
- Vocals show as their children (`lead_vocals`, `backing_vocals`) when they exist; otherwise as `vocals`.
- The drum kit is a single part, `drums`, even when separated into 6 tracks: its hits come from all of them together,
  and without those tracks it cannot be transcribed (`drums-not-separated`).
- A SW track the curation sent to Discarded is not listed; a silent child track (stems.is_child_stem_audible) is
  listed but not transcribed (`track-silent`).
- Drums the curation took for orchestral percussion are not split: the part is the whole track, with the timpani as
  suggested instrument (transcribed with pitch, not as hits).
- The instrument is the one the person chose (`instrument_choice` `user` in tracks.json); if it was the automatic
  suggestion (`suggested`), or the track was not transcribed, it is the current suggestion (by the track name or the
  curation). See resolve_instrument for entries without `instrument_choice`.
- The curated units of Other (curation.json: a saxophone, an organ, a family such as Winds) are parts after
  Other, with their key as track ("other/saxophone"), their name and the instrument the curation suggested (the
  generic one without it). They are transcribed from their file; if it is missing, `track-missing`.
- The lines of a section (Choir 1, Trumpet 2: zapada.transcription.section_split) go after their section, with their
  number and the section (and the section's curated unit, for its name). They are not transcribed alone
  (`track-is-line`): they come from transcribing the section.
- The tracks the person recorded (zapada.audio.takes) go last, named `take-<id>`, with their name and the instrument
  chosen for them. They are transcribed from the take that sounds; their notes count only while they came from that
  take (choosing another version leaves the track to transcribe again). Without a take, `recorded-track-empty`.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from zapada.audio.takes import RecordedTrack, TakesDocument, is_recorded_track, read_takes_document, take_path
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.separation import stems
from zapada.separation.curated_tracks import CuratedUnit, read_curated_tracks
from zapada.separation.stem_curation import StemCuration, is_stem_kept, read_stem_curation
from zapada.transcription.section_split import ORIGIN_SECTION_LINE
from zapada.transcription.track_notes import (
    CHOICE_SUGGESTED,
    CHOICE_USER,
    DRUM_TRACK,
    UNIT_SEPARATOR,
    read_tracks_manifest,
    track_notes_file,
    track_source,
)
from zapada.works.stages import PIANO_STEM_TRANSCRIPTION_STAGE, TRACK_TRANSCRIPTION_STAGE, TRANSCRIBE_AUDIO_STAGE
from zapada.works.work import MIX_NOTES_SOURCE, NOTE_SOURCE_ORDER, PIANO_STEM_SOURCE, WorkPaths, relative_work_path

MIX_PART = "mix"
PIANO_INSTRUMENT = "piano"
FALLBACK_INSTRUMENT = "roll"
PERCUSSION_INSTRUMENT = "timpani"
SUGGESTED_INSTRUMENTS = {
    "vocals": "tenor",
    "lead_vocals": "tenor",
    "backing_vocals": "choir",
    "drums": "drum-kit",
    "bass": "bass-4-string",
    "guitar": "guitar",
    "piano": PIANO_INSTRUMENT,
    "other": FALLBACK_INSTRUMENT,
}
REASON_SILENT = "track-silent"
REASON_DRUMS_NOT_SEPARATED = "drums-not-separated"
REASON_TRACK_MISSING = "track-missing"
REASON_LINE = "track-is-line"
REASON_AUDIO_MISSING = "audio-missing"
REASON_RECORDED_EMPTY = "recorded-track-empty"
GENERIC_FAMILY = "generic"
# Solo instrument (see the module): besides a single part with sound, a part counts as the only one when its
# separated track carries almost the whole mix (at least SOLO_DOMINANT_MIN_DB relative to it) and every other part
# sounds at least SOLO_LEAK_GAP_DB below. Measured on solo recordings (docs/app.md, "Solo instrument"): a solo guitar
# left a phantom bass at -16.8 dB from its low strings, with the guitar at -0.3 dB; in a band the loudest track is
# between -4 and -24 dB.
SOLO_DOMINANT_MIN_DB = -1.5
SOLO_LEAK_GAP_DB = 12.0


@dataclass(frozen=True, kw_only=True)
class Part:
    """A row of the Part menu. `reason` is the error code of why it cannot be transcribed (empty if it can); `stage` is
    the stage that transcribes it and `notes_source` the source of its notes (docs/formats.md). A curated unit carries
    its name (`name`), its catalog family (`family`) and the unit itself (`unit`), used to show its name in the current
    language; the tracks of stems.json leave them empty."""

    track: str
    suggested_instrument: str
    instrument: str
    notes_source: str
    has_notes: bool
    reason: str
    stage: str
    name: str = ""
    family: str = ""
    unit: CuratedUnit | None = None
    instrument_choice: str = CHOICE_SUGGESTED
    section: str = ""
    line: int = 0
    section_unit: CuratedUnit | None = None
    is_solo: bool = False

    @property
    def can_transcribe(self) -> bool:
        return not self.reason


def mix_part(paths: WorkPaths) -> Part:
    """The only part of a work without separation: the best notes there are of the mix."""
    source = next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), MIX_NOTES_SOURCE)
    return Part(track=MIX_PART, suggested_instrument=PIANO_INSTRUMENT, instrument=PIANO_INSTRUMENT, notes_source=source,
                has_notes=paths.notes_file(source).is_file(),
                reason="" if paths.audio_file.is_file() else REASON_AUDIO_MISSING, stage=TRANSCRIBE_AUDIO_STAGE)


def listed_tracks(manifest: stems.StemsManifest, curation: StemCuration | None = None) -> list[str]:
    """The tracks that are parts, in the order of stems.ALL_STEMS and then the unknown ones, without the SW tracks
    the curation sent to Discarded."""
    names = [stem.name for stem in manifest.stems
             if curation is None or stem.name not in stems.STEMS_FROM_MIX or curation.is_kept(stem.name)]
    hidden = set(stems.STEMS_FROM_DRUMS)
    if any(child in names for child in stems.STEMS_FROM_VOCALS):
        hidden.add("vocals")
    ordered = [name for name in stems.ALL_STEMS if name in names] + [name for name in names
                                                                      if name not in stems.ALL_STEMS]
    if DRUM_TRACK not in names and any(piece in names for piece in stems.STEMS_FROM_DRUMS):
        ordered.insert(0, DRUM_TRACK)
    return [name for name in ordered if name not in hidden]


def is_percussion_track(curation: StemCuration | None, track: str) -> bool:
    """The drums track holds orchestral percussion: it is transcribed whole, with pitch."""
    return track == DRUM_TRACK and curation is not None and curation.is_percussion


def transcribe_block_reason(manifest: stems.StemsManifest, track: str, curation: StemCuration | None = None) -> str:
    """Why a listed track cannot be transcribed (error code), or empty if it can: a silent child track, a SW track of
    a work not curated yet that is below the old silence level, or a drum kit not split into its pieces (the SW
    tracks in Discarded are not listed)."""
    entry = manifest.entry(track)
    if track in stems.STEMS_FROM_MIX:
        if entry is not None and curation is None and not is_stem_kept(manifest, None, track):
            return REASON_SILENT
    elif entry is not None and not stems.is_child_stem_audible(manifest, track):
        return REASON_SILENT
    if (track == DRUM_TRACK and not is_percussion_track(curation, track)
            and any(manifest.entry(piece) is None for piece in stems.STEMS_FROM_DRUMS)):
        return REASON_DRUMS_NOT_SEPARATED
    return ""


def resolve_instrument(entry: dict, suggested: str) -> tuple[str, str]:
    """The instrument of a part and who chose it, from its tracks.json entry and the current suggestion: the one the
    person chose (`user`) stays; the automatic one (`suggested`) follows today's suggestion. An entry without
    `instrument_choice` (written before that field existed) keeps its instrument, except the generic one when a
    specific one is suggested: nobody picks the roll on purpose if the track has an instrument of its own."""
    recorded = str(entry.get("instrument") or "")
    choice = entry.get("instrument_choice")
    if not recorded or choice == CHOICE_SUGGESTED:
        return suggested, CHOICE_SUGGESTED
    if choice != CHOICE_USER and recorded in (FALLBACK_INSTRUMENT, suggested):
        return suggested, CHOICE_SUGGESTED
    return recorded, CHOICE_USER


def track_part(paths: WorkPaths, manifest: stems.StemsManifest, transcribed: dict, track: str,
               curation: StemCuration | None = None) -> Part:
    suggested = (PERCUSSION_INSTRUMENT if is_percussion_track(curation, track)
                 else SUGGESTED_INSTRUMENTS.get(track, FALLBACK_INSTRUMENT))
    reason = transcribe_block_reason(manifest, track, curation)
    if track == stems.PIANO_STEM:
        has_notes = paths.notes_file(PIANO_STEM_SOURCE).is_file()
        return Part(track=track, suggested_instrument=suggested, instrument=suggested, notes_source=PIANO_STEM_SOURCE,
                    has_notes=has_notes, reason=reason,
                    stage=PIANO_STEM_TRANSCRIPTION_STAGE)
    instrument, choice = resolve_instrument(transcribed.get(track, {}), suggested)
    return Part(track=track, suggested_instrument=suggested, instrument=instrument, notes_source=track_source(track),
                has_notes=track_notes_file(paths, track).is_file(), reason=reason,
                stage=TRACK_TRANSCRIPTION_STAGE, instrument_choice=choice)


def unit_part(paths: WorkPaths, transcribed: dict, unit: CuratedUnit) -> Part:
    suggested = unit.instrument or FALLBACK_INSTRUMENT
    instrument, choice = resolve_instrument(transcribed.get(unit.key, {}), suggested)
    reason = "" if (paths.stems_dir / unit.file).is_file() else REASON_TRACK_MISSING
    return Part(track=unit.key, suggested_instrument=suggested, instrument=instrument,
                notes_source=track_source(unit.key), has_notes=track_notes_file(paths, unit.key).is_file(),
                reason=reason, stage=TRACK_TRANSCRIPTION_STAGE, name=unit.name, family=unit.family,
                unit=unit, instrument_choice=choice)


def available_parts(work_root: Path) -> list[Part]:
    """The parts of the work for the Part menu, with the solo one marked (`solo_part`) and the recorded tracks last:
    they are the person's takes, not the song's, so they never decide whether the work is a solo instrument. Raises
    CodedError if tracks.json or curation.json are broken. A `mode` that work.json may still bring (works imported
    when the import asked for piano solo, band or orchestra) is not read: every separated work lists its tracks."""
    paths = WorkPaths(Path(work_root))
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return [mix_part(paths)]
    transcribed = read_tracks_manifest(paths)["tracks"]
    curation = read_stem_curation(paths.curation_file)
    parts = [track_part(paths, manifest, transcribed, track, curation)
             for track in listed_tracks(manifest, curation)]
    curated = read_curated_tracks(paths.curation_file)
    if curated is not None:
        units = [unit_part(paths, transcribed, unit) for unit in curated.all_units()]
        after = next((index + 1 for index, part in enumerate(parts) if part.track == stems.OTHERS_STEM), len(parts))
        parts = parts[:after] + units + parts[after:]
    parts = with_lines(paths, parts, transcribed)
    solo = solo_part(parts, curation)
    recorded = recorded_parts(paths, read_takes_document(paths), transcribed)
    return [*(as_solo(paths, part) if part is solo else part for part in parts), *recorded]


def mix_stem_of(track: str) -> str:
    """The SW track a part comes from: the parent of a child track (lead vocals, a drum piece) or of a curated unit of
    Other, otherwise the track itself."""
    if UNIT_SEPARATOR in track:
        return track.split(UNIT_SEPARATOR, 1)[0]
    return next((parent for parent, children in stems.STEM_CHILDREN.items() if track in children), track)


def sounding_parts(parts: list[Part]) -> list[Part]:
    """The parts with something to transcribe, as transcribe-tracks reads them: without the lines of a section (they
    come from it), without Other when its curated units already cover it and without the recorded tracks (they are
    the person's, transcribed on request)."""
    has_units = any(part.unit is not None for part in parts)
    return [part for part in parts if part.can_transcribe and not part.line and not is_recorded_track(part.track)
            and not (has_units and part.track == stems.OTHERS_STEM)]


def solo_part(parts: list[Part], curation: StemCuration | None) -> Part | None:
    """The part of a solo instrument, or None if the work has several (see the module and SOLO_DOMINANT_MIN_DB). The
    levels are those the curation measured for each SW track against the mix."""
    sounding = sounding_parts(parts)
    if len(sounding) == 1:
        return sounding[0]
    if len(sounding) < 2 or curation is None:
        return None
    levels = {part.track: curation.levels.get(mix_stem_of(part.track)) for part in sounding}
    if any(level is None for level in levels.values()):
        return None
    dominant_level = max(levels.values())
    dominant = [part for part in sounding if levels[part.track] == dominant_level]
    others = [part for part in sounding if mix_stem_of(part.track) != mix_stem_of(dominant[0].track)]
    if (len(dominant) != 1 or dominant_level < SOLO_DOMINANT_MIN_DB
            or any(levels[part.track] > dominant_level - SOLO_LEAK_GAP_DB for part in others)):
        return None
    return dominant[0]


def as_solo(paths: WorkPaths, part: Part) -> Part:
    """The solo part, read from the mix: the piano becomes the `audio` source of transcribe-audio (Transkun over the
    mix); another part keeps its track and stage, which read audio.wav because of `is_solo`."""
    if part.track != stems.PIANO_STEM:
        return replace(part, is_solo=True)
    return replace(part, notes_source=MIX_NOTES_SOURCE, has_notes=paths.notes_file(MIX_NOTES_SOURCE).is_file(),
                   stage=TRANSCRIBE_AUDIO_STAGE, is_solo=True)


def find_solo_part(work_root: Path) -> Part | None:
    """The solo part of a work, or None if it has several or is not separated."""
    return next((part for part in available_parts(work_root) if part.is_solo), None)


def instrument_family(instrument_id: str) -> str:
    """The catalog family of an instrument (its color in the lanes), or the generic one if the catalog lacks it."""
    try:
        return load_catalog().get(instrument_id).family
    except InstrumentNotFoundError:
        return GENERIC_FAMILY


def recorded_parts(paths: WorkPaths, document: TakesDocument, transcribed: dict) -> list[Part]:
    """A part per recorded track, in the order they were added."""
    return [recorded_part(paths, document, track, transcribed.get(track.term, {})) for track in document.tracks]


def recorded_part(paths: WorkPaths, document: TakesDocument, track: RecordedTrack, entry: dict) -> Part:
    """A recorded track as a part: its notes count if they were transcribed from the take that sounds now."""
    take = document.active_take(track)
    instrument = track.instrument or FALLBACK_INSTRUMENT
    family = instrument_family(instrument)
    if take is None:
        return Part(track=track.term, suggested_instrument=instrument, instrument=instrument,
                    notes_source=track_source(track.term), has_notes=False, reason=REASON_RECORDED_EMPTY,
                    stage=TRACK_TRANSCRIPTION_STAGE, name=track.name, family=family, instrument_choice=CHOICE_USER)
    reason = "" if take_path(paths, take).is_file() else REASON_TRACK_MISSING
    sounding_file = relative_work_path(paths.root, take_path(paths, take))
    is_from_take = sounding_file in entry.get("origin", {}).get("files", [])
    return Part(track=track.term, suggested_instrument=instrument, instrument=instrument,
                notes_source=track_source(track.term),
                has_notes=is_from_take and track_notes_file(paths, track.term).is_file(), reason=reason,
                stage=TRACK_TRANSCRIPTION_STAGE, name=track.name, family=family, instrument_choice=CHOICE_USER)


def line_parts(paths: WorkPaths, section: Part, transcribed: dict) -> list[Part]:
    """The lines of a section in tracks.json, from the highest to the lowest."""
    lines = sorted((entry["origin"]["line"], track) for track, entry in transcribed.items()
                   if isinstance(entry, dict) and entry.get("origin", {}).get("kind") == ORIGIN_SECTION_LINE
                   and entry["origin"].get("section") == section.track)
    return [Part(track=track, suggested_instrument=section.instrument, instrument=section.instrument,
                 notes_source=track_source(track), has_notes=track_notes_file(paths, track).is_file(),
                 reason=REASON_LINE, stage=TRACK_TRANSCRIPTION_STAGE, family=section.family,
                 instrument_choice=section.instrument_choice, section=section.track, line=line,
                 section_unit=section.unit)
            for line, track in lines]


def section_line_parts(parts: list[Part], section: Part | None) -> list[Part]:
    """The lines with notes of the part if it is a split section (highest first); otherwise none."""
    if section is None or section.line:
        return []
    return [part for part in parts if part.section == section.track and part.has_notes]


def with_lines(paths: WorkPaths, parts: list[Part], transcribed: dict) -> list[Part]:
    """The parts with the lines of each section right after it."""
    listed = []
    for part in parts:
        listed.append(part)
        listed.extend(line_parts(paths, part, transcribed))
    return listed
