"""Steps of a work's pipeline: their order, their dependencies and their state read from the files (docs/formats.md).

This is the only place of the dependency graph: the app uses it to "run what is missing", to explain why a step cannot
run yet and to know what a redo replaces. The state always comes from the disk (which outputs exist and their dates),
never from what the app remembers; "running" and "failed" are added by the app from its queue.
"""
from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.lyrics.document import LYRICS_LANGUAGE_KEY, is_lyrics_edited, read_fixed_language, read_lyrics_language
from zapada.separation import stem_curation, stems
from zapada.works.media import MediaKind
from zapada.works.modes import MODE_BAND, MODE_ORCHESTRA, MODE_PIANO_SOLO, MODES, ModeChoice, mode_value
from zapada.works.stages import (
    ANALYZE_STAGE,
    BEATS_STAGE,
    CHORDS_STAGE,
    CLEAN_AUDIO_STAGE,
    CURATE_STEMS_STAGE,
    DETECT_MODE_STAGE,
    EXPORT_AUDIO_STAGE,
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
    STRUCTURE_STAGE,
    TRACK_ANALYSIS_STAGE,
    TRACK_TRANSCRIPTION_STAGE,
    TRACKS_TRANSCRIPTION_STAGE,
    TRANSCRIBE_AUDIO_STAGE,
    Resource,
)
from zapada.works.work import (
    AUDIO_FILE_NAME,
    NOTE_SOURCE_ORDER,
    PIANO_STEM_SOURCE,
    SCORE_NOTE_SOURCES,
    WorkPaths,
    fold_pending_mode,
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


@dataclass(frozen=True)
class Stage:
    """A step of the pipeline; its id is the CLI command (zapada-studio). `needs_only_audio`: of `fetch` it only needs
    audio.wav (the AUDIO_MILESTONE), not the whole work, so it can start while fetch goes on with the video."""

    id: str
    requires: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    is_in_remaining: bool = True
    weight: float = 1.0
    resource: Resource = Resource.CPU
    needs_only_audio: bool = False


# The whole separation of a work, in any mode: the 6 tracks and their curation, the vocals, the drums and "other" with
# its curation. No step that reads notes of a separated track starts before all of them finish (docs/app.md, "Order in
# band"): a track can change until the end (the curation folds heads of "other" into the SW tracks) and notes read
# earlier would be stale.
SEPARATION_STAGES = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE,
                     SEPARATE_OTHERS_STAGE)

