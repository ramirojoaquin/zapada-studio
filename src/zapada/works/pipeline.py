"""Steps of a work's pipeline: their order, their dependencies and their state read from the files (docs/formats.md).

This is the only place of the dependency graph: the app uses it to "run what is missing", to explain why a step cannot
run yet and to know what a redo replaces. The state always comes from the disk (which outputs exist and their dates),
never from what the app remembers; "running" and "failed" are added by the app from its queue.
"""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

from zapada import formats
from zapada.errors import CodedError
from zapada.lyrics.document import LYRICS_LANGUAGE_KEY, read_fixed_language, read_lyrics_language
from zapada.separation import percussion_tracks, stem_curation, stems
from zapada.singing.availability import NOTES_SOURCE as SUNG_NOTES_SOURCE
from zapada.singing.availability import SUNG_TRACK
from zapada.singing.phonemizers import phonemizer_for
from zapada.works import input_fingerprints
from zapada.works.media import MediaKind
from zapada.works.stages import (
    ANALYZE_STAGE,
    BEATS_STAGE,
    CHORDS_STAGE,
    CURATE_STEMS_STAGE,
    EXPORT_AUDIO_STAGE,
    EXPORT_SCORE_STAGE,
    EXPORT_VIDEO_STAGE,
    EXPORT_WORK_STAGE,
    FETCH_STAGE,
    IMPORT_SCORE_STAGE,
    LYRICS_STAGE,
    MIX_PROXY_STAGE,
    PIANO_STEM_TRANSCRIPTION_STAGE,
    SCORE_STAGE,
    SEPARATE_DRUMS_STAGE,
    SEPARATE_OTHERS_STAGE,
    SEPARATE_STEMS_STAGE,
    SEPARATE_VOCALS_STAGE,
    SING_LYRICS_STAGE,
    STRUCTURE_STAGE,
    TRACK_TRANSCRIPTION_STAGE,
    TRACKS_ANALYSIS_STAGE,
    TRACKS_TRANSCRIPTION_STAGE,
    Resource,
)
from zapada.works.work import (
    AUDIO_FILE_NAME,
    NOTE_SOURCE_ORDER,
    PIANO_STEM_SOURCE,
    SCORE_NOTE_SOURCES,
    WorkPaths,
    read_work_document,
    update_work_document,
)

LOGGER = logging.getLogger(__name__)

# Milestone fetch announces (event "ready") once audio.wav is complete: the steps that only read the audio can run.
AUDIO_MILESTONE = "audio"


class StageStatus(Enum):
    DONE = "done"
    MISSING = "missing"
    OUTDATED = "outdated"
    NOT_APPLICABLE = "not-applicable"


# Why a done step became outdated without any input file changing: the lyrics were made in another language than the
# one work.json asks for.
OUTDATED_LYRICS_LANGUAGE = "lyrics-language-changed"
# Why a done step is outdated without any input file changing: an output of it has a format this version no longer
# reads (docs/formats.md, "Format versions"). The step writes it again from its inputs.
OUTDATED_FORMAT = "format-changed"
# Why done chords are outdated: they were read from the audio alone (the notes of the parts failed or were cancelled)
# and now the notes of a part exist, so they are read again from both.
OUTDATED_CHORDS_AUDIO_ONLY = "chords-audio-only"
# Why a done step is outdated without any input file changing: its output was made by an older version of the step (or
# by one that left no record, `zapada.works.step_versions`), or a split skipped its model for a reason this version
# no longer has (the drums of 0.3.6 and before were not split as percussion: `is_split_from_older_version`).
OUTDATED_STEP_VERSION = "step-version-changed"
# transcribe-tracks: a track was renamed to an instrument transcribed by another engine (or given its own name back),
# so its notes were made for the wrong kind of instrument (zapada.transcription.tracks_transcription.has_other_engine).
OUTDATED_TRACK_INSTRUMENT = "track-instrument-changed"


@dataclass(frozen=True)
class Stage:
    """A step of the pipeline; its id is the CLI command (zapada-studio). `needs_only_audio`: of `fetch` it only needs
    audio.wav (the AUDIO_MILESTONE), not the whole work, so it can start while fetch goes on with the video.
    `is_on_demand`: it never runs by itself (not at import, not in "run what is missing"); the user asks for it where
    its result is used, so while it is missing it is not pending work. `runs_after`: steps that bring it a later piece
    of its input (they are among its FOLLOW_UP_TRIGGERS) without being required: when one of them is ahead of it in
    the queue for the same work, it waits for it, so it reads its whole input once instead of running twice."""

    id: str
    requires: tuple[str, ...] = ()
    is_in_remaining: bool = True
    is_on_demand: bool = False
    weight: float = 1.0
    resource: Resource = Resource.CPU
    needs_only_audio: bool = False
    runs_after: tuple[str, ...] = ()


# The whole separation of a work: the 6 tracks and their curation, the vocals, the drums and "other" with its
# curation.
SEPARATION_STAGES = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE,
                     SEPARATE_OTHERS_STAGE)
# The separations that run after the curation, each one giving some parts their final track (docs/app.md, "Order"):
# the bass, the guitar and the piano are final once curate-stems kept them (the curation of "other" folds heads into
# a mix of its own, never into the track a part is transcribed from); the lead and backing vocals come from
# separate-vocals, the drum kit from separate-drums and the units of "other" from separate-others. A part is
# transcribed as soon as its own separation is done (zapada.transcription.tracks_transcription).
PART_SEPARATION_STAGES = (SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE, SEPARATE_OTHERS_STAGE)
# The steps that transcribe what the separation gives: the lyrics and the notes. On the queue's AI resource they never
# start while a separation of their own work is running or can start (separation first, docs/app.md, "Order";
# JobQueue._is_held_for_separation).
TRANSCRIPTION_STAGES = (LYRICS_STAGE, TRACKS_TRANSCRIPTION_STAGE, PIANO_STEM_TRANSCRIPTION_STAGE,
                        TRACK_TRANSCRIPTION_STAGE)

