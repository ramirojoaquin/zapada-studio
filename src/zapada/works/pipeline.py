"""Steps of a work's pipeline: their order, their dependencies and their state read from the files (docs/formats.md).

This is the only place of the dependency graph: the app uses it to "run what is missing", to explain why a step cannot
run yet and to know what a redo replaces. The state always comes from the disk (which outputs exist and their dates),
never from what the app remembers; "running" and "failed" are added by the app from its queue.
"""
from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import unquote, urlparse

from zapada.errors import CodedError
from zapada.files import write_json_atomically
from zapada.lyrics.document import LYRICS_LANGUAGE_KEY, read_fixed_language, read_lyrics_language
from zapada.separation import stems
from zapada.works.media import MediaKind
from zapada.works.modes import MODE_BAND, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice, mode_value
from zapada.works.stages import (
    ANALYZE_STAGE,
    CHORDS_STAGE,
    CLEAN_AUDIO_STAGE,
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
# one obra.json asks for.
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


# The whole separation of a band: the 6 tracks, the vocals, the drums and "other" with its curation. No step that reads
# notes of a separated track starts before all of them finish (docs/app.md, "Orden del pipeline en banda"): a track can
# change until the end (the curation folds heads of "other" into the SW tracks) and notes read earlier would be stale.
SEPARATION_STAGES = (SEPARATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, SEPARATE_DRUMS_STAGE, SEPARATE_OTHERS_STAGE)

STAGES: tuple[Stage, ...] = (
    Stage(FETCH_STAGE, is_in_remaining=False, weight=4),
    Stage(DETECT_MODE_STAGE, requires=(FETCH_STAGE,), is_in_remaining=False, weight=1, resource=Resource.GPU,
          needs_only_audio=True),
    Stage(SEPARATE_STEMS_STAGE, requires=(DETECT_MODE_STAGE,), weight=8, resource=Resource.GPU, needs_only_audio=True),
    Stage(TRANSCRIBE_AUDIO_STAGE, requires=(FETCH_STAGE,), weight=4, resource=Resource.GPU, needs_only_audio=True),
    Stage(ANALYZE_STAGE, requires=(FETCH_STAGE,), weight=1, needs_only_audio=True),
    Stage(SEPARATE_VOCALS_STAGE, requires=(SEPARATE_STEMS_STAGE,), weight=10, resource=Resource.GPU,
          needs_only_audio=True),
    # The lyrics only need the lead vocals: they run as soon as those exist, while the separation goes on.
    Stage(LYRICS_STAGE, requires=(SEPARATE_VOCALS_STAGE,), weight=2, resource=Resource.GPU),
    Stage(SEPARATE_DRUMS_STAGE, requires=(SEPARATE_STEMS_STAGE,), weight=5, resource=Resource.GPU,
          needs_only_audio=True),
    # The longest part of the separation goes last, so the lyrics arrive earlier.
    Stage(SEPARATE_OTHERS_STAGE, requires=(SEPARATE_STEMS_STAGE,), weight=20, resource=Resource.GPU,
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
)
STAGES_BY_ID = {stage.id: stage for stage in STAGES}
# On-demand steps are requested from the open work, stay out of "run what is missing" and get a row at the end of the
# jobs panel once the queue had one of the work. The queue needs to know what they wait for: transcribing one track
# (docs/formats.md, "Notas por pista") reads the separated tracks; the mix proxy and the exports wait for nothing (they
# use what the work already has).
ON_DEMAND_STAGES: tuple[Stage, ...] = (
    Stage(MIX_PROXY_STAGE, is_in_remaining=False),
    Stage(TRACK_TRANSCRIPTION_STAGE, requires=SEPARATION_STAGES, is_in_remaining=False, weight=2),
    Stage(EXPORT_VIDEO_STAGE, is_in_remaining=False),
    Stage(EXPORT_AUDIO_STAGE, is_in_remaining=False),
    Stage(CLEAN_AUDIO_STAGE, is_in_remaining=False),
    Stage(EXPORT_WORK_STAGE, is_in_remaining=False),
)
ON_DEMAND_STAGES_BY_ID = {stage.id: stage for stage in ON_DEMAND_STAGES}


def find_stage(stage: str) -> Stage | None:
    """The definition of a pipeline or on-demand step; None if it is neither."""
    return STAGES_BY_ID.get(stage) or ON_DEMAND_STAGES_BY_ID.get(stage)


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
SEPARATION_STEPS = (SEPARATE_STEMS_STAGE, SEPARATE_VOCALS_STAGE, LYRICS_STAGE, SEPARATE_DRUMS_STAGE,
                    SEPARATE_OTHERS_STAGE, TRACKS_TRANSCRIPTION_STAGE, SCORE_STAGE)


def import_steps(kind: MediaKind, mode: str) -> list[str]:
    """Steps queued when importing a work with the requested mode ("detect" or one of MODES). Piano solo and orchestra
    follow the usual pipeline (orchestra is provisional: Transkun over the mix). Band separates before transcribing and
    detection goes first: what follows those steps is queued by the import according to their result
    (ImportSession), not by this list. MIDI and score works have no audio to separate."""
    if kind in (MediaKind.MIDI, MediaKind.SCORE) or mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return pipeline_steps(kind)
    return [DETECT_MODE_STAGE, ANALYZE_STAGE] if mode == "detect" else [SEPARATE_STEMS_STAGE, ANALYZE_STAGE]


def separation_steps(wants_lyrics: bool = True) -> list[str]:
    """SEPARATION_STEPS without the lyrics if the work declined them at import."""
    return [stage for stage in SEPARATION_STEPS if wants_lyrics or stage != LYRICS_STAGE]


def is_video_wanted(document: dict) -> bool:
    """Whether the video was requested at import (obra.json `is_video_wanted`; without the key, yes)."""
    return document.get("is_video_wanted", True) is not False


def is_lyrics_wanted(document: dict) -> bool:
    """Whether transcribing the lyrics was requested at import (obra.json `is_lyrics_wanted`; without the key, yes)."""
    return document.get("is_lyrics_wanted", True) is not False


def mode_steps(mode: str) -> tuple[str, ...]:
    """Everything a recorded work runs in that mode, not counting fetch and detection."""
    if mode == MODE_BAND:
        return (ANALYZE_STAGE, *SEPARATION_STEPS)
    return tuple(pipeline_steps(MediaKind.VIDEO))


def shared_steps(modes: tuple[str, ...]) -> list[str]:
    """What serves every mode of `modes` and can run before choosing one: the steps all of them run whose dependencies
    are shared too (or are fetch and detection), in the order of STAGES. Between band and orchestra it is only
    `analyze`: the score is shared as well, but it comes from notes each mode gets differently."""
    common = set.intersection(*(set(mode_steps(mode)) for mode in modes))
    shared: list[str] = []
    for stage in STAGES:
        if stage.id in common and prerequisite_stages(stage.id) <= {FETCH_STAGE, DETECT_MODE_STAGE, *shared}:
            shared.append(stage.id)
    return shared


def steps_after_detection(mode: str) -> list[str]:
    """What follows the detection: the usual pipeline, or the separation if it found a band."""
    return [SEPARATE_STEMS_STAGE] if mode == MODE_BAND else [TRANSCRIBE_AUDIO_STAGE, SCORE_STAGE]


def announced_steps(mode: str, wants_lyrics: bool = True) -> list[str]:
    """What an import in that mode still has ahead and the progress dialog already shows as pending: without a mode
    (detection) the notes and the score, with band the whole separation and what follows it (the exact list is only
    known after separating: without vocals there are no lyrics), with piano solo or orchestra the usual pipeline. It is
    only what is announced: `steps_after_detection` and `steps_after_separation` decide what is queued."""
    if mode == MODE_BAND:
        return separation_steps(wants_lyrics)
    if mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return steps_after_detection(mode)
    return [TRACKS_TRANSCRIPTION_STAGE, SCORE_STAGE]


def steps_after_separation(paths: WorkPaths, wants_lyrics: bool = True) -> list[str]:
    """What follows separate-stems: separating the vocals (and right after, their lyrics), the drums and "other" with
    its curation; only then transcribing the notes of every track and, last, the score. Without vocals there are no
    lyrics, without "other" there is nothing to curate and, if the piano came out empty, there are no notes to engrave.
    With the lyrics declined at import (`wants_lyrics` false) they are not queued."""
    snapshot = read_work_snapshot(paths)
    has_vocals = snapshot.manifest is None or any(stems.is_stem_audible(snapshot.manifest, name)
                                                  for name in ("vocals", "lead_vocals"))
    steps = [SEPARATE_VOCALS_STAGE, *([LYRICS_STAGE] if has_vocals and wants_lyrics else []), SEPARATE_DRUMS_STAGE]
    if derive_stage_state(paths, SEPARATE_OTHERS_STAGE, snapshot=snapshot).status != StageStatus.NOT_APPLICABLE:
        steps.append(SEPARATE_OTHERS_STAGE)
    steps.append(TRACKS_TRANSCRIPTION_STAGE)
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
    obra.json, the mode (from obra.json or the pending file) and the separation manifest."""

    document: dict
    mode: str
    manifest: stems.StemsManifest | None


def read_work_snapshot(paths: WorkPaths) -> WorkSnapshot:
    document = read_work_document(paths)
    return WorkSnapshot(document, mode_value(stored_mode_document(paths, document)),
                        stems.read_manifest_or_none(paths.stems_manifest_file))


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
    if stage == TRACKS_TRANSCRIPTION_STAGE:
        # Imported here: the parts of a work come from the curation of the separation, whose modules load SciPy, and
        # reading the state of the steps (the app's jobs panel, every CLI step) must stay light.
        from zapada.transcription.tracks_transcription import expected_notes_files
        return expected_notes_files(paths), [paths.stems_manifest_file, paths.curation_file]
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
REASON_MODE_NO_SEPARATION = "mode-no-separation"
REASON_BAND_USES_STEM = "band-uses-stem"
REASON_PIANO_STEM_SILENT = "piano-stem-silent"
REASON_OTHER_STEM_SILENT = "other-stem-silent"
REASON_NO_MODE = "no-mode"
REASON_NO_LEAD_VOCALS = "no-lead-vocals"
REASON_LEAD_VOCALS_SILENT = "lead-vocals-silent"
REASON_NO_AUDIBLE_TRACKS = "no-audible-tracks"

# Steps that only read the work's audio: without audio (a MIDI or a score without a soundfont) there is nothing to
# analyze.
AUDIO_ANALYSIS_STAGES = (ANALYZE_STAGE, CHORDS_STAGE, STRUCTURE_STAGE)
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
    return (_mode_reason(stage, snapshot.mode) or _separation_reason(paths, stage, snapshot.manifest)
            or _kind_reason(paths, stage, kind))


def _mode_reason(stage: str, mode: str) -> str:
    """Only band separates. In band the mix is not transcribed (the separated piano is). A work without a mode does not
    separate until the user asks for it: "Separate instruments" sets band."""
    if stage in SEPARATED_STAGES and mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        return REASON_MODE_NO_SEPARATION
    if stage in SEPARATED_STAGES and not mode:
        return REASON_NO_MODE
    if stage == TRANSCRIBE_AUDIO_STAGE and mode == MODE_BAND:
        return REASON_BAND_USES_STEM
    return ""


def _separation_reason(paths: WorkPaths, stage: str, manifest: stems.StemsManifest | None) -> str:
    """A separated track that came out silent has nothing to transcribe, curate or sing."""
    if stage == LYRICS_STAGE:
        return lyrics_block_reason(manifest)
    if stage == PIANO_STEM_TRANSCRIPTION_STAGE and manifest is not None and not stems.is_stem_audible(manifest):
        return REASON_PIANO_STEM_SILENT
    if (stage == SEPARATE_OTHERS_STAGE and manifest is not None
            and not stems.is_stem_audible(manifest, stems.OTHERS_STEM)):
        return REASON_OTHER_STEM_SILENT
    if stage == TRACKS_TRANSCRIPTION_STAGE and paths.stems_manifest_file.is_file() and not stage_files(paths, stage)[0]:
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


def lyrics_block_reason(manifest: stems.StemsManifest | None) -> str:
    """Why there are no lyrics to transcribe ("" if there can be): the vocals came out silent, or they were already
    split and gave no lead vocals. Before splitting the vocals the lyrics are pending, not "n/a": they wait for
    separate-vocals."""
    if manifest is None:
        return ""
    if manifest.entry("vocals") is not None and not stems.is_stem_audible(manifest, "vocals"):
        return REASON_LEAD_VOCALS_SILENT
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None:
        return REASON_NO_LEAD_VOCALS if manifest.is_split("vocals") else ""
    if not stems.is_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        return REASON_LEAD_VOCALS_SILENT
    return ""


def derive_stage_state(paths: WorkPaths, stage: str, kind: MediaKind = MediaKind.VIDEO,
                       snapshot: WorkSnapshot | None = None) -> StageState:
    """The state of one step read from the disk; `snapshot` is what `derive_stage_states` already read for all."""
    snapshot = snapshot or read_work_snapshot(paths)
    outputs, inputs = stage_files(paths, stage)
    existing = tuple(path for path in outputs if path.is_file())
    source = score_source(paths) if stage == SCORE_STAGE else ""
    required_outputs = outputs[:expected_output_count(stage, outputs)]
    has_output = bool(required_outputs) and all(path.is_file() for path in required_outputs)
    has_output = has_output and (stage != DETECT_MODE_STAGE or bool(snapshot.mode))
    if has_output and stage in SPLIT_STAGES:
        has_output = snapshot.manifest is not None and snapshot.manifest.is_split(SPLIT_STAGES[stage])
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


def expected_output_count(stage: str, outputs: list[Path]) -> int:
    """How many of the first outputs must exist for the step to count as done: the first one, except in
    transcribe-tracks, which needs the notes of all its parts (and its date is the oldest one's)."""
    return len(outputs) if stage == TRACKS_TRANSCRIPTION_STAGE else 1


def is_lyrics_language_changed(paths: WorkPaths, document: dict) -> bool:
    """Whether the written lyrics do not match the language obra.json asks for (`lyrics_language`). An invalid value
    in obra.json is logged and marks nothing: the step itself rejects it with its error when it runs."""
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
        return RedoImpact(tuple(existing), generated)
    return RedoImpact(tuple(existing), ())


def backup_outputs(paths: WorkPaths, stage: str, now: datetime | None = None) -> Path | None:
    """Copies what `stage` is about to replace to Transcripcion/backups/<date>-<step>/, keeping their paths relative to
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
    """The local source file of a work (a file:// source_url), or None if it came from a web URL."""
    parsed = urlparse(str(document.get("source_url", "")))
    return Path(unquote(parsed.path)) if parsed.scheme == "file" else None


def stage_arguments(stage: str, paths: WorkPaths, document: dict, is_redo: bool) -> list[str]:
    """CLI arguments to run a step of the work. import-score needs the score file, which the app provides."""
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
    return [stage, str(paths.root)]


def stored_mode_document(paths: WorkPaths, document: dict) -> dict:
    """`document` (obra.json) with the work's `mode` for `modes.read_mode`: its own or, while obra.json does not
    exist yet (fetch goes on with the video), the one detection left in its pending file."""
    if "mode" in document or not paths.pending_mode_file.is_file():
        return document
    return {**document, "mode": json.loads(paths.pending_mode_file.read_text(encoding="utf-8"))}


def read_stored_mode_document(paths: WorkPaths) -> dict:
    """obra.json with the work's mode, its own or the pending one (`stored_mode_document`)."""
    return stored_mode_document(paths, read_work_document(paths))


def record_mode(paths: WorkPaths, choice: ModeChoice) -> None:
    """Stores the mode in obra.json; while there is no obra.json (detection runs while fetch downloads the video) it
    leaves it in the pending file, which `fold_pending_mode` moves into obra.json once fetch writes it."""
    if paths.work_file.is_file():
        update_work_document(paths, lambda document: document.update(mode=choice.to_payload()))
        paths.pending_mode_file.unlink(missing_ok=True)
        return
    write_json_atomically(paths.pending_mode_file, choice.to_payload())
    fold_pending_mode(paths)


def record_lyrics_language(paths: WorkPaths, language: str | None) -> None:
    """Sets the lyrics language in obra.json (`lyrics_language`), or removes it with None so Whisper detects it.
    Raises CodedError if the work has no obra.json."""
    def apply(document: dict) -> None:
        if language:
            document[LYRICS_LANGUAGE_KEY] = language
        else:
            document.pop(LYRICS_LANGUAGE_KEY, None)
    update_work_document(paths, apply)