STAGES: tuple[Stage, ...] = (
    Stage(FETCH_STAGE, is_in_remaining=False, weight=4),
    Stage(DETECT_MODE_STAGE, requires=(FETCH_STAGE,), is_in_remaining=False, weight=1, resource=Resource.GPU,
          needs_only_audio=True),
    Stage(SEPARATE_STEMS_STAGE, requires=(DETECT_MODE_STAGE,), weight=8, resource=Resource.GPU, needs_only_audio=True),
    Stage(TRANSCRIBE_AUDIO_STAGE, requires=(FETCH_STAGE,), weight=4, resource=Resource.GPU, needs_only_audio=True),
    Stage(ANALYZE_STAGE, requires=(FETCH_STAGE,), weight=1, needs_only_audio=True),
    # Which SW tracks stay and whether the drums are a drum kit decide what the next separations run (CPU, seconds).
    Stage(CURATE_STEMS_STAGE, requires=(SEPARATE_STEMS_STAGE,), weight=1, needs_only_audio=True),
    Stage(SEPARATE_VOCALS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=10, resource=Resource.GPU,
          needs_only_audio=True),
    # The lyrics only need the lead vocals: they run as soon as those exist, while the separation goes on.
    Stage(LYRICS_STAGE, requires=(SEPARATE_VOCALS_STAGE,), weight=2, resource=Resource.GPU),
    Stage(SEPARATE_DRUMS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=5, resource=Resource.GPU,
          needs_only_audio=True),
    # The longest part of the separation goes last, so the lyrics arrive earlier.
    Stage(SEPARATE_OTHERS_STAGE, requires=(CURATE_STEMS_STAGE,), weight=20, resource=Resource.GPU,
          needs_only_audio=True),
    Stage(TRACKS_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, weight=6, resource=Resource.GPU),
    # The separated piano alone, to redo it: the pipeline transcribes it inside transcribe-tracks, with the same
    # engine and the same files.
    Stage(PIANO_STEM_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False, weight=4,
          resource=Resource.GPU),
    Stage(SCORE_STAGE, requires_any=(TRANSCRIBE_AUDIO_STAGE, TRACKS_TRANSCRIPTION_STAGE), weight=3),
    Stage(IMPORT_SCORE_STAGE, requires=(FETCH_STAGE,), is_in_remaining=False, weight=3),
    # Harmony and form from the audio (docs/formats.md, "analysis/chords.json" and "analysis/structure.json"): they are
    # cheap and do not use the GPU, so they belong to "run what is missing" (the multitrack ruler also asks for them).
    Stage(CHORDS_STAGE, requires=(FETCH_STAGE,), weight=1, needs_only_audio=True),
    Stage(STRUCTURE_STAGE, requires=(CHORDS_STAGE,), weight=1, needs_only_audio=True),
    # The beats of the audio (Beat This), the one beat source of the metronome and the score: the score step writes them
    # when it has to track, so this step is only asked for by the person (the metronome's "Detect the beat").
    Stage(BEATS_STAGE, requires=(FETCH_STAGE,), is_in_remaining=False, weight=1, resource=Resource.GPU,
          needs_only_audio=True),
)
STAGES_BY_ID = {stage.id: stage for stage in STAGES}
# On-demand steps are requested from the open work, stay out of "run what is missing" and get a row at the end of the
# jobs panel once the queue had one of the work. The queue needs to know what they wait for: transcribing one track
# (docs/formats.md, "Notes per track") and the spectrogram of one track read the separated tracks; the mix proxy and
# the exports wait for nothing (they use what the work already has).
ON_DEMAND_STAGES: tuple[Stage, ...] = (
    Stage(MIX_PROXY_STAGE, is_in_remaining=False),
    Stage(TRACK_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False, weight=2),
    Stage(TRACK_ANALYSIS_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False),
    Stage(EXPORT_VIDEO_STAGE, is_in_remaining=False),
    Stage(EXPORT_AUDIO_STAGE, is_in_remaining=False),
    Stage(CLEAN_AUDIO_STAGE, is_in_remaining=False),
    Stage(EXPORT_WORK_STAGE, is_in_remaining=False),
)
ON_DEMAND_STAGES_BY_ID = {stage.id: stage for stage in ON_DEMAND_STAGES}


def find_stage(stage: str) -> Stage | None:
    """The definition of a pipeline or on-demand step; None if it is neither."""
    return STAGES_BY_ID.get(stage) or ON_DEMAND_STAGES_BY_ID.get(stage)