STAGES: tuple[Stage, ...] = (
    Stage(FETCH_STAGE, is_in_remaining=False, weight=4),
    Stage(SEPARATE_STEMS_STAGE, requires=(FETCH_STAGE,), weight=8, resource=Resource.GPU, needs_only_audio=True),
    # The spectrogram of the full mix: it only reads audio.wav, so it can run before the separation.
    Stage(ANALYZE_STAGE, requires=(FETCH_STAGE,), weight=1, needs_only_audio=True),
    # The beats of the audio (Beat This), the one beat source of the metronome and the score: early among the remaining
    # steps, so the metronome follows the song soon and the score reuses them (until then the metronome offers
    # "Detect the beat").
    Stage(BEATS_STAGE, requires=(FETCH_STAGE,), weight=1, resource=Resource.GPU, needs_only_audio=True),
    # Which SW tracks stay and whether the drums are a drum kit decide what the next separations run (CPU, seconds).
    Stage(CURATE_STEMS_STAGE, requires=(SEPARATE_STEMS_STAGE,), weight=1, needs_only_audio=True),
    Stage(SEPARATE_VOCALS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=10, resource=Resource.GPU,
          needs_only_audio=True),
    # The lyrics only need the lead vocals, but as a transcription on the GPU they wait for the rest of the
    # separation of the work (TRANSCRIPTION_STAGES).
    Stage(LYRICS_STAGE, requires=(SEPARATE_VOCALS_STAGE,), weight=2, resource=Resource.GPU),
    Stage(SEPARATE_DRUMS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=5, resource=Resource.GPU,
          needs_only_audio=True),
    # The longest part of the separation goes last.
    Stage(SEPARATE_OTHERS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=20, resource=Resource.GPU,
          needs_only_audio=True),
    # The spectrogram of every separated track (docs/formats.md, "analysis/tracks/<track>/cqt.json"): CPU only,
    # seconds. It computes only the tracks whose spectrogram is missing or was made from other audio, so it runs as
    # soon as the curation gives the first tracks (alongside the next GPU separation), again after each step that adds
    # or rewrites tracks (TRACK_SPECTROGRAM_TRIGGERS), and when a curation changes the tracks (see WorkView).
    Stage(TRACKS_ANALYSIS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=2),
    # The notes of every part, as each part's track becomes final (PART_SEPARATION_STAGES): it starts with the
    # curation (bass, guitar, piano) and runs again after each later separation for the parts it gave
    # (pipeline.FOLLOW_UP_TRIGGERS, TaskSession).
    Stage(TRACKS_TRANSCRIPTION_STAGE, requires=(CURATE_STEMS_STAGE,), weight=6, resource=Resource.GPU),
    # The separated piano alone, to redo it: the pipeline transcribes it inside transcribe-tracks, with the same
    # engine and the same files. Its track is final after the curation.
    Stage(PIANO_STEM_TRANSCRIPTION_STAGE, requires=(CURATE_STEMS_STAGE,), is_in_remaining=False, weight=4,
          resource=Resource.GPU),
    # The score draft is made on demand: when the user opens the staff viewer or exports the score (ScoreActions).
    Stage(SCORE_STAGE, requires=(TRACKS_TRANSCRIPTION_STAGE,), is_in_remaining=False, is_on_demand=True, weight=3),
    Stage(IMPORT_SCORE_STAGE, requires=(FETCH_STAGE,), is_in_remaining=False, weight=3),
    # Harmony and form (docs/formats.md, "analysis/chords.json" and "analysis/structure.json"): they are cheap and do
    # not use the GPU, so they belong to "run what is missing" (the multitrack ruler also asks for them). The chords
    # fuse the harmonic mix of the separated tracks with the notes of the accompaniment and the bass, so they need the
    # curation that says which tracks stayed (the zapada-studio chords command alone still reads the whole mix if the
    # separation is missing). separate-others saves the voice and percussion heads of "other", which the harmonic mix
    # takes out, and transcribe-tracks the notes of the parts: queued with them, the chords wait for them
    # (`runs_after`) without needing them. If the transcription fails or is cancelled the chords are read from the
    # audio alone, chords.json says so (`audio_only`) and they are outdated as soon as the notes exist. When those steps
    # or the beats run later, the chords run again (FOLLOW_UP_TRIGGERS). The sections read the chords and the lyrics,
    # and wait for the lyrics the same way.
    Stage(CHORDS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=1,
          runs_after=(SEPARATE_OTHERS_STAGE, TRACKS_TRANSCRIPTION_STAGE)),
    Stage(STRUCTURE_STAGE, requires=(CHORDS_STAGE,), weight=1, needs_only_audio=True, runs_after=(LYRICS_STAGE,)),
    # The lyrics sung by the synthetic voice over the lead vocals notes (docs/formats.md, "Sung lyrics"): on demand,
    # from the lead vocals' source control or chosen at import (work.json `is_singing_wanted`). On the processor.
    Stage(SING_LYRICS_STAGE, requires=(LYRICS_STAGE, TRACKS_TRANSCRIPTION_STAGE), is_in_remaining=False,
          is_on_demand=True, weight=4),
)
STAGES_BY_ID = {stage.id: stage for stage in STAGES}
# Steps that add or rewrite tracks of the mixer (the separation, and the section lines transcribe-tracks splits): when
# one of them ends, the spectrograms of the new tracks are computed (analyze-tracks again, which only computes what is
# missing or outdated; see TaskSession).
# Steps that work track by track and are not finished while a separation that adds tracks is pending.
PER_SEPARATION_STAGES = (TRACKS_TRANSCRIPTION_STAGE, TRACKS_ANALYSIS_STAGE)
TRACK_SPECTROGRAM_TRIGGERS = (*SEPARATION_STAGES, TRACKS_TRANSCRIPTION_STAGE)
# Steps whose inputs arrive in pieces, with the steps that bring a new piece: when a trigger of an action ends well,
# the step of that action runs again once it is not active, if something of it is still missing or outdated
# (`needs_follow_up`, TaskSession.refresh_follow_ups). The spectrograms follow the tracks, the notes follow the parts
# of each separation, the chords follow the heads of "other", the notes of the parts and the beats, and the sections
# follow the lyrics and the chords.
FOLLOW_UP_TRIGGERS: dict[str, tuple[str, ...]] = {
    TRACKS_ANALYSIS_STAGE: TRACK_SPECTROGRAM_TRIGGERS,
    TRACKS_TRANSCRIPTION_STAGE: PART_SEPARATION_STAGES,
    CHORDS_STAGE: (SEPARATE_OTHERS_STAGE, TRACKS_TRANSCRIPTION_STAGE, BEATS_STAGE),
    STRUCTURE_STAGE: (LYRICS_STAGE, CHORDS_STAGE),
}
# On-demand steps are requested from the open work, stay out of "run what is missing" and get a row at the end of the
# jobs panel once the queue had one of the work. The queue needs to know what they wait for: transcribing one track
# (docs/formats.md, "Notes per track") reads the separated tracks; the mix proxy and the exports wait for nothing (they
# use what the work already has).
ON_DEMAND_STAGES: tuple[Stage, ...] = (
    Stage(MIX_PROXY_STAGE, is_in_remaining=False),
    # A single track asked by the person: the queue cannot tell which separation gives that track, so it waits for
    # the whole separation.
    Stage(TRACK_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False, weight=2),
    Stage(EXPORT_VIDEO_STAGE, is_in_remaining=False),
    Stage(EXPORT_AUDIO_STAGE, is_in_remaining=False),
    Stage(EXPORT_WORK_STAGE, is_in_remaining=False),
    Stage(EXPORT_SCORE_STAGE, is_in_remaining=False),
)
ON_DEMAND_STAGES_BY_ID = {stage.id: stage for stage in ON_DEMAND_STAGES}


def find_stage(stage: str) -> Stage | None:
    """The definition of a pipeline or on-demand step; None if it is neither."""
    return STAGES_BY_ID.get(stage) or ON_DEMAND_STAGES_BY_ID.get(stage)


