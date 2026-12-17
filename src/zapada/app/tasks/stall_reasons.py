"""Why a step went quiet, in concrete words. A step that sends nothing for a while is not necessarily stuck: it may be
reading a model into memory, waiting for graphics memory another program holds or working on one long block on the
processor. The reason comes from the last `phase` event of the running step (docs/formats.md) and, without one, from
what the step is: its id, the processor it runs on and what it extracts or reads."""
from __future__ import annotations

from zapada.app.tasks.jobs import Job, StepProgress
from zapada.app.tasks.step_labels import ENGINE_NAMES, download_name, format_bytes, format_subject, instrument_name
from zapada.app.ui.live_text import translate
from zapada.progress import (
    CPU_DEVICE,
    PHASE_COMPILING_PACKAGES,
    PHASE_DOWNLOADING_MODEL,
    PHASE_LOADING_MODEL,
    PHASE_LOADING_TORCH,
    PHASE_REMOVING_PACKAGES,
    PHASE_SWAPPING_ENGINE,
    PHASE_TESTING_DEVICE,
    PHASE_WAITING_FOR_MEMORY,
)
from zapada.transcription.tracks_transcription import STEP_SEPARATOR
from zapada.works.pipeline import SEPARATION_STAGES

SEPARATION_STEPS = frozenset({"separate-mix", "separate-vocals", "separate-drums", "separate-others"})
DOWNLOAD_STEPS = frozenset({"download-video", "download-audio", "download-model", "download-models",
                            "download-engine", "download-addon", "download-sounds"})
SOURCE_STEPS = frozenset({"metadata", "find-youtube", "read-spotify", "probe-source"})
MEDIA_STEPS = frozenset({"merge", "remux", "proxy", "audio-wav", "thumbnail", "render-midi", "render-mix",
                         "render-audio", "write-audio", "render-frames", "mux-video", "prepare-export"})
SPECTROGRAM_STEPS = frozenset({"cqt", "write-tiles"})
ANALYSIS_STEPS = frozenset({"chroma", "chords", "features", "boundaries", "labels", "track-beats", "write-beats"})
SCORE_READING_STEPS = frozenset({"audiveris", "extract", "repair", "convert-score"})
SCORE_BUILDING_STEPS = frozenset({"read-notes", "tempo-map", "quantize", "build-score", "write-musicxml", "engrave"})
LYRICS_STEPS = frozenset({"transcribe-vocals", "align-words"})
INSTALL_STEPS = frozenset({"prepare-engine", "install-engine", "check-engine"})
WRITE_STEPS = frozenset({"write-stems", "write-curation", "write-lyrics", "write-notes", "write-midi", "write-score",
                         "work-file", "copy-source", "write-package"})


def bare_step_id(step_id: str) -> str:
    """`bass:transcribe` is the step `transcribe` of the part `bass`."""
    return step_id.rsplit(STEP_SEPARATOR, 1)[1] if STEP_SEPARATOR in step_id else step_id


def model_name(model: str) -> str:
    """`kind:name` of a phase (the same items as the downloads' subject) as a person reads it; `engine:<id>` is a
    bundled engine."""
    kind, _, name = model.partition(":")
    if kind == "engine":
        return translate("StallReasons", "the {engine} model").format(engine=ENGINE_NAMES.get(name, name))
    return download_name(model) or name


def with_size(name: str, size_mb: float | None) -> str:
    return f"{name} ({format_bytes(size_mb * 1_000_000)})" if size_mb else name


def describe_phase(phase: dict) -> str:
    """The reason a step gives while it is in a phase it announced; empty for a phase this version does not know."""
    kind, detail = phase.get("phase"), phase.get("detail") or {}
    if kind == PHASE_LOADING_MODEL:
        model = with_size(model_name(str(detail.get("model", ""))), detail.get("size_mb"))
        if detail.get("device") == CPU_DEVICE:
            return translate("StallReasons", "Loading {model} into memory. This can take a minute the first time."
                             ).format(model=model)
        return translate("StallReasons", "Loading {model} into the graphics card. This can take a minute the first "
                                         "time.").format(model=model)
    if kind == PHASE_WAITING_FOR_MEMORY:
        return translate("StallReasons", "Waiting for {needed} of free graphics memory ({free} free now); another app "
                                         "is using it. Close what you do not need and it goes on by itself.").format(
            needed=format_bytes(float(detail.get("needed_mb", 0)) * 1_000_000),
            free=format_bytes(float(detail.get("free_mb", 0)) * 1_000_000))
    if kind == PHASE_DOWNLOADING_MODEL:
        model = with_size(model_name(str(detail.get("model", ""))), detail.get("size_mb"))
        return translate("StallReasons", "Starting the download of {model}. The connection may be slow; if it drops, "
                                         "retrying resumes where it stopped.").format(model=model)
    return describe_engine_phase(kind, detail)