def dependent_stages(stage: str) -> set[str]:
    """Steps of the pipeline that need `stage` (directly or indirectly, through `requires` or `requires_any`): if
    `stage` does not finish, the score has nowhere to take the notes from and must not run."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {other.id for other in STAGES
                    if {*other.requires, *other.requires_any} & frontier and other.id not in found}
        found |= frontier
    return found


def prerequisite_stages(stage: str) -> set[str]:
    """Steps that `stage` needs directly or indirectly (`requires` and `requires_any`)."""
    found: set[str] = set()
    frontier = {stage}
    while frontier:
        frontier = {required for current in frontier if (definition := find_stage(current)) is not None
                    for required in (*definition.requires, *definition.requires_any)
                    if required not in found}
        found |= frontier
    return found


def pipeline_steps(kind: MediaKind = MediaKind.VIDEO) -> list[str]:
    """Steps of the whole pipeline in order: the audio first to have a piano roll as soon as possible, and the score
    last so it exists when the import finishes. A MIDI or score work already brings its notes, so nothing is
    transcribed, and a score work already brings its score, so it is only analyzed."""
    if kind == MediaKind.SCORE:
        return [ANALYZE_STAGE]
    if kind == MediaKind.MIDI:
        return [ANALYZE_STAGE, SCORE_STAGE]
    return [TRANSCRIBE_AUDIO_STAGE, ANALYZE_STAGE, SCORE_STAGE]


# What the "Separate instruments" action runs on an existing work, in the order of a band import.
SEPARATION_STEPS = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, LYRICS_STAGE,
                    SEPARATE_DRUMS_STAGE, SEPARATE_OTHERS_STAGE, TRACKS_TRANSCRIPTION_STAGE, SCORE_STAGE)
# What separates the mix: every mode runs it; what follows depends on the curation (`steps_after_separation`).
MIX_SEPARATION_STEPS = (SEPARATE_STEMS_STAGE, CURATE_STEMS_STAGE)
# Steps that read the notes of the separated tracks: only band transcribes them, piano solo and orchestra transcribe
# the mix (transcribe-audio).
STEM_NOTES_STAGES = (TRACKS_TRANSCRIPTION_STAGE, PIANO_STEM_TRANSCRIPTION_STAGE)


def import_steps(kind: MediaKind, mode: str) -> list[str]:
    """Steps queued when importing a work with the requested mode ("detect" or one of MODES). Every mode separates;
    piano solo and orchestra transcribe the mix first (orchestra is provisional: Transkun over the mix), so the notes
    arrive before the separation, and band transcribes the separated tracks. Detection goes first: what follows the
    detection and the curation of the separation is queued by the import according to their result (ImportSession),
    not by this list. MIDI and score works have no audio to separate."""
    if kind in (MediaKind.MIDI, MediaKind.SCORE):
        return pipeline_steps(kind)
    if mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return [*pipeline_steps(kind), *MIX_SEPARATION_STEPS]
    return [DETECT_MODE_STAGE, ANALYZE_STAGE] if mode == "detect" else [*MIX_SEPARATION_STEPS, ANALYZE_STAGE]


def separation_steps(wants_lyrics: bool = True, mode: str = MODE_BAND) -> list[str]:
    """SEPARATION_STEPS without the lyrics if the work declined them at import, and without the lyrics, the notes of
    the separated tracks and the score in piano solo and orchestra (they transcribe the mix)."""
    is_band = mode not in (MODE_PIANO_SOLO, MODE_ORCHESTRA)
    return [stage for stage in SEPARATION_STEPS
            if ((wants_lyrics and is_band) or stage != LYRICS_STAGE)
            and (is_band or stage not in (TRACKS_TRANSCRIPTION_STAGE, SCORE_STAGE))]


def is_video_wanted(document: dict) -> bool:
    """Whether the video was requested at import (work.json `is_video_wanted`; without the key, yes)."""
    return document.get("is_video_wanted", True) is not False


def is_lyrics_wanted(document: dict) -> bool:
    """Whether transcribing the lyrics was requested at import (work.json `is_lyrics_wanted`; without the key, yes)."""
    return document.get("is_lyrics_wanted", True) is not False


def mode_steps(mode: str) -> tuple[str, ...]:
    """Everything a recorded work runs in that mode before its curation decides the rest, not counting fetch and
    detection."""
    if mode == MODE_BAND:
        return (ANALYZE_STAGE, *SEPARATION_STEPS)
    return (*pipeline_steps(MediaKind.VIDEO), *MIX_SEPARATION_STEPS)


def shared_steps(modes: tuple[str, ...]) -> list[str]:
    """What serves every mode of `modes` and can run before choosing one: the steps all of them run whose dependencies
    are shared too (or are fetch and detection), in the order of STAGES. Between band and orchestra it is `analyze` and
    the separation of the mix with its curation: the score is shared as well, but it comes from notes each mode gets
    differently."""
    common = set.intersection(*(set(mode_steps(mode)) for mode in modes))
    shared: list[str] = []
    for stage in STAGES:
        if stage.id in common and prerequisite_stages(stage.id) <= {FETCH_STAGE, DETECT_MODE_STAGE, *shared}:
            shared.append(stage.id)
    return shared


def steps_after_detection(mode: str) -> list[str]:
    """What follows the detection: with a band the separation (its notes come from the separated tracks); with piano
    solo or orchestra the notes of the mix and its score first, then the separation. Without a mode, the notes only."""
    if mode == MODE_BAND:
        return list(MIX_SEPARATION_STEPS)
    if mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return [TRANSCRIBE_AUDIO_STAGE, SCORE_STAGE, *MIX_SEPARATION_STEPS]
    return [TRANSCRIBE_AUDIO_STAGE, SCORE_STAGE]


def announced_steps(mode: str, wants_lyrics: bool = True) -> list[str]:
    """What an import in that mode still has ahead and the progress dialog already shows as pending: without a mode
    (detection) the notes and the score, with band the whole separation and what follows it (the exact list is only
    known after curating the separation: without vocals there are no lyrics), with piano solo or orchestra the notes of
    the mix and the separation. It is only what is announced: `steps_after_detection` and `steps_after_separation`
    decide what is queued."""
    if mode == MODE_BAND:
        return separation_steps(wants_lyrics)
    if mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return [*steps_after_detection(mode)[:-len(MIX_SEPARATION_STEPS)], *separation_steps(wants_lyrics, mode)]
    return [TRACKS_TRANSCRIPTION_STAGE, SCORE_STAGE]


def steps_after_separation(paths: WorkPaths, wants_lyrics: bool = True) -> list[str]:
    """What follows curate-stems: splitting the vocals (and right after, their lyrics), the drums and "other" with its
    curation, each only if its track stayed (a drum kit, for DrumSep); then, in band, transcribing the notes of every
    track and, last, the score. Piano solo and orchestra already have their notes and score from the mix. With the
    lyrics declined at import (`wants_lyrics` false) they are not queued."""
    snapshot = read_work_snapshot(paths)
    candidates = [SEPARATE_VOCALS_STAGE, *([LYRICS_STAGE] if wants_lyrics else []), SEPARATE_DRUMS_STAGE,
                  SEPARATE_OTHERS_STAGE, TRACKS_TRANSCRIPTION_STAGE]
    steps = [stage for stage in candidates
             if derive_stage_state(paths, stage, snapshot=snapshot).status != StageStatus.NOT_APPLICABLE]
    if derive_stage_state(paths, PIANO_STEM_TRANSCRIPTION_STAGE, snapshot=snapshot).status \
            != StageStatus.NOT_APPLICABLE:
        steps.append(SCORE_STAGE)
    return steps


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
    work.json, the mode (from work.json or the pending file), the separation manifest, the curation of the SW tracks
    and whether curation.json has the curation of "other" (separate-others ran)."""

    document: dict
    mode: str
    manifest: stems.StemsManifest | None
    stem_curation: stem_curation.StemCuration | None = None
    has_others_curation: bool = False