def dependent_stages(stage: str) -> set[str]:
    """Steps of the pipeline that need `stage` (directly or indirectly): if `stage` does not finish, the score has
    nowhere to take the notes from and must not run."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {other.id for other in STAGES
                    if set(other.requires) & frontier and other.id not in found}
        found |= frontier
    return found


def downstream_stages(stage: str) -> set[str]:
    """Steps that read what `stage` gives, directly or indirectly: those that require it and those that follow its new
    results (FOLLOW_UP_TRIGGERS: the sections follow the lyrics). Redoing `stage` leaves them outdated."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {other.id for other in STAGES if other.id not in found
                    and frontier & {*other.requires, *FOLLOW_UP_TRIGGERS.get(other.id, ())}}
        found |= frontier
    found.discard(stage)
    return found


def direct_upstream_stages(stage: str) -> set[str]:
    """Steps whose output `stage` reads straight away: what it requires and what brings it new results
    (FOLLOW_UP_TRIGGERS)."""
    definition = STAGES_BY_ID[stage]
    return {*definition.requires, *FOLLOW_UP_TRIGGERS.get(stage, ())}


def prerequisite_stages(stage: str) -> set[str]:
    """Steps that `stage` needs directly or indirectly."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {required for current in frontier if (definition := find_stage(current)) is not None
                    for required in definition.requires
                    if required not in found}
        found |= frontier
    return found


def import_steps(kind: MediaKind) -> list[str]:
    """Steps queued when importing a work, besides fetch: a MIDI or score work already brings its notes, so nothing is
    transcribed and only the spectrogram of its mix is made (the score is made on demand). A recording is separated
    first; the spectrogram of the full mix and the beat only read audio.wav, so they run alongside, and the metronome
    follows the song from the start. What follows the curation of the separation (the other separations, the
    spectrograms of the separated tracks, the lyrics, the notes, the chords and the sections) is queued by the import
    according to its result (`steps_after_separation`, ImportSession), not by this list."""
    if kind in (MediaKind.SCORE, MediaKind.MIDI):
        return [ANALYZE_STAGE]
    return [*MIX_SEPARATION_STEPS, ANALYZE_STAGE, BEATS_STAGE]


# What the "Separate instruments" action runs on a work without separated tracks, in the order of an import. Every
# separation takes the GPU before the lyrics and the notes of its work (TRANSCRIPTION_STAGES); the spectrograms of the
# tracks run on the CPU beside it with the tracks already there and again as each separation ends
# (FOLLOW_UP_TRIGGERS); the chords wait for "other" and the notes, and the sections for the lyrics and the chords
# (`runs_after`).
SEPARATION_STEPS = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, LYRICS_STAGE,
                    SEPARATE_DRUMS_STAGE, SEPARATE_OTHERS_STAGE, TRACKS_ANALYSIS_STAGE, TRACKS_TRANSCRIPTION_STAGE,
                    CHORDS_STAGE, STRUCTURE_STAGE)
# What separates the mix; what follows depends on the curation (`steps_after_separation`).
MIX_SEPARATION_STEPS = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE)


def separation_steps(wants_lyrics: bool = True, wants_others: bool = True) -> list[str]:
    """SEPARATION_STEPS without the lyrics if the work declined them at import, and without "other" if the work left
    it on demand."""
    return [stage for stage in SEPARATION_STEPS
            if (wants_lyrics or stage != LYRICS_STAGE) and (wants_others or stage != SEPARATE_OTHERS_STAGE)]


def is_video_wanted(document: dict) -> bool:
    """Whether the video was requested at import (work.json `is_video_wanted`; without the key, yes)."""
    return document.get("is_video_wanted", True) is not False


def is_lyrics_wanted(document: dict) -> bool:
    """Whether transcribing the lyrics was requested at import (work.json `is_lyrics_wanted`; without the key, yes)."""
    return document.get("is_lyrics_wanted", True) is not False


def is_others_separation_wanted(document: dict) -> bool:
    """Whether "other" is split into its instruments during the import (work.json `is_others_separation_wanted`;
    without the key, yes). On a machine without a GPU the person can leave it on demand: it is the longest step
    there."""
    return document.get("is_others_separation_wanted", True) is not False


def is_singing_wanted(document: dict) -> bool:
    """Whether singing the lyrics with the synthetic voice was requested at import (work.json `is_singing_wanted`;
    without the key, no: it is made on demand)."""
    return document.get("is_singing_wanted", False) is True


def is_declined_stage(stage: str, document: dict) -> bool:
    """A step the person left out at import: the lyrics they did not want, or "other" left on demand. It is neither
    missing for "Complete missing steps" nor waited for; the Steps panel offers it with its own button."""
    return ((stage == LYRICS_STAGE and not is_lyrics_wanted(document))
            or (stage == SEPARATE_OTHERS_STAGE and not is_others_separation_wanted(document)))


def steps_after_separation(paths: WorkPaths, wants_lyrics: bool = True, wants_singing: bool = False) -> list[str]:
    """What follows curate-stems: splitting the vocals (with their lyrics) and the drums, each only if its track
    stayed (a drum kit, for DrumSep); "other" with its curation, the longest separation; the spectrograms of the
    separated tracks and the notes of every part (or of the solo instrument, from the mix), which run again as each
    separation ends; and the chords, after "other", and the sections, after the lyrics and the chords. The lyrics and
    the notes on the GPU wait for every separation (SEPARATION_STEPS). The score is made on demand. With the lyrics
    declined at import (`wants_lyrics` false) they are not queued, and neither is "other" if the work left it on
    demand. The sung lyrics (`wants_singing`, with the lyrics) go last: they wait for the lyrics and the notes."""
    snapshot = read_work_snapshot(paths)
    candidates = [SEPARATE_VOCALS_STAGE, *([LYRICS_STAGE] if wants_lyrics else []), SEPARATE_DRUMS_STAGE,
                  SEPARATE_OTHERS_STAGE, TRACKS_ANALYSIS_STAGE, TRACKS_TRANSCRIPTION_STAGE, CHORDS_STAGE,
                  STRUCTURE_STAGE, *([SING_LYRICS_STAGE] if wants_lyrics and wants_singing else [])]
    states = {stage: derive_stage_state(paths, stage, snapshot=snapshot) for stage in candidates}
    return [stage for stage in candidates
            if states[stage].status != StageStatus.NOT_APPLICABLE and not states[stage].is_declined]


def held_after_separation(paths: WorkPaths) -> dict[str, str]:
    """The steps `steps_after_separation` leaves out that the person must still see, with the reason: the split of the
    drums (DrumSep) when the drums are in Discarded or wait for the answer "drum kit or percussion?".
    A step that vanished from the import dialog without a word looked like a bug."""
    snapshot = read_work_snapshot(paths)
    state = derive_stage_state(paths, SEPARATE_DRUMS_STAGE, snapshot=snapshot)
    if state.status != StageStatus.NOT_APPLICABLE or state.reason not in HELD_DRUMS_REASONS:
        return {}
    return {SEPARATE_DRUMS_STAGE: state.reason}


@dataclass(frozen=True)
class StageState:
    stage: str
    status: StageStatus
    produced_at: datetime | None = None
    outputs: tuple[Path, ...] = ()
    newer_input: Path | None = None
    note_source: str = ""
    is_provided: bool = False
    reason: str = ""
    outdated_reason: str = ""
    is_declined: bool = False


@dataclass(frozen=True)
class WorkSnapshot:
    """What the state of every step reads besides file dates, read once so all the steps see the same moment:
    work.json, the separation manifest, the curation of the SW tracks and whether curation.json has the curation of
    "other" (separate-others ran)."""

    document: dict
    manifest: stems.StemsManifest | None
    stem_curation: stem_curation.StemCuration | None = None
    has_others_curation: bool = False
    # The DrumSep tracks of percussion drums (percussion.json): None when the drums were not split as percussion.
    percussion_tracks: percussion_tracks.PercussionTracks | None = None


def read_work_snapshot(paths: WorkPaths) -> WorkSnapshot:
    document = read_work_document(paths)
    curation_document = stem_curation.read_curation_document_or_none(paths.curation_file)
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    return WorkSnapshot(document, manifest, stem_curation.read_stem_curation_or_none(paths.curation_file),
                        curation_document is not None and "heads" in curation_document,
                        percussion_tracks.read_percussion_tracks_or_none(paths.percussion_tracks_file))


def pending_separation_stages(paths: WorkPaths, snapshot: WorkSnapshot | None = None) -> set[str]:
    """The separations that will still give parts their final track (PART_SEPARATION_STAGES): all of them before the
    curation, then those that apply to the work and never ran (an outdated one already gave its tracks). One the work
    leaves on demand (`is_declined`) is not waited for: the track it would split is the final one until the person
    asks for it."""
    snapshot = snapshot or read_work_snapshot(paths)
    if snapshot.manifest is None or snapshot.stem_curation is None:
        return set(PART_SEPARATION_STAGES)
    pending = set()
    for stage in PART_SEPARATION_STAGES:
        state = derive_stage_state(paths, stage, snapshot=snapshot)
        if state.status == StageStatus.MISSING and not state.is_declined:
            pending.add(stage)
    return pending


def score_source(paths: WorkPaths) -> str:
    """The source `score` uses without an argument: the first one with notes, in the same order as score_cli."""
    return next((source for source in NOTE_SOURCE_ORDER if paths.notes_file(source).is_file()), "")


def default_score_source(paths: WorkPaths) -> str:
    """The source whose score a work shows: `score_source`, or the first of the order while it has no notes yet."""
    return score_source(paths) or NOTE_SOURCE_ORDER[0]


def imported_score_source(paths: WorkPaths) -> str:
    """The notes source of the imported score: "notation" if it came as digital notation, "omr" if it was recognized
    (also the default while there is neither)."""
    return next((source for source in SCORE_NOTE_SOURCES if paths.score_file(source, "musicxml").is_file()),
                SCORE_NOTE_SOURCES[-1])


def score_track_inputs(paths: WorkPaths) -> list[Path]:
    """The notes and hands of the transcribed tracks (`track-*`): the score has one part per track, so it is redone
    when any of them is transcribed again. Files that do not exist do not count."""
    midi = paths.midi_dir
    return [*sorted(midi.glob("track-*.notes.json")), *sorted(midi.glob("track-*.hands.json"))]


def stage_files(paths: WorkPaths, stage: str) -> tuple[list[Path], list[Path]]:
    """(outputs, inputs) of a step; the first output is the one that says whether the step is done."""
    if stage == FETCH_STAGE:
        return [paths.work_file, paths.find_original() or paths.video_dir / "original.mkv", paths.audio_file], []
    if stage == ANALYZE_STAGE:
        return [paths.analysis_dir / "cqt.json", *sorted(paths.analysis_dir.glob("cqt-*.png"))], [paths.audio_file]
    if stage == SCORE_STAGE:
        source = default_score_source(paths)
        outputs = [paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.tempo_file(source)]
        return outputs, [paths.notes_file(source), paths.hands_file(source), *score_track_inputs(paths),
                         paths.lyrics_file]
    if stage == SEPARATE_STEMS_STAGE or stage in SPLIT_STAGES:
        return [paths.stems_manifest_file], [paths.audio_file]
    if stage == CURATE_STEMS_STAGE:
        # Its inputs are the 6 tracks and not stems.json, which separate-vocals and separate-drums rewrite after it.
        return ([paths.stems_dir / stem_curation.FEATURES_FILE_NAME, paths.curation_file],
                [paths.audio_file, *(paths.stem_file(name) for name in stems.STEMS_FROM_MIX)])
    if stage == TRACKS_ANALYSIS_STAGE:
        return track_analysis_files(paths)
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        # Imported here: the parts of a work come from the curation of the separation, whose modules load SciPy, and
        # reading the state of the steps (the app's jobs panel, every CLI step) must stay light.
        # Its inputs are compared part by part (`changed_part_inputs`), not here: a separation that adds the tracks of
        # some parts does not outdate the notes of the others.
        from zapada.transcription.tracks_transcription import expected_notes_files
        return expected_notes_files(paths), []
    if stage == LYRICS_STAGE:
        return [paths.lyrics_file], [paths.stem_file(stems.LEAD_VOCALS_STEM)]
    if stage == SEPARATE_OTHERS_STAGE:
        return [paths.curation_file], [paths.stems_manifest_file, paths.stem_file(stems.OTHERS_STEM)]
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE:
        return ([paths.notes_file(PIANO_STEM_SOURCE), paths.midi_file(PIANO_STEM_SOURCE)],
                [paths.stem_file(stems.PIANO_STEM)])
    if stage == CHORDS_STAGE:
        # Imported here, like the parts of transcribe-tracks: the parts load the curation's modules.
        from zapada.chords.harmony_parts import notes_input_files
        return [paths.chords_file], [paths.audio_file, paths.curation_file, paths.beats_file,
                                     *(paths.stem_file(name) for name in stems.STEMS_FROM_MIX
                                       if name not in (stems.VOCALS_STEM, stems.DRUMS_STEM)),
                                     *notes_input_files(paths)]
    if stage == STRUCTURE_STAGE:
        return [paths.structure_file], [paths.chords_file, paths.lyrics_file]
    if stage == SING_LYRICS_STAGE:
        return ([paths.sung_track_file(SUNG_TRACK), paths.sung_info_file(SUNG_TRACK)],
                [paths.lyrics_file, paths.notes_file(SUNG_NOTES_SOURCE)])
    if stage == BEATS_STAGE:
        return [paths.beats_file], [paths.audio_file]
    if stage == IMPORT_SCORE_STAGE:
        source = imported_score_source(paths)
        return [paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.notes_file(source),
                paths.midi_file(source)], []
    raise KeyError(f"Unknown step: {stage}")


def versioned_outputs(paths: WorkPaths, stage: str, outputs: list[Path]) -> list[tuple[Path, int]]:
    """The outputs of a step whose format is versioned, with the version this version of Zapada Studio reads."""
    if stage == SEPARATE_DRUMS_STAGE:
        return [(paths.stems_manifest_file, formats.STEMS_MANIFEST_VERSION),
                (paths.percussion_tracks_file, formats.PERCUSSION_TRACKS_VERSION)]
    if stage in (SEPARATE_STEMS_STAGE, *SPLIT_STAGES):
        return [(paths.stems_manifest_file, formats.STEMS_MANIFEST_VERSION)]
    if stage in (CURATE_STEMS_STAGE, SEPARATE_OTHERS_STAGE):
        return [(paths.curation_file, formats.CURATION_VERSION)]
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE:
        return [(outputs[0], formats.NOTES_VERSION)]
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        return [(paths.tracks_manifest_file, formats.TRACKS_MANIFEST_VERSION),
                *((path, formats.NOTES_VERSION) for path in outputs)]
    if stage == ANALYZE_STAGE:
        return [(outputs[0], formats.SPECTROGRAM_VERSION)]
    if stage == TRACKS_ANALYSIS_STAGE:
        return [(path, formats.SPECTROGRAM_VERSION) for path in outputs]
    if stage == LYRICS_STAGE:
        return [(paths.lyrics_file, formats.LYRICS_FORMAT_VERSION)]
    if stage == CHORDS_STAGE:
        return [(paths.chords_file, formats.CHORDS_VERSION)]
    if stage == STRUCTURE_STAGE:
        return [(paths.structure_file, formats.STRUCTURE_VERSION)]
    if stage == BEATS_STAGE:
        return [(paths.beats_file, formats.BEATS_VERSION)]
    if stage == SING_LYRICS_STAGE:
        return [(paths.sung_info_file(SUNG_TRACK), formats.SUNG_LYRICS_VERSION)]
    return []


def has_outdated_format(paths: WorkPaths, stage: str, outputs: list[Path]) -> bool:
    return any(formats.is_format_outdated(path, version) for path, version in versioned_outputs(paths, stage, outputs))


def track_analysis_files(paths: WorkPaths) -> tuple[list[Path], list[Path]]:
    """(indexes, audio files) of the spectrograms of the tracks the work keeps. A broken tracks.json or curation.json
    gives none (the step that reads them fails with its error)."""
    # Imported here, like the parts of transcribe-tracks: the track list loads the curation's modules.
    from zapada.audio.track_spectrogram import (
        INDEX_FILE_NAME,
        spectrogram_tracks,
        track_audio_files,
        track_spectrogram_dir,
    )
    try:
        tracks = [node.id for node in spectrogram_tracks(paths)]
        audio_files = track_audio_files(paths)
    except CodedError as error:
        LOGGER.warning("Cannot list the tracks of %s for their spectrograms: %s", paths.root, error)
        return [], []
    return ([track_spectrogram_dir(paths, track) / INDEX_FILE_NAME for track in tracks],
            [audio_files[track] for track in tracks])


def changed_track_audio(paths: WorkPaths) -> Path | None:
    """The first track file whose spectrogram was made from other audio (its index keeps the size and date it read: a
    track added later does not outdate the spectrograms of the others, which a comparison of dates would do)."""
    from zapada.audio.track_spectrogram import TrackSpectrogramStatus, track_audio_files, track_spectrogram_status

    try:
        audio_files = track_audio_files(paths)
    except CodedError as error:
        LOGGER.warning("Cannot list the tracks of %s for their spectrograms: %s", paths.root, error)
        return None
    return next((file for track, file in audio_files.items()
                 if track_spectrogram_status(paths, track, audio_files) == TrackSpectrogramStatus.OUTDATED), None)


REASON_MIDI_NOTES = "midi-notes"
REASON_MIDI_NO_AUDIO = "midi-no-audio"
REASON_SCORE_NOTES = "score-notes"
REASON_SCORE_NO_AUDIO = "score-no-audio"
REASON_NOT_AUDIO = "not-audio"
REASON_PIANO_DISCARDED = "piano-discarded"
REASON_OTHER_DISCARDED = "other-discarded"
REASON_VOCALS_DISCARDED = "vocals-discarded"
REASON_DRUMS_DISCARDED = "drums-discarded"
REASON_DRUMS_DOUBTFUL = "drums-doubtful"
REASON_NO_LEAD_VOCALS = "no-lead-vocals"
REASON_LEAD_VOCALS_SILENT = "lead-vocals-silent"
REASON_NO_AUDIBLE_TRACKS = "no-audible-tracks"
REASON_SINGING_LANGUAGE = "singing-language-unsupported"

# Steps that only read the work's audio: without audio (a MIDI or a score without a soundfont) there is nothing to
# analyze.
AUDIO_ANALYSIS_STAGES = (ANALYZE_STAGE, CHORDS_STAGE, STRUCTURE_STAGE, BEATS_STAGE)
# Step that splits each parent track into its children, with the parent it splits.
SPLIT_STAGES = {SEPARATE_VOCALS_STAGE: stems.VOCALS_STEM, SEPARATE_DRUMS_STAGE: stems.DRUMS_STEM}
# Why a kept parent track is not split (stem_curation.split_skip_reason), as the reason of its step.
SPLIT_SKIP_REASONS = {
    stem_curation.SKIP_DISCARDED_VOCALS: REASON_VOCALS_DISCARDED,
    stem_curation.SKIP_DISCARDED_DRUMS: REASON_DRUMS_DISCARDED,
    stem_curation.SKIP_DOUBTFUL_DRUMS: REASON_DRUMS_DOUBTFUL,
}
HELD_DRUMS_REASONS = (REASON_DRUMS_DISCARDED, REASON_DRUMS_DOUBTFUL)
# Steps that read the tracks of a separated work: without any audible track there is nothing for them to do.
TRACK_STAGES = (TRACKS_TRANSCRIPTION_STAGE, TRACKS_ANALYSIS_STAGE)
# Steps that transcribe notes: a MIDI or a score work brings its notes from its file instead.
NOTES_STAGES = (TRACKS_TRANSCRIPTION_STAGE, PIANO_STEM_TRANSCRIPTION_STAGE)
# Steps that only exist in a separated work.
SEPARATED_STAGES = (*SEPARATION_STAGES, TRACKS_TRANSCRIPTION_STAGE, PIANO_STEM_TRANSCRIPTION_STAGE, LYRICS_STAGE,
                    TRACKS_ANALYSIS_STAGE, SING_LYRICS_STAGE)


def not_applicable_reason(paths: WorkPaths, stage: str, kind: MediaKind, snapshot: WorkSnapshot | None = None) -> str:
    """Why a step cannot run in this work ("" if it can). A MIDI or a score has no recording to separate; a work
    that is not separated yet keeps its notes of the mix until it is; the separation decides
    which tracks have something to read and whether the work is of a solo instrument; and the kind of work decides
    what is already provided (see each reason)."""
    snapshot = snapshot or read_work_snapshot(paths)
    if stage in SEPARATED_STAGES and kind in (MediaKind.MIDI, MediaKind.SCORE) and stage not in NOTES_STAGES:
        return REASON_NOT_AUDIO
    return _kind_reason(paths, stage, kind) or _separation_reason(paths, stage, snapshot)


def _separation_reason(paths: WorkPaths, stage: str, snapshot: WorkSnapshot) -> str:
    """A SW track the curation sent to Discarded (or that the separation did not give) has nothing to split,
    transcribe, curate or sing, and doubtful drums wait for their answer before DrumSep. Before curate-stems nothing
    is known yet: the steps wait for it."""
    curation, manifest = snapshot.stem_curation, snapshot.manifest
    if stage == LYRICS_STAGE:
        return lyrics_block_reason(manifest, curation)
    if stage == SING_LYRICS_STAGE:
        return lyrics_block_reason(manifest, curation) or singing_language_reason(paths)
    if curation is None:
        return (REASON_NO_AUDIBLE_TRACKS if stage in TRACK_STAGES and paths.stems_manifest_file.is_file()
                and not stage_files(paths, stage)[0] else "")
    if stage in PER_SEPARATION_STAGES and pending_separation_stages(paths, snapshot):
        # The parts of a separation still running may be the only ones with sound.
        return ""
    if stage in SPLIT_STAGES:
        source = SPLIT_STAGES[stage]
        if not stem_curation.is_stem_kept(manifest, curation, source):
            return REASON_VOCALS_DISCARDED if stage == SEPARATE_VOCALS_STAGE else REASON_DRUMS_DISCARDED
        skip = stem_curation.split_skip_reason(curation, source)
        if skip:
            return SPLIT_SKIP_REASONS.get(skip, REASON_VOCALS_DISCARDED)
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE and not stem_curation.is_stem_kept(manifest, curation, stems.PIANO_STEM):
        return REASON_PIANO_DISCARDED
    if stage == SEPARATE_OTHERS_STAGE and not stem_curation.is_stem_kept(manifest, curation, stems.OTHERS_STEM):
        return REASON_OTHER_DISCARDED
    if stage in TRACK_STAGES and paths.stems_manifest_file.is_file() and not stage_files(paths, stage)[0]:
        return REASON_NO_AUDIBLE_TRACKS
    return ""


def _kind_reason(paths: WorkPaths, stage: str, kind: MediaKind) -> str:
    """A MIDI already brings its notes (nothing to transcribe) and, without a soundfont, has no audio to analyze
    either. A score brings its notes and its own engraving (nothing to transcribe or engrave), and its audio comes from
    the MIDI and the soundfont."""
    if kind == MediaKind.MIDI and stage in NOTES_STAGES:
        return REASON_MIDI_NOTES
    if kind == MediaKind.SCORE and stage in (*NOTES_STAGES, SCORE_STAGE):
        return REASON_SCORE_NOTES
    if kind == MediaKind.MIDI and stage in AUDIO_ANALYSIS_STAGES and not paths.audio_file.is_file():
        return REASON_MIDI_NO_AUDIO
    if kind == MediaKind.SCORE and stage in AUDIO_ANALYSIS_STAGES and not paths.audio_file.is_file():
        return REASON_SCORE_NO_AUDIO
    return ""


def lyrics_block_reason(manifest: stems.StemsManifest | None,
                        curation: stem_curation.StemCuration | None = None) -> str:
    """Why there are no lyrics to transcribe ("" if there can be): the vocals went to Discarded, or they were already
    split and gave no lead vocals or silent ones. Before splitting the vocals the lyrics are pending, not "n/a": they
    wait for separate-vocals."""
    if manifest is None:
        return ""
    if (curation is not None and manifest.entry(stems.LEAD_VOCALS_STEM) is None
            and not stem_curation.is_stem_kept(manifest, curation, "vocals")):
        return REASON_VOCALS_DISCARDED
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None:
        return REASON_NO_LEAD_VOCALS if manifest.is_split("vocals") else ""
    if not stems.is_child_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        return REASON_LEAD_VOCALS_SILENT
    return ""


def singing_language_reason(paths: WorkPaths) -> str:
    """The synthetic voice does not sing the language of the written lyrics ("" while there are none)."""
    lyrics = read_lyrics_language(paths.lyrics_file)
    return REASON_SINGING_LANGUAGE if lyrics is not None and phonemizer_for(lyrics.code) is None else ""


def derive_stage_state(paths: WorkPaths, stage: str, kind: MediaKind = MediaKind.VIDEO,
                       snapshot: WorkSnapshot | None = None) -> StageState:
    """The state of one step read from the disk; `snapshot` is what `derive_stage_states` already read for all."""
    snapshot = snapshot or read_work_snapshot(paths)
    outputs, inputs = stage_files(paths, stage)
    existing = tuple(path for path in outputs if path.is_file())
    source = score_source(paths) if stage == SCORE_STAGE else ""
    required_outputs = outputs[:expected_output_count(stage, outputs)]
    has_output = bool(required_outputs) and all(path.is_file() for path in required_outputs)
    if has_output and has_outdated_format(paths, stage, outputs):
        # Before the checks that read the outputs: a file of an older format reads as no file.
        return StageState(stage, StageStatus.OUTDATED,
                          produced_at=datetime.fromtimestamp(min(path.stat().st_mtime for path in required_outputs)),
                          outputs=existing, note_source=source, outdated_reason=OUTDATED_FORMAT)
    if has_output and stage in SPLIT_STAGES and is_split_from_older_version(snapshot, SPLIT_STAGES[stage]):
        return StageState(stage, StageStatus.OUTDATED,
                          produced_at=datetime.fromtimestamp(min(path.stat().st_mtime for path in required_outputs)),
                          outputs=existing, note_source=source, outdated_reason=OUTDATED_STEP_VERSION)
    if has_output and stage in SPLIT_STAGES:
        has_output = is_split_done(snapshot, SPLIT_STAGES[stage])
    if has_output and stage == SEPARATE_OTHERS_STAGE:
        has_output = snapshot.has_others_curation
    if has_output and stage in PER_SEPARATION_STAGES:
        # The notes and spectrograms of the parts already final are not all of them while a separation will still give
        # others.
        has_output = not pending_separation_stages(paths, snapshot)
    if not has_output:
        reason = not_applicable_reason(paths, stage, kind, snapshot)
        has_score_notes = any(paths.notes_file(name).is_file() for name in SCORE_NOTE_SOURCES)
        is_provided = ((reason == REASON_MIDI_NOTES and paths.notes_file("midi").is_file())
                       or (reason == REASON_SCORE_NOTES and has_score_notes))
        is_declined = not reason and is_declined_stage(stage, snapshot.document)
        return StageState(stage, StageStatus.NOT_APPLICABLE if reason else StageStatus.MISSING,
                          outputs=existing, note_source=source, is_provided=is_provided, reason=reason,
                          is_declined=is_declined)
    produced = min(path.stat().st_mtime for path in required_outputs)
    if stage == TRACKS_ANALYSIS_STAGE:
        newer = changed_track_audio(paths)
    elif stage == TRACKS_TRANSCRIPTION_STAGE:
        from zapada.transcription.tracks_transcription import changed_part_inputs
        newer, other_engine_notes = changed_part_inputs(paths)
    else:
        newer = next((path for path in inputs if path.is_file() and path.stat().st_mtime > produced), None)
    if newer is not None and input_fingerprints.is_rewrite_of_same_content(paths, stage):
        newer = None
    outdated_reason = ""
    if newer is None and stage == TRACKS_TRANSCRIPTION_STAGE and other_engine_notes is not None:
        newer, outdated_reason = other_engine_notes, OUTDATED_TRACK_INSTRUMENT
    if newer is None and stage == LYRICS_STAGE and is_lyrics_language_changed(paths, snapshot.document):
        newer, outdated_reason = paths.work_file, OUTDATED_LYRICS_LANGUAGE
    if newer is None and stage == CHORDS_STAGE:
        newer = notes_after_audio_only_chords(paths)
        outdated_reason = OUTDATED_CHORDS_AUDIO_ONLY if newer is not None else ""
    return StageState(stage, StageStatus.OUTDATED if newer else StageStatus.DONE,
                      produced_at=datetime.fromtimestamp(produced), outputs=existing, newer_input=newer,
                      note_source=source, outdated_reason=outdated_reason)


def notes_after_audio_only_chords(paths: WorkPaths) -> Path | None:
    """A notes file of a part the chords read, if the chords were read from the audio alone and it exists now."""
    # Imported here, like the parts of transcribe-tracks: the parts load the curation's modules.
    from zapada.chords.document import is_read_from_audio_only
    from zapada.chords.harmony_parts import notes_input_files
    if not is_read_from_audio_only(paths.chords_file):
        return None
    return next((path for path in notes_input_files(paths) if path.is_file()), None)


def follow_up_stages(stage: str) -> tuple[str, ...]:
    """The steps that follow what `stage` brings, directly or through another follow-up (separate-others: the
    spectrograms and the notes of its tracks, the chords of its heads and then the sections), in pipeline order."""
    reached = {stage}
    has_grown = True
    while has_grown:
        found = {follower for follower, triggers in FOLLOW_UP_TRIGGERS.items() if reached.intersection(triggers)}
        has_grown = not found <= reached
        reached |= found
    return tuple(candidate.id for candidate in STAGES if candidate.id in reached and candidate.id != stage)


def needs_follow_up(paths: WorkPaths, stage: str) -> bool:
    """Whether a step of FOLLOW_UP_TRIGGERS has something to do after one of its triggers ended: tracks without their
    spectrogram, parts ready without their notes, or chords and sections missing or older than their inputs. Sections
    the person corrected by hand are never replaced by themselves."""
    # Imported here, like the parts of transcribe-tracks: the tracks and the parts load the curation's modules.
    if stage == TRACKS_ANALYSIS_STAGE:
        from zapada.audio.analyze_tracks import pending_tracks
        return bool(pending_tracks(paths))
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        from zapada.transcription.tracks_transcription import has_parts_to_transcribe
        return has_parts_to_transcribe(paths)
    if stage == STRUCTURE_STAGE:
        from zapada.structure.document import is_structure_edited
        if is_structure_edited(paths.structure_file):
            return False
    return derive_stage_state(paths, stage).status in (StageStatus.MISSING, StageStatus.OUTDATED)


def is_split_done(snapshot: WorkSnapshot, source: str) -> bool:
    """separate-vocals or separate-drums already passed over `source`, and if it skipped its model the reason still
    holds: a track the user recovered, or doubtful drums once answered, has to be split now. Drums split as a kit and
    now taken for percussion (or the other way round) have to be split again: their tracks are named differently."""
    manifest = snapshot.manifest
    if manifest is None or not manifest.is_split(source):
        return False
    model = stems.SPLIT_MODEL_FILES[source]
    if model in manifest.skipped_models:
        return bool(stem_curation.split_skip_reason(snapshot.stem_curation, source))
    curation = snapshot.stem_curation
    return (source != stems.DRUMS_STEM or curation is None
            or (snapshot.percussion_tracks is not None) == curation.is_percussion)


def is_split_from_older_version(snapshot: WorkSnapshot, source: str) -> bool:
    """The split of `source` skipped its model for a reason this version no longer has: the percussion that 0.3.6 and
    before left whole. Only that split is redone (with DrumSep); every other step of the work stays as it is."""
    manifest = snapshot.manifest
    if manifest is None or not manifest.is_split(source):
        return False
    reason = manifest.skipped_models.get(stems.SPLIT_MODEL_FILES[source])
    return reason is not None and reason not in stem_curation.SKIP_REASONS


def expected_output_count(stage: str, outputs: list[Path]) -> int:
    """How many of the first outputs must exist for the step to count as done: the first one, except in
    transcribe-tracks, which needs the notes of all its parts (and its date is the oldest one's), and curate-stems,
    which needs its envelopes and curation.json."""
    return len(outputs) if stage in (TRACKS_TRANSCRIPTION_STAGE, TRACKS_ANALYSIS_STAGE, CURATE_STEMS_STAGE) else 1


def is_lyrics_language_changed(paths: WorkPaths, document: dict) -> bool:
    """Whether the written lyrics do not match the language work.json asks for (`lyrics_language`). An invalid value
    in work.json is logged and marks nothing: the step itself rejects it with its error when it runs."""
    lyrics = read_lyrics_language(paths.lyrics_file)
    if lyrics is None:
        return False
    try:
        fixed_language = read_fixed_language(document)
    except CodedError as error:
        LOGGER.warning("Invalid lyrics language in %s: %s", paths.work_file, error)
        return False
    return lyrics.needs_redo(fixed_language)


def derive_stage_states(paths: WorkPaths, kind: MediaKind = MediaKind.VIDEO) -> dict[str, StageState]:
    """State of every step read from the disk, in the order of STAGES."""
    snapshot = read_work_snapshot(paths)
    return {stage.id: derive_stage_state(paths, stage.id, kind, snapshot) for stage in STAGES}


def is_satisfied(stage: str, states: dict[str, StageState], scheduled: set[str]) -> bool:
    return (stage in scheduled or states[stage].is_provided
            or states[stage].status in (StageStatus.DONE, StageStatus.OUTDATED))


def fetch_audio_is_ready(states: dict[str, StageState]) -> bool:
    """audio.wav already exists even if fetch goes on with the video: fetch writes it whole (to a temporary it renames),
    so its mere presence says it is ready."""
    return any(path.name == AUDIO_FILE_NAME for path in states[FETCH_STAGE].outputs)


def missing_requirements(stage: str, states: dict[str, StageState], scheduled: set[str]) -> list[str]:
    """Steps missing before `stage` can run. A required step that does not apply to this work (separate-others with a
    silent "other") is not missing: there is nothing to wait for."""
    definition = STAGES_BY_ID[stage]
    return [required for required in definition.requires if not is_satisfied(required, states, scheduled)
            and states[required].status != StageStatus.NOT_APPLICABLE
            and not (required == FETCH_STAGE and definition.needs_only_audio and fetch_audio_is_ready(states))]


@dataclass
class RemainingPlan:
    steps: list[str] = field(default_factory=list)
    blocked: dict[str, list[str]] = field(default_factory=dict)


def outdated_inputs(stage: str, states: dict[str, StageState], planned: set[str]) -> list[str]:
    """The steps `stage` reads from, directly or indirectly, whose output is outdated and not planned yet, in pipeline
    order: a step that ran on an outdated input (a curation in a format no longer read, tracks older than the audio)
    would leave its output missing or outdated again, so the input is made again first."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {required for current in frontier for required in STAGES_BY_ID[current].requires
                    if required not in found and required not in planned
                    and states[required].status == StageStatus.OUTDATED and STAGES_BY_ID[required].is_in_remaining}
        found |= frontier
    return [candidate.id for candidate in STAGES if candidate.id in found]