def describe_engine_phase(kind: str | None, detail: dict) -> str:
    """The stretches of an AI engine update and its check, in plain words."""
    if kind == PHASE_REMOVING_PACKAGES:
        return translate("StallReasons", "Removing the packages the new version replaces, such as {names}.").format(
            names=str(detail.get("names", "")))
    if kind == PHASE_COMPILING_PACKAGES:
        return translate("StallReasons", "Preparing the installed packages so every later start is quick. On a slow "
                                         "disk this can take a few minutes.")
    if kind == PHASE_SWAPPING_ENGINE:
        return translate("StallReasons", "Putting the new engine in place and deleting the old one. It has tens of "
                                         "thousands of files and can take a few minutes.")
    if kind == PHASE_LOADING_TORCH:
        return translate("StallReasons", "Loading PyTorch, the library the engine computes with. It is very large "
                                         "and the first load can take a minute.")
    if kind == PHASE_TESTING_DEVICE:
        if detail.get("device") == CPU_DEVICE:
            return translate("StallReasons", "Testing the processor with a small calculation.")
        return translate("StallReasons", "Testing the graphics card with a small calculation.")
    return ""


def instrument_of(job: Job, step: StepProgress) -> str:
    """The instrument a part's steps read, from the subject its first step announced (same group)."""
    for candidate in job.steps:
        if candidate.group == step.group and candidate.subject.get("kind") == "instrument":
            items = candidate.subject.get("items") or []
            if items:
                return instrument_name(items[0])
    return ""


def describe_step(job: Job, step: StepProgress) -> str:
    """What the step is likely doing, from its id, its processor and its subject."""
    step_id = bare_step_id(step.id)
    is_on_cpu = step.device == CPU_DEVICE or job.is_forced_cpu
    if step_id in SEPARATION_STEPS:
        if is_on_cpu:
            return translate("StallReasons", "Separating on the processor is slow, it keeps going")
        # The Mega's heads subject only names its pass: the reason then names no tracks.
        tracks = format_subject(step.subject) if step.subject.get("kind") == "tracks" else ""
        if tracks:
            return translate("StallReasons", "Separating {tracks} on the graphics card. One block of a long song can "
                                             "take a while.").format(tracks=tracks)
        return translate("StallReasons", "Separating on the graphics card. One block of a long song can take a "
                                         "while.")
    if step_id == "transcribe":
        instrument = instrument_of(job, step)
        if instrument and is_on_cpu:
            return translate("StallReasons", "Transcribing the {instrument} on the processor. A long track takes "
                                             "minutes between updates.").format(instrument=instrument)
        if instrument:
            return translate("StallReasons", "Transcribing the {instrument} on the graphics card. A long track can "
                                             "take a while.").format(instrument=instrument)
        return translate("StallReasons", "Transcribing the notes. A long track takes minutes between updates.")
    if step_id in LYRICS_STEPS:
        return translate("StallReasons", "Working on the whole song for the lyrics. A long song takes minutes "
                                         "between updates.")
    if step_id in DOWNLOAD_STEPS:
        return translate("StallReasons", "Downloading: the server or the connection stopped answering. Wait a "
                                         "little; cancelling and retrying resumes where it stopped.")
    if step_id in SOURCE_STEPS:
        return translate("StallReasons", "Waiting for the website or the file to answer. A slow connection or a busy "
                                         "site can take a minute.")
    if step_id in MEDIA_STEPS:
        return translate("StallReasons", "Encoding the audio and video. A long file takes several minutes.")
    if step_id in SPECTROGRAM_STEPS:
        return translate("StallReasons", "Drawing the spectrogram on the processor. A long song takes several "
                                         "minutes.")
    if step_id in ANALYSIS_STEPS:
        return translate("StallReasons", "Analyzing the whole song on the processor. A long song takes minutes "
                                         "between updates.")
    if step_id in SCORE_READING_STEPS:
        return translate("StallReasons", "Reading the score pages. A scanned score with many pages takes several "
                                         "minutes.")
    if step_id in SCORE_BUILDING_STEPS:
        return translate("StallReasons", "Building the score from the notes. A long piece takes a few minutes.")
    if step_id in INSTALL_STEPS:
        return translate("StallReasons", "Installing the AI engine: it unpacks very large files and can go quiet "
                                         "for minutes.")
    if step_id in WRITE_STEPS:
        return translate("StallReasons", "Saving the files to the disk. A slow or nearly full disk can delay it.")
    if step_id == "check-memory":
        return translate("StallReasons", "Checking the free graphics memory.")
    if step_id in ("measure-stems", "classify-drums", "name-stems", "read-audio", "check-track", "find-notes",
                   "check-presence", "detect-hits", "find-sounds"):
        return translate("StallReasons", "Listening to the tracks on the processor. A long song takes minutes "
                                         "between updates.")
    if step_id in ("load-model", "load-models"):
        return translate("StallReasons", "Loading the model into memory. This can take a minute the first time.")
    return ""


def is_separating_on_cpu(job: Job) -> bool:
    """A separation step that runs on the processor, the one the person asked for or the one the machine has."""
    return job.stage in SEPARATION_STAGES and (
        job.is_forced_cpu or any(step.device == CPU_DEVICE for step in job.steps))


def describe_reason(job: Job) -> str:
    """The reason of the running step of `job`: its phase if it announced one, otherwise what the step is; a separation
    on the processor whose step id is not known keeps the separation sentence. Empty if nothing is known."""
    step = job.current_step
    reason = describe_phase(step.phase) or describe_step(job, step) if step is not None else ""
    if not reason and is_separating_on_cpu(job):
        return translate("StallReasons", "Separating on the processor is slow, it keeps going")
    return reason