def read_work_snapshot(paths: WorkPaths) -> WorkSnapshot:
    document = read_work_document(paths)
    curation_document = stem_curation.read_curation_document_or_none(paths.curation_file)
    return WorkSnapshot(document, mode_value(stored_mode_document(paths, document)),
                        stems.read_manifest_or_none(paths.stems_manifest_file),
                        stem_curation.read_stem_curation_or_none(paths.curation_file),
                        curation_document is not None and "heads" in curation_document)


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


def stage_files(paths: WorkPaths, stage: str, mode: str | None = None) -> tuple[list[Path], list[Path]]:
    """(outputs, inputs) of a step; the first output is the one that says whether the step is done. `mode` is the
    work's mode as the caller read it (None: the one in work.json): which parts transcribe-tracks writes depends on
    it."""
    if stage == FETCH_STAGE:
        return [paths.work_file, paths.find_original() or paths.video_dir / "original.mkv", paths.audio_file], []
    if stage == TRANSCRIBE_AUDIO_STAGE:
        return [paths.notes_file("audio"), paths.midi_file("audio")], [paths.audio_file]
    if stage == ANALYZE_STAGE:
        return [paths.analysis_dir / "cqt.json", *sorted(paths.analysis_dir.glob("cqt-*.png"))], [paths.audio_file]
    if stage == SCORE_STAGE:
        source = default_score_source(paths)
        outputs = [paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.tempo_file(source)]
        return outputs, [paths.notes_file(source), paths.hands_file(source), *score_track_inputs(paths),
                         paths.lyrics_file]
    if stage == DETECT_MODE_STAGE:
        return [paths.work_file if paths.work_file.is_file() else paths.pending_mode_file], []
    if stage == SEPARATE_STEMS_STAGE or stage in SPLIT_STAGES:
        return [paths.stems_manifest_file], [paths.audio_file]
    if stage == CURATE_STEMS_STAGE:
        # Its inputs are the 6 tracks and not stems.json, which separate-vocals and separate-drums rewrite after it.
        return ([paths.stems_dir / stem_curation.FEATURES_FILE_NAME, paths.curation_file],
                [paths.audio_file, *(paths.stem_file(name) for name in stems.STEMS_FROM_MIX)])
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        # Imported here: the parts of a work come from the curation of the separation, whose modules load SciPy, and
        # reading the state of the steps (the app's jobs panel, every CLI step) must stay light.
        from zapada.transcription.tracks_transcription import expected_notes_files
        return expected_notes_files(paths, mode), [paths.stems_manifest_file, paths.curation_file]
    if stage == LYRICS_STAGE:
        return [paths.lyrics_file], [paths.stem_file(stems.LEAD_VOCALS_STEM)]
    if stage == SEPARATE_OTHERS_STAGE:
        return [paths.curation_file], [paths.stems_manifest_file, paths.stem_file(stems.OTHERS_STEM)]
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE:
        return ([paths.notes_file(PIANO_STEM_SOURCE), paths.midi_file(PIANO_STEM_SOURCE)],
                [paths.stem_file(stems.PIANO_STEM)])
    if stage == CHORDS_STAGE:
        return [paths.chords_file], [paths.audio_file]
    if stage == STRUCTURE_STAGE:
        return [paths.structure_file], [paths.chords_file, paths.lyrics_file]
    if stage == BEATS_STAGE:
        return [paths.beats_file], [paths.audio_file]
    if stage == IMPORT_SCORE_STAGE:
        source = imported_score_source(paths)
        return [paths.score_file(source, "musicxml"), paths.score_file(source, "pdf"), paths.notes_file(source),
                paths.midi_file(source)], []
    raise KeyError(f"Unknown step: {stage}")