def plan_remaining(states: dict[str, StageState], scheduled: set[str]) -> RemainingPlan:
    """What is missing, in pipeline order: each step goes in if its dependencies are done, queued or chosen earlier in
    this same plan, preceded by its outdated inputs (`outdated_inputs`), so a run always leaves the step done. Those
    that cannot go in stay in `blocked` with what they lack."""
    plan = RemainingPlan()
    planned = set(scheduled)
    for stage in STAGES:
        state = states[stage.id]
        if not stage.is_in_remaining or state.status != StageStatus.MISSING or stage.id in planned \
                or state.is_declined:
            continue
        inputs = outdated_inputs(stage.id, states, planned)
        missing = missing_requirements(stage.id, states, planned | set(inputs))
        if missing:
            plan.blocked[stage.id] = missing
            continue
        plan.steps.extend(inputs)
        plan.steps.append(stage.id)
        planned.update(inputs, (stage.id,))
    return plan


@dataclass(frozen=True)
class RedoImpact:
    """What redoing a step touches: what is copied to backups/ first and what is replaced without a copy."""

    backed_up: tuple[Path, ...]
    replaced_without_backup: tuple[Path, ...]


def redo_impact(paths: WorkPaths, stage: str) -> RedoImpact:
    """Text outputs and tiles are copied; the video, the proxy and fetch's audio.wav are not, because fetch gets them
    again from the source and only replaces them once the step finished well (it writes to a temporary)."""
    outputs, _ = stage_files(paths, stage)
    existing = [path for path in outputs if path.is_file()]
    if stage == FETCH_STAGE:
        media = tuple(path for path in existing if path != paths.work_file)
        return RedoImpact(tuple(path for path in existing if path == paths.work_file), media)
    if stage == SEPARATE_STEMS_STAGE:
        audio = tuple(sorted(path for path in paths.stems_dir.glob(f"*.{stems.STEM_FORMAT}")))
        return RedoImpact(tuple(path for path in existing), audio)
    if stage in SPLIT_STAGES:
        children = tuple(path for name in stems.STEM_CHILDREN[SPLIT_STAGES[stage]]
                         if (path := paths.stem_file(name)).is_file())
        return RedoImpact(tuple(existing), children)
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        from zapada.transcription.tracks_transcription import expected_midi_files  # light import, see stage_files
        written = [path for path in (*expected_midi_files(paths), paths.tracks_manifest_file) if path.is_file()]
        return RedoImpact(tuple(existing + written), ())
    if stage == TRACKS_ANALYSIS_STAGE:
        return RedoImpact((), ())
    if stage == SEPARATE_OTHERS_STAGE:
        generated = tuple(sorted((paths.stems_dir / "heads").rglob("*.flac"))) + tuple(
            sorted((paths.stems_dir / "folded").glob("*.flac")))
        features = paths.stems_dir / "heads" / stem_curation.FEATURES_FILE_NAME
        return RedoImpact(tuple(existing), generated + ((features,) if features.is_file() else ()))
    if stage == CURATE_STEMS_STAGE:
        return RedoImpact(tuple(path for path in existing if path == paths.curation_file),
                          tuple(path for path in existing if path != paths.curation_file))
    return RedoImpact(tuple(existing), ())