REASON_MIDI_NOTES = "midi-notes"
REASON_MIDI_NO_AUDIO = "midi-no-audio"
REASON_SCORE_NOTES = "score-notes"
REASON_SCORE_NO_AUDIO = "score-no-audio"
REASON_NOT_AUDIO = "not-audio"
REASON_MODE_USES_MIX = "mode-uses-mix"
REASON_MODE_NO_LYRICS = "mode-no-lyrics"
REASON_BAND_USES_STEM = "band-uses-stem"
REASON_PIANO_DISCARDED = "piano-discarded"
REASON_OTHER_DISCARDED = "other-discarded"
REASON_VOCALS_DISCARDED = "vocals-discarded"
REASON_DRUMS_NOT_SPLIT = "drums-not-split"
REASON_NO_MODE = "no-mode"
REASON_NO_LEAD_VOCALS = "no-lead-vocals"
REASON_LEAD_VOCALS_SILENT = "lead-vocals-silent"
REASON_NO_AUDIBLE_TRACKS = "no-audible-tracks"

# Steps that only read the work's audio: without audio (a MIDI or a score without a soundfont) there is nothing to
# analyze.
AUDIO_ANALYSIS_STAGES = (ANALYZE_STAGE, CHORDS_STAGE, STRUCTURE_STAGE, BEATS_STAGE)
# Step that splits each parent track into its children (stems.SPLIT_SOURCES).
SPLIT_STAGES = {SEPARATE_VOCALS_STAGE: "vocals", SEPARATE_DRUMS_STAGE: "drums"}
# Steps that only exist in a separated work (band with the separation done or requested).
SEPARATED_STAGES = (*SEPARATION_STAGES, TRACKS_TRANSCRIPTION_STAGE, PIANO_STEM_TRANSCRIPTION_STAGE, LYRICS_STAGE)


def not_applicable_reason(paths: WorkPaths, stage: str, kind: MediaKind, snapshot: WorkSnapshot | None = None) -> str:
    """Why a step cannot run in this work ("" if it can). A MIDI or a score has no recording to detect or separate;
    the mode decides whether the work separates; the separation decides which tracks have something to read; and the
    kind of work decides what is already provided (see each reason)."""
    snapshot = snapshot or read_work_snapshot(paths)
    if stage in (DETECT_MODE_STAGE, *SEPARATED_STAGES) and kind in (MediaKind.MIDI, MediaKind.SCORE):
        return REASON_NOT_AUDIO
    return (_mode_reason(stage, snapshot.mode) or _separation_reason(paths, stage, snapshot)
            or _kind_reason(paths, stage, kind))


def _mode_reason(stage: str, mode: str) -> str:
    """Every mode separates, but only band reads the notes and the lyrics of the separated tracks: piano solo and
    orchestra transcribe the mix, and band does not (the separated piano is). A work without a mode does not separate
    until the user asks for it: "Separate instruments" sets band."""
    if stage in STEM_NOTES_STAGES and mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return REASON_MODE_USES_MIX
    if stage == LYRICS_STAGE and mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return REASON_MODE_NO_LYRICS
    if stage in SEPARATED_STAGES and not mode:
        return REASON_NO_MODE
    if stage == TRANSCRIBE_AUDIO_STAGE and mode == MODE_BAND:
        return REASON_BAND_USES_STEM
    return ""