def backup_outputs(paths: WorkPaths, stage: str, now: datetime | None = None) -> Path | None:
    """Copies what `stage` is about to replace to Transcription/backups/<date>-<step>/, keeping their paths relative to
    the work; returns the folder, or None if there was nothing to copy. Raises OSError if the copy fails."""
    files = redo_impact(paths, stage).backed_up
    if not files:
        return None
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    target = paths.backups_dir / f"{stamp}-{stage}"
    for path in files:
        destination = target / path.relative_to(paths.root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return target


def local_source(document: dict) -> Path | None:
    """The local source file of a work (a file:// source_url, as Path.as_uri writes it on this system), or None if it
    came from a web URL. url2pathname turns `/C:/Users/...` into `C:\\Users\\...` on Windows, where the URL path alone
    is a path without a drive; a host other than localhost is a network share (`//host/share/...`)."""
    parsed = urlparse(str(document.get("source_url", "")))
    if parsed.scheme != "file":
        return None
    host = parsed.netloc if parsed.netloc not in ("", "localhost") else ""
    return Path(url2pathname(f"//{host}{parsed.path}" if host else parsed.path))


@dataclass(frozen=True)
class ScoreDraftLabels:
    """The texts a score draft writes, in the app's language: the composer line and the staff name of each keyboard
    hand (`{part}` is the part's name). The score step receives them as options and writes English without them."""

    composer: str
    right_hand: str
    left_hand: str

    def to_arguments(self) -> list[str]:
        return ["--composer", self.composer, "--right-hand", self.right_hand, "--left-hand", self.left_hand]


def stage_arguments(stage: str, paths: WorkPaths, document: dict, is_redo: bool,
                    score_labels: ScoreDraftLabels | None = None) -> list[str]:
    """CLI arguments to run a step of the work. import-score needs the score file, which the app provides; the score
    step takes the draft texts in the app's language from `score_labels`."""
    if stage == FETCH_STAGE:
        source = local_source(document)
        arguments = [FETCH_STAGE, str(source) if source else str(document["source_url"]), str(paths.root),
                     "--title", str(document.get("title") or paths.root.name)]
        if not is_video_wanted(document):
            arguments.append("--audio-only")
        if not is_lyrics_wanted(document):
            arguments.append("--no-lyrics")
        if not is_others_separation_wanted(document):
            arguments.append("--others-on-demand")
        if is_singing_wanted(document):
            arguments.append("--sing-lyrics")
        return arguments + (["--force"] if is_redo else [])
    if stage == IMPORT_SCORE_STAGE:
        raise CodedError("score-file-required")
    if (stage in (TRACKS_TRANSCRIPTION_STAGE, TRACKS_ANALYSIS_STAGE) and is_redo
            and derive_stage_state(paths, stage).status == StageStatus.DONE):
        # Redoing a complete batch recomputes every track or part; with some missing or outdated it computes only
        # those.
        return [stage, str(paths.root), "--redo" if stage == TRACKS_TRANSCRIPTION_STAGE else "--force"]
    if stage == SCORE_STAGE and score_labels is not None:
        return [stage, str(paths.root), *score_labels.to_arguments()]
    return [stage, str(paths.root)]


def record_lyrics_language(paths: WorkPaths, language: str | None) -> None:
    """Sets the lyrics language in work.json (`lyrics_language`), or removes it with None so Whisper detects it.
    Raises CodedError if the work has no work.json."""
    def apply(document: dict) -> None:
        if language:
            document[LYRICS_LANGUAGE_KEY] = language
        else:
            document.pop(LYRICS_LANGUAGE_KEY, None)
    update_work_document(paths, apply)