def _separation_reason(paths: WorkPaths, stage: str, snapshot: WorkSnapshot) -> str:
    """A SW track the curation sent to Discarded (or that the separation did not give) has nothing to split,
    transcribe, curate or sing, and orchestral percussion is not split into drum pieces. Before curate-stems nothing
    is known yet: the steps wait for it."""
    curation, manifest = snapshot.stem_curation, snapshot.manifest
    if stage == LYRICS_STAGE:
        return lyrics_block_reason(manifest, curation)
    if curation is None:
        return (REASON_NO_AUDIBLE_TRACKS if stage == TRACKS_TRANSCRIPTION_STAGE and paths.stems_manifest_file.is_file()
                and not stage_files(paths, stage, snapshot.mode)[0] else "")
    if stage in SPLIT_STAGES:
        source = SPLIT_STAGES[stage]
        if (not stem_curation.is_stem_kept(manifest, curation, source)
                or stem_curation.split_skip_reason(curation, source)):
            return REASON_VOCALS_DISCARDED if stage == SEPARATE_VOCALS_STAGE else REASON_DRUMS_NOT_SPLIT
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE and not stem_curation.is_stem_kept(manifest, curation, stems.PIANO_STEM):
        return REASON_PIANO_DISCARDED
    if stage == SEPARATE_OTHERS_STAGE and not stem_curation.is_stem_kept(manifest, curation, stems.OTHERS_STEM):
        return REASON_OTHER_DISCARDED
    if (stage == TRACKS_TRANSCRIPTION_STAGE and paths.stems_manifest_file.is_file()
            and not stage_files(paths, stage, snapshot.mode)[0]):
        return REASON_NO_AUDIBLE_TRACKS
    return ""


def _kind_reason(paths: WorkPaths, stage: str, kind: MediaKind) -> str:
    """A MIDI already brings its notes and, without a soundfont, has no audio to analyze either. A score brings its
    notes and its own engraving (nothing to transcribe or engrave), and its audio comes from the MIDI and the
    soundfont."""
    if kind == MediaKind.MIDI and stage == TRANSCRIBE_AUDIO_STAGE:
        return REASON_MIDI_NOTES
    if kind == MediaKind.SCORE and stage in (TRANSCRIBE_AUDIO_STAGE, SCORE_STAGE):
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


def derive_stage_state(paths: WorkPaths, stage: str, kind: MediaKind = MediaKind.VIDEO,
                       snapshot: WorkSnapshot | None = None) -> StageState:
    """The state of one step read from the disk; `snapshot` is what `derive_stage_states` already read for all."""
    snapshot = snapshot or read_work_snapshot(paths)
    outputs, inputs = stage_files(paths, stage, snapshot.mode)
    existing = tuple(path for path in outputs if path.is_file())
    source = score_source(paths) if stage == SCORE_STAGE else ""
    required_outputs = outputs[:expected_output_count(stage, outputs)]
    has_output = bool(required_outputs) and all(path.is_file() for path in required_outputs)
    has_output = has_output and (stage != DETECT_MODE_STAGE or bool(snapshot.mode))
    if has_output and stage in SPLIT_STAGES:
        has_output = is_split_done(snapshot, SPLIT_STAGES[stage])
    if has_output and stage == SEPARATE_OTHERS_STAGE:
        has_output = snapshot.has_others_curation
    if not has_output:
        reason = not_applicable_reason(paths, stage, kind, snapshot)
        has_score_notes = any(paths.notes_file(name).is_file() for name in SCORE_NOTE_SOURCES)
        is_provided = ((reason == REASON_MIDI_NOTES and paths.notes_file("midi").is_file())
                       or (reason == REASON_SCORE_NOTES and has_score_notes))
        is_declined = stage == LYRICS_STAGE and not reason and not is_lyrics_wanted(snapshot.document)
        return StageState(stage, StageStatus.NOT_APPLICABLE if reason else StageStatus.MISSING,
                          outputs=existing, note_source=source, is_provided=is_provided, reason=reason,
                          is_declined=is_declined)
    produced = min(path.stat().st_mtime for path in required_outputs)
    newer = next((path for path in inputs if path.is_file() and path.stat().st_mtime > produced), None)
    outdated_reason = ""
    if newer is None and stage == LYRICS_STAGE and is_lyrics_language_changed(paths, snapshot.document):
        newer, outdated_reason = paths.work_file, OUTDATED_LYRICS_LANGUAGE
    return StageState(stage, StageStatus.OUTDATED if newer else StageStatus.DONE,
                      produced_at=datetime.fromtimestamp(produced), outputs=existing, newer_input=newer,
                      note_source=source, outdated_reason=outdated_reason)


def is_split_done(snapshot: WorkSnapshot, source: str) -> bool:
    """separate-vocals or separate-drums already passed over `source`, and if it skipped its model the reason still
    holds: a track the user recovered, or drums answered as a drum kit, has to be split now."""
    manifest = snapshot.manifest
    if manifest is None or not manifest.is_split(source):
        return False
    model = stems.SPLIT_MODEL_FILES[source]
    return model not in manifest.skipped_models or bool(stem_curation.split_skip_reason(snapshot.stem_curation, source))


def expected_output_count(stage: str, outputs: list[Path]) -> int:
    """How many of the first outputs must exist for the step to count as done: the first one, except in
    transcribe-tracks, which needs the notes of all its parts (and its date is the oldest one's), and curate-stems,
    which needs its envelopes and curation.json."""
    return len(outputs) if stage in (TRACKS_TRANSCRIPTION_STAGE, CURATE_STEMS_STAGE) else 1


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
    """Steps missing before `stage` can run; with requires_any, all its candidates if none is there. A required step
    that does not apply to this work (separate-others with a silent "other") is not missing: there is nothing to
    wait for."""
    definition = STAGES_BY_ID[stage]
    missing = [required for required in definition.requires if not is_satisfied(required, states, scheduled)
               and states[required].status != StageStatus.NOT_APPLICABLE
               and not (required == FETCH_STAGE and definition.needs_only_audio and fetch_audio_is_ready(states))]
    if definition.requires_any and not any(is_satisfied(option, states, scheduled)
                                           for option in definition.requires_any):
        missing += [option for option in definition.requires_any
                    if states[option].status != StageStatus.NOT_APPLICABLE]
    return missing


@dataclass
class RemainingPlan:
    steps: list[str] = field(default_factory=list)
    blocked: dict[str, list[str]] = field(default_factory=dict)


def plan_remaining(states: dict[str, StageState], scheduled: set[str]) -> RemainingPlan:
    """What is missing, in pipeline order: each step goes in if its dependencies are done, queued or chosen earlier in
    this same plan. Those that cannot go in stay in `blocked` with what they lack."""
    plan = RemainingPlan()
    planned = set(scheduled)
    for stage in STAGES:
        state = states[stage.id]
        if not stage.is_in_remaining or state.status != StageStatus.MISSING or stage.id in scheduled \
                or state.is_declined:
            continue
        missing = missing_requirements(stage.id, states, planned)
        if missing:
            plan.blocked[stage.id] = missing
            continue
        plan.steps.append(stage.id)
        planned.add(stage.id)
    return plan


NOTES_SUFFIX = ".notes.json"


def mode_dependent_stages(old_mode: str, new_mode: str) -> set[str]:
    """Steps whose applicability changes between the 2 modes (the rule of `_mode_reason`) and every step that needs
    one of them: what changing the mode of a work can recompute. The separation is among them only when one of the
    modes is none (a work from before the modes separates nothing until it has one)."""
    changed = {stage.id for stage in STAGES if _mode_reason(stage.id, old_mode) != _mode_reason(stage.id, new_mode)}
    return changed.union(*(dependent_stages(stage) for stage in changed))


@dataclass(frozen=True)
class ModeChangePlan:
    """What changing the mode of a work does: `steps` are queued in pipeline order; `kept` are the done steps that
    depend on the mode and stay as they are (the notes of the separated tracks when going to piano solo: they are not
    used, but they are not deleted either); `dropped` are those that stop applying; `replaced_edits` are the user's
    corrections a redone step replaces or no longer matches (they are copied to backups/ before)."""

    mode: str
    steps: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()
    replaced_edits: tuple[Path, ...] = ()


def plan_mode_change(paths: WorkPaths, new_mode: str, kind: MediaKind = MediaKind.VIDEO) -> ModeChangePlan:
    """What switching the work to `new_mode` recomputes. Only the steps that depend on the mode count
    (`mode_dependent_stages`), read with the new mode: a missing one runs, and a done one runs again only if a step
    it needs runs in this plan (the score of the new notes). The separation and its curation do not depend on the mode,
    so they are never redone; nothing outdated for other reasons is redone either."""
    snapshot = read_work_snapshot(paths)
    if new_mode not in MODES or new_mode == snapshot.mode or kind in (MediaKind.MIDI, MediaKind.SCORE):
        return ModeChangePlan(new_mode)
    affected = mode_dependent_stages(snapshot.mode, new_mode)
    new_snapshot = replace(snapshot, mode=new_mode)
    steps: list[str] = []
    kept: list[str] = []
    dropped: list[str] = []
    for stage in STAGES:
        if stage.id not in affected or not stage.is_in_remaining:
            continue
        state = derive_stage_state(paths, stage.id, kind, new_snapshot)
        if state.status == StageStatus.NOT_APPLICABLE or state.is_declined:
            if derive_stage_state(paths, stage.id, kind, snapshot).status != StageStatus.NOT_APPLICABLE:
                dropped.append(stage.id)
            continue
        if state.status == StageStatus.MISSING or prerequisite_stages(stage.id) & set(steps):
            steps.append(stage.id)
        else:
            kept.append(stage.id)
    redone = [stage for stage in steps if derive_stage_state(paths, stage, kind, snapshot).status
              in (StageStatus.DONE, StageStatus.OUTDATED)]
    edits = [path for stage in redone for path in replaced_edits(paths, stage)]
    return ModeChangePlan(new_mode, tuple(steps), tuple(kept), tuple(dropped), tuple(edits))


def replaced_edits(paths: WorkPaths, stage: str) -> list[Path]:
    """The user's corrections that redoing `stage` replaces or leaves out of step: lyrics corrected by hand, and the
    hand corrections (`<source>.hands.json`) of the notes it writes again."""
    outputs = redo_impact(paths, stage).backed_up
    edits = [path for path in outputs if path == paths.lyrics_file and is_lyrics_edited(path)]
    sources = [path.name.removesuffix(NOTES_SUFFIX) for path in outputs if path.name.endswith(NOTES_SUFFIX)]
    return edits + [hands for source in sources if (hands := paths.hands_file(source)).is_file()]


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
        return arguments + (["--force"] if is_redo else [])
    if stage == IMPORT_SCORE_STAGE:
        raise CodedError("score-file-required")
    if stage == TRACKS_TRANSCRIPTION_STAGE and is_redo:
        return [stage, str(paths.root), "--redo"]
    if stage == SCORE_STAGE and score_labels is not None:
        return [stage, str(paths.root), *score_labels.to_arguments()]
    return [stage, str(paths.root)]


def stored_mode_document(paths: WorkPaths, document: dict) -> dict:
    """`document` (work.json) with the work's `mode` for `modes.read_mode`: its own or, while work.json does not
    exist yet (fetch goes on with the video), the one detection left in its pending file."""
    if "mode" in document or not paths.pending_mode_file.is_file():
        return document
    return {**document, "mode": json.loads(paths.pending_mode_file.read_text(encoding="utf-8"))}


def read_stored_mode_document(paths: WorkPaths) -> dict:
    """work.json with the work's mode, its own or the pending one (`stored_mode_document`)."""
    return stored_mode_document(paths, read_work_document(paths))


def record_mode(paths: WorkPaths, choice: ModeChoice) -> None:
    """Stores the mode in work.json; while there is no work.json (detection runs while fetch downloads the video) it
    leaves it in the pending file, which `fold_pending_mode` moves into work.json once fetch writes it."""
    if paths.work_file.is_file():
        update_work_document(paths, lambda document: document.update(mode=choice.to_payload()))
        paths.pending_mode_file.unlink(missing_ok=True)
        return
    write_json_atomically(paths.pending_mode_file, choice.to_payload())
    fold_pending_mode(paths)


def record_lyrics_language(paths: WorkPaths, language: str | None) -> None:
    """Sets the lyrics language in work.json (`lyrics_language`), or removes it with None so Whisper detects it.
    Raises CodedError if the work has no work.json."""
    def apply(document: dict) -> None:
        if language:
            document[LYRICS_LANGUAGE_KEY] = language
        else:
            document.pop(LYRICS_LANGUAGE_KEY, None)
    update_work_document(paths, apply)
