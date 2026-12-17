"""Step texts: the stable ids of the progress protocol and of the pipeline are translated here with tr(), and the
progress (bytes, seconds, frames, segments) is formatted in the interface language. The CLI never sends prose."""
from __future__ import annotations

import math
from collections.abc import Iterable

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.app import i18n
from zapada.app.ui.data_names import head_name, instrument_name, name_text, track_name
from zapada.app.ui.display_format import format_clock
from zapada.app.ui.live_text import translate
from zapada.audio.track_tree import NameKind, NodeName, named_percussion_tracks
from zapada.runtime import addons, first_start_downloads, model_downloads
from zapada.separation.percussion_tracks import tracks_of_found_items
from zapada.separation.stem_curation import DRUM_KIT, PERCUSSION, read_confirmed_drums_kind
from zapada.separation.stems import STEMS_FROM_DRUMS
from zapada.transcription.track_notes import UNIT_SEPARATOR, is_curated_unit, track_argument
from zapada.transcription.tracks_transcription import GROUP_PREFIX, STEP_SEPARATOR
from zapada.works import pipeline
from zapada.works.stages import IMPORT_SCORE_STAGE, SCORE_STAGE, TRACK_TRANSCRIPTION_STAGE
from zapada.works.work import WorkPaths

STAGE_LABELS = {
    "fetch": QT_TRANSLATE_NOOP("Pipeline", "Download"),
    "separate-stems": QT_TRANSLATE_NOOP("Pipeline", "General separation"),
    "curate-stems": QT_TRANSLATE_NOOP("Pipeline", "Recognize the instruments"),
    "transcribe-piano-stem": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the separated piano"),
    "analyze": QT_TRANSLATE_NOOP("Pipeline", "Spectrogram of the full mix"),
    "analyze-track": QT_TRANSLATE_NOOP("Pipeline", "Spectrogram of a track"),
    "analyze-tracks": QT_TRANSLATE_NOOP("Pipeline", "Spectrogram of the separated tracks"),
    "chords": QT_TRANSLATE_NOOP("Pipeline", "Work out the chords"),
    "structure": QT_TRANSLATE_NOOP("Pipeline", "Find verses and choruses"),
    "beats": QT_TRANSLATE_NOOP("Pipeline", "Find the beat"),
    "score": QT_TRANSLATE_NOOP("Pipeline", "Score"),
    "import-score": QT_TRANSLATE_NOOP("Pipeline", "Import score"),
    "separate-vocals": QT_TRANSLATE_NOOP("Pipeline", "Fine separation: vocals"),
    "lyrics": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the lyrics"),
    "separate-drums": QT_TRANSLATE_NOOP("Pipeline", "Fine separation: drums"),
    "mix-proxy": QT_TRANSLATE_NOOP("Pipeline", "Optimize the mix"),
    "separate-others": QT_TRANSLATE_NOOP("Pipeline", "Fine separation: the rest"),
    "transcribe-track": QT_TRANSLATE_NOOP("Pipeline", "Transcribe a part"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the notes"),
    "export-video": QT_TRANSLATE_NOOP("Pipeline", "Export video"),
    "export-audio": QT_TRANSLATE_NOOP("Pipeline", "Export audio"),
    "export-work": QT_TRANSLATE_NOOP("Pipeline", "Export the work"),
    "export-score": QT_TRANSLATE_NOOP("Pipeline", "Export the score"),
    "install-engines": QT_TRANSLATE_NOOP("Pipeline", "Install the AI engine"),
    "install-addon": QT_TRANSLATE_NOOP("Pipeline", "Install a program"),
    "install-sounds": QT_TRANSLATE_NOOP("Pipeline", "Download instrument sounds"),
    "sing-lyrics": QT_TRANSLATE_NOOP("Pipeline", "Sing the lyrics with the synthetic voice"),
}

# What each step's current version does better, one line (the text of zapada.works.step_versions.STEP_VERSIONS, which a
# test keeps equal to this one): the Reprocess notice shows it next to each outdated step.
STEP_IMPROVEMENTS = {
    "separate-stems": QT_TRANSLATE_NOOP("StepImprovements", "Separates the 6 instruments with the current model."),
    "curate-stems": QT_TRANSLATE_NOOP("StepImprovements",
                                      "Names each of the 6 tracks by the instrument it hears and asks when its name is "
                                      "wrong."),
    "separate-vocals": QT_TRANSLATE_NOOP("StepImprovements", "Splits the lead and backing vocals."),
    "separate-drums": QT_TRANSLATE_NOOP("StepImprovements",
                                        "Splits percussion into its instruments too, each named by its sound."),
    "separate-others": QT_TRANSLATE_NOOP("StepImprovements",
                                         "Our own classifier decides the instrument when several separated tracks "
                                         "hold the same sound, and asks by family when it is not sure."),
    "analyze-tracks": QT_TRANSLATE_NOOP("StepImprovements", "Draws the spectrogram of each separated track."),
    "analyze": QT_TRANSLATE_NOOP("StepImprovements", "Draws the spectrogram with the current resolution."),
    "beats": QT_TRANSLATE_NOOP("StepImprovements",
                               "Steadier bars: syncopated accents and off-beats no longer count as beats."),
    "lyrics": QT_TRANSLATE_NOOP("StepImprovements", "Transcribes the lyrics with their words and syllables."),
    "transcribe-tracks": QT_TRANSLATE_NOOP("StepImprovements",
                                           "Tries several engines on each track and keeps the one whose notes best "
                                           "match its audio; a higher sensitivity finds more notes."),
    "score": QT_TRANSLATE_NOOP("StepImprovements",
                               "Keeps one meter for the whole song and names each percussion staff."),
    "chords": QT_TRANSLATE_NOOP("StepImprovements",
                                "Reads the general chords and their expanded colors from the audio and the notes of "
                                "the accompaniment and the bass."),
    "structure": QT_TRANSLATE_NOOP("StepImprovements", "Finds the sections of the song."),
    "sing-lyrics": QT_TRANSLATE_NOOP("StepImprovements",
                                     "Sings the lyrics over the lead vocals notes with the CHiAKi voice."),
}

# Short name of what a running job does, as a gerund, for the indicator of the top bar.
ACTIVE_STAGE_LABELS = {
    "fetch": QT_TRANSLATE_NOOP("ActiveJobs", "Downloading"),
    "separate-stems": QT_TRANSLATE_NOOP("ActiveJobs", "General separation"),
    "curate-stems": QT_TRANSLATE_NOOP("ActiveJobs", "Recognizing the instruments"),
    "transcribe-piano-stem": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the piano"),
    "analyze": QT_TRANSLATE_NOOP("ActiveJobs", "Computing the spectrogram of the mix"),
    "analyze-track": QT_TRANSLATE_NOOP("ActiveJobs", "Computing the spectrogram of a track"),
    "analyze-tracks": QT_TRANSLATE_NOOP("ActiveJobs", "Computing the spectrograms of the tracks"),
    "chords": QT_TRANSLATE_NOOP("ActiveJobs", "Working out the chords"),
    "structure": QT_TRANSLATE_NOOP("ActiveJobs", "Finding verses and choruses"),
    "beats": QT_TRANSLATE_NOOP("ActiveJobs", "Finding the beat"),
    "score": QT_TRANSLATE_NOOP("ActiveJobs", "Generating the score"),
    "import-score": QT_TRANSLATE_NOOP("ActiveJobs", "Importing the score"),
    "separate-vocals": QT_TRANSLATE_NOOP("ActiveJobs", "Fine separation of the vocals"),
    "lyrics": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the lyrics"),
    "separate-drums": QT_TRANSLATE_NOOP("ActiveJobs", "Fine separation of the drums"),
    "mix-proxy": QT_TRANSLATE_NOOP("ActiveJobs", "Optimizing the mix"),
    "separate-others": QT_TRANSLATE_NOOP("ActiveJobs", "Fine separation of the rest"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the notes"),
    "export-video": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the video"),
    "export-audio": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the audio"),
    "export-work": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the work"),
    "export-score": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the score"),
    "install-engines": QT_TRANSLATE_NOOP("ActiveJobs", "Installing the AI engine"),
    "install-addon": QT_TRANSLATE_NOOP("ActiveJobs", "Installing a program"),
    "install-sounds": QT_TRANSLATE_NOOP("ActiveJobs", "Downloading instrument sounds"),
    "sing-lyrics": QT_TRANSLATE_NOOP("ActiveJobs", "Singing the lyrics with the synthetic voice"),
}

# The step that splits the drums: its texts follow what the curation took them for (a drum kit or percussion), by the
# tables below; while that is unknown it keeps the texts of STAGE_LABELS and the others, which say "drums".
DRUMS_STAGE = "separate-drums"
DRUMS_STAGE_LABELS = {
    DRUM_KIT: QT_TRANSLATE_NOOP("Pipeline", "Fine separation: drum kit"),
    PERCUSSION: QT_TRANSLATE_NOOP("Pipeline", "Fine separation: percussion"),
}
DRUMS_ACTIVE_LABELS = {
    DRUM_KIT: QT_TRANSLATE_NOOP("ActiveJobs", "Fine separation of the drum kit"),
    PERCUSSION: QT_TRANSLATE_NOOP("ActiveJobs", "Fine separation of the percussion"),
}
DRUMS_DESCRIPTIONS = {
    DRUM_KIT: QT_TRANSLATE_NOOP("StageDescriptions", "Each piece of the kit in its own track"),
    PERCUSSION: QT_TRANSLATE_NOOP("StageDescriptions", "Each percussion instrument in its own track"),
}

STEP_LABELS = {
    "metadata": QT_TRANSLATE_NOOP("Steps", "Read the video information"),
    "download-video": QT_TRANSLATE_NOOP("Steps", "Download the video"),
    "download-audio": QT_TRANSLATE_NOOP("Steps", "Download the audio"),
    "merge": QT_TRANSLATE_NOOP("Steps", "Merge video and audio"),
    "probe-source": QT_TRANSLATE_NOOP("Steps", "Read the file"),
    "copy-source": QT_TRANSLATE_NOOP("Steps", "Copy the file into the work"),
    "read-midi": QT_TRANSLATE_NOOP("Steps", "Read the MIDI notes"),
    "write-package": QT_TRANSLATE_NOOP("Steps", "Write the work package"),
    "render-midi": QT_TRANSLATE_NOOP("Steps", "Render the MIDI to audio"),
    "read-spotify": QT_TRANSLATE_NOOP("Steps", "Read the Spotify track"),
    "find-youtube": QT_TRANSLATE_NOOP("Steps", "Find the song on YouTube"),
    "remux": QT_TRANSLATE_NOOP("Steps", "Copy the video into the work"),
    "proxy": QT_TRANSLATE_NOOP("Steps", "Create the playback proxy"),
    "audio-wav": QT_TRANSLATE_NOOP("Steps", "Extract the audio"),
    "thumbnail": QT_TRANSLATE_NOOP("Steps", "Make the thumbnail"),
    "work-file": QT_TRANSLATE_NOOP("Steps", "Save the work file"),
    "load-model": QT_TRANSLATE_NOOP("Steps", "Load the model"),
    "read-audio": QT_TRANSLATE_NOOP("Steps", "Read the audio"),
    "transcribe": QT_TRANSLATE_NOOP("Steps", "Transcribe the notes"),
    "write-notes": QT_TRANSLATE_NOOP("Steps", "Save the notes"),
    "write-midi": QT_TRANSLATE_NOOP("Steps", "Save the MIDI"),
    "write-score": QT_TRANSLATE_NOOP("Steps", "Save the score"),
    "download-engine": QT_TRANSLATE_NOOP("Steps", "Download the AI engine"),
    "prepare-engine": QT_TRANSLATE_NOOP("Steps", "Prepare the new AI engine"),
    "install-engine": QT_TRANSLATE_NOOP("Steps", "Install the AI engine"),
    "check-engine": QT_TRANSLATE_NOOP("Steps", "Check the AI engine"),
    "download-models": QT_TRANSLATE_NOOP("Steps", "Download the models and programs"),
    "download-addon": QT_TRANSLATE_NOOP("Steps", "Download the program"),
    "install-addon": QT_TRANSLATE_NOOP("Steps", "Install the program"),
    "download-sounds": QT_TRANSLATE_NOOP("Steps", "Download instrument sounds"),
    "cqt": QT_TRANSLATE_NOOP("Steps", "Compute the spectrogram"),
    "write-tiles": QT_TRANSLATE_NOOP("Steps", "Save the spectrogram tiles"),
    "read-notes": QT_TRANSLATE_NOOP("Steps", "Read the notes"),
    "tempo-map": QT_TRANSLATE_NOOP("Steps", "Build the tempo map"),
    "quantize": QT_TRANSLATE_NOOP("Steps", "Quantize the notes"),
    "build-score": QT_TRANSLATE_NOOP("Steps", "Build the score"),
    "write-musicxml": QT_TRANSLATE_NOOP("Steps", "Save the MusicXML"),
    "engrave": QT_TRANSLATE_NOOP("Steps", "Engrave the PDF (MuseScore)"),
    "audiveris": QT_TRANSLATE_NOOP("Steps", "Read the score (Audiveris)"),
    "extract": QT_TRANSLATE_NOOP("Steps", "Extract the MusicXML"),
    "repair": QT_TRANSLATE_NOOP("Steps", "Repair the MusicXML"),
    "convert-score": QT_TRANSLATE_NOOP("Steps", "Convert the score to MusicXML"),
    "listen": QT_TRANSLATE_NOOP("Steps", "Listen to the audio"),
    "check-stems": QT_TRANSLATE_NOOP("Steps", "Check the piano in a short excerpt"),
    "decide": QT_TRANSLATE_NOOP("Steps", "Decide the kind of work"),
    "check-memory": QT_TRANSLATE_NOOP("Steps", "Check the graphics memory"),
    "separate-mix": QT_TRANSLATE_NOOP("Steps", "Separate the instruments"),
    "separate-vocals": QT_TRANSLATE_NOOP("Steps", "Separate the lead and backing vocals"),
    "separate-drums": QT_TRANSLATE_NOOP("Steps", "Separate the drum kit"),
    "separate-percussion": QT_TRANSLATE_NOOP("Steps", "Separate the percussion instruments"),
    "name-percussion": QT_TRANSLATE_NOOP("Steps", "Name each percussion track by its sound"),
    "write-stems": QT_TRANSLATE_NOOP("Steps", "Save the stems"),
    "download-model": QT_TRANSLATE_NOOP("Steps", "Download the model (first time only)"),
    "separate-others": QT_TRANSLATE_NOOP("Steps", "Separate the instruments of the background mix"),
    "write-curation": QT_TRANSLATE_NOOP("Steps", "Sort and save the found instruments"),
    "measure-stems": QT_TRANSLATE_NOOP("Steps", "Measure each track against the mix"),
    "classify-drums": QT_TRANSLATE_NOOP("Steps", "Tell a drum kit from percussion, and its style"),
    "name-stems": QT_TRANSLATE_NOOP("Steps", "Listen to what instrument each track holds"),
    "load-models": QT_TRANSLATE_NOOP("Steps", "Load the lyrics models"),
    "transcribe-vocals": QT_TRANSLATE_NOOP("Steps", "Transcribe the vocals"),
    "align-words": QT_TRANSLATE_NOOP("Steps", "Align the words and syllables"),
    "write-lyrics": QT_TRANSLATE_NOOP("Steps", "Write the lyrics file"),
    "render-mix": QT_TRANSLATE_NOOP("Steps", "Render the mix"),
    "check-track": QT_TRANSLATE_NOOP("Steps", "Check the track and the instrument"),
    "find-notes": QT_TRANSLATE_NOOP("Steps", "Find the notes"),
    "check-presence": QT_TRANSLATE_NOOP("Steps", "Drop ghost notes (silence, bleed and noise)"),
    "choose-engine": QT_TRANSLATE_NOOP("Steps", "Choose the engine whose notes match the audio best"),
    "detect-hits": QT_TRANSLATE_NOOP("Steps", "Detect the drum hits"),
    "find-sounds": QT_TRANSLATE_NOOP("Steps", "Find each percussion sound and its hits"),
    "prepare-export": QT_TRANSLATE_NOOP("Steps", "Prepare the viewers and the encoder"),
    "render-audio": QT_TRANSLATE_NOOP("Steps", "Render the audio of the video"),
    "write-audio": QT_TRANSLATE_NOOP("Steps", "Write the audio files"),
    "render-frames": QT_TRANSLATE_NOOP("Steps", "Draw and encode the frames"),
    "mux-video": QT_TRANSLATE_NOOP("Steps", "Join the image and the audio"),
    "chroma": QT_TRANSLATE_NOOP("Steps", "Read the harmony (NNLS Chroma)"),
    "chords": QT_TRANSLATE_NOOP("Steps", "Choose the chords"),
    "features": QT_TRANSLATE_NOOP("Steps", "Measure the sound of each bar"),
    "boundaries": QT_TRANSLATE_NOOP("Steps", "Find where the sections change"),
    "labels": QT_TRANSLATE_NOOP("Steps", "Name the sections by their repetitions"),
    "track-beats": QT_TRANSLATE_NOOP("Steps", "Find the beats (Beat This)"),
    "write-beats": QT_TRANSLATE_NOOP("Steps", "Save the beats"),
    "build-sung-score": QT_TRANSLATE_NOOP("Steps", "Fit the syllables to the lead vocals notes"),
    "phonemize-lyrics": QT_TRANSLATE_NOOP("Steps", "Read the lyrics as the voice pronounces them"),
    "sing-lyrics": QT_TRANSLATE_NOOP("Steps", "Sing the lyrics (CHiAKi)"),
    "write-sung-track": QT_TRANSLATE_NOOP("Steps", "Save the sung track"),
}

# Protocol groups: the step groups each CLI declares in its plan (docs/formats.md, `group` field). Most groups are
# a whole stage and take its label; these 4 are groups of their own.
STEP_GROUP_LABELS = {
    "download": QT_TRANSLATE_NOOP("Groups", "Download"),
    "read-file": QT_TRANSLATE_NOOP("Groups", "Read the file"),
    "read-score": QT_TRANSLATE_NOOP("Groups", "Read the score"),
    "prepare-video": QT_TRANSLATE_NOOP("Groups", "Prepare the video"),
}
# The 4 stages the Steps panel, the import dialog and the Reprocess notice sort the pipeline into, in this order.
GROUP_LABELS = {
    "prepare": QT_TRANSLATE_NOOP("StageGroups", "Prepare"),
    "separate": QT_TRANSLATE_NOOP("StageGroups", "Separate"),
    "listen": QT_TRANSLATE_NOOP("StageGroups", "Listen"),
    "transcribe": QT_TRANSLATE_NOOP("StageGroups", "Transcribe"),
}
STAGE_GROUPS = {
    "fetch": "prepare",
    "separate-stems": "separate",
    "curate-stems": "separate",
    "separate-vocals": "separate",
    "separate-drums": "separate",
    "separate-others": "separate",
    "analyze": "listen",
    "analyze-tracks": "listen",
    "beats": "listen",
    "chords": "listen",
    "structure": "listen",
    "transcribe-tracks": "transcribe",
    "lyrics": "transcribe",
    "score": "transcribe",
    "sing-lyrics": "listen",
}
# One muted line under each step that says what it gives the user ("prepare-video" is the video preparation that the
# download step reports as its own group).
STAGE_DESCRIPTIONS = {
    "fetch": QT_TRANSLATE_NOOP("StageDescriptions", "The audio and video of the work"),
    "prepare-video": QT_TRANSLATE_NOOP("StageDescriptions", "So it plays smoothly at any speed"),
    "separate-stems": QT_TRANSLATE_NOOP("StageDescriptions", "The vocals, the drums and each group of instruments"),
    "curate-stems": QT_TRANSLATE_NOOP("StageDescriptions", "What plays in each track"),
    "separate-vocals": QT_TRANSLATE_NOOP("StageDescriptions", "Lead vocals and backing vocals apart"),
    "separate-drums": QT_TRANSLATE_NOOP("StageDescriptions",
                                        "Each piece of the kit, or each percussion instrument, in its own track"),
    "separate-others": QT_TRANSLATE_NOOP("StageDescriptions",
                                         "Winds, keys, accordion and more, each in its own track"),
    "analyze": QT_TRANSLATE_NOOP("StageDescriptions", "The frequencies of the whole song"),
    "analyze-tracks": QT_TRANSLATE_NOOP("StageDescriptions", "They appear as each track is separated"),
    "beats": QT_TRANSLATE_NOOP("StageDescriptions", "Tempo and bars, for the metronome"),
    "chords": QT_TRANSLATE_NOOP("StageDescriptions", "The chords of the whole song"),
    "structure": QT_TRANSLATE_NOOP("StageDescriptions", "The parts of the song"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("StageDescriptions", "What each instrument plays"),
    "lyrics": QT_TRANSLATE_NOOP("StageDescriptions", "Synchronized word by word"),
    "score": QT_TRANSLATE_NOOP("StageDescriptions", "Made on demand, when you export or open it"),
    "sing-lyrics": QT_TRANSLATE_NOOP("StageDescriptions",
                                     "The lead vocals melody with its lyrics, sung by the CHiAKi voice"),
}
WHOLE_STAGE_GROUPS = frozenset({
    "analyze", "analyze-track", "analyze-tracks", "chords", "structure", "beats", "separate-stems", "curate-stems",
    "transcribe-piano-stem",
    "separate-vocals", "lyrics", "separate-drums", "separate-others", "transcribe-track", "transcribe-tracks",
})
# Note engines named by the subject event (docs/formats.md): proper names, except the drum hits.
ENGINE_NAMES = {"transkun": "Transkun", "swift-f0": "SwiftF0", "basic-pitch": "Basic Pitch", "yourmt3": "YourMT3",
                "audiveris": "Audiveris"}
DRUM_HITS_ENGINE = "drum-hits"
PERCUSSION_HITS_ENGINE = "percussion-hits"

# Titles of the step groups (they say what the user did): they are stored in English and translated when shown, so they
# follow the current language.
REMAINING_STEPS_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Complete missing steps")
REPROCESS_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Reprocess steps")
IMPORT_WORK_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Import work")
SEPARATE_STEMS_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Separate instruments")
GENERATE_SCORE_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Generate score")

# Decimal units, like the sizes the AI engine window announces and the ones the systems show for files.
BYTE_UNITS = ((1_000_000_000, "GB"), (1_000_000, "MB"), (1_000, "KB"))


def stage_label(stage: str, drums_kind: str = "") -> str:
    """The name of a step. `drums_kind` (DRUM_KIT or PERCUSSION, empty while unknown) names what the drums step
    splits."""
    if stage == DRUMS_STAGE and drums_kind in DRUMS_STAGE_LABELS:
        return QCoreApplication.translate("Pipeline", DRUMS_STAGE_LABELS[drums_kind])
    return QCoreApplication.translate("Pipeline", STAGE_LABELS[stage]) if stage in STAGE_LABELS else stage


def stage_group_label(group: str) -> str:
    return QCoreApplication.translate("StageGroups", GROUP_LABELS[group])


def stages_by_group(stages: list[str]) -> list[tuple[str, list[str]]]:
    """These stages under their groups, in the order of GROUP_LABELS and, inside each, in the order given; a stage
    without a group is left out."""
    return [(group, members) for group in GROUP_LABELS
            if (members := [stage for stage in stages if STAGE_GROUPS.get(stage) == group])]


def work_stage_label(paths: WorkPaths, stage: str) -> str:
    """The name of a step of this work: the drums step is named after what the work's curation took the drums for."""
    return stage_label(stage, read_confirmed_drums_kind(paths.curation_file) if stage == DRUMS_STAGE else "")


def stage_description(stage: str, drums_kind: str = "") -> str:
    """The muted line under a step: what it gives the user, in the interface language."""
    if stage == DRUMS_STAGE and drums_kind in DRUMS_DESCRIPTIONS:
        return QCoreApplication.translate("StageDescriptions", DRUMS_DESCRIPTIONS[drums_kind])
    return QCoreApplication.translate("StageDescriptions", STAGE_DESCRIPTIONS[stage]) if stage in STAGE_DESCRIPTIONS \
        else ""


def step_improvement(stage: str) -> str:
    """The line that says what the current version of a step does better, in the interface language."""
    return QCoreApplication.translate("StepImprovements", STEP_IMPROVEMENTS[stage]) if stage in STEP_IMPROVEMENTS \
        else ""


def active_job_name(stage: str, arguments: list[str], fallback: str, drums_kind: str = "") -> str:
    """The short name of a running job ("Transcribing Winds"); a step without its own gerund uses `fallback`, the label
    it was queued with."""
    if stage == DRUMS_STAGE and drums_kind in DRUMS_ACTIVE_LABELS:
        return QCoreApplication.translate("ActiveJobs", DRUMS_ACTIVE_LABELS[drums_kind])
    if stage == TRACK_TRANSCRIPTION_STAGE:
        track = track_argument(arguments)
        if track:
            return QCoreApplication.translate("ActiveJobs", "Transcribing {part}").format(
                part=job_track_label(track, {}))
    if stage in ACTIVE_STAGE_LABELS:
        return QCoreApplication.translate("ActiveJobs", ACTIVE_STAGE_LABELS[stage])
    return fallback


def group_label(group: str, subject: dict | None = None, drums_kind: str = "") -> str:
    """Row of a group of steps; a step without a group (it is its own group) carries its step label, and the group of a
    part of transcribe-tracks, the name of the part (with `subject`, the event that says which instrument it reads);
    the drums group, what the drums are (`drums_kind`)."""
    if group.startswith(GROUP_PREFIX):
        return job_track_label(group.removeprefix(GROUP_PREFIX), subject or {})
    if group in STEP_GROUP_LABELS:
        return QCoreApplication.translate("Groups", STEP_GROUP_LABELS[group])
    return stage_label(group, drums_kind) if group in WHOLE_STAGE_GROUPS else step_label(group)


def job_track_label(key: str, subject: dict) -> str:
    """A track of stems.json by its name ("Bass"); a curated unit ("other/saxophone"), by the instrument it reads
    according to its subject, or by its head if that has not arrived yet. The name is the tree's (`name_text`)."""
    if not is_curated_unit(key):
        return name_text(NodeName(NameKind.STEM, key, key))
    items = subject.get("items") or []
    if subject.get("kind") == "instrument" and items and items[0]:
        return name_text(NodeName(NameKind.CATALOG, items[0], items[0]))
    unit = subject.get("unit")
    if unit:
        return name_text(NodeName(NameKind.HEAD, unit["head"], unit["name"]))
    return head_name(key.rsplit(UNIT_SEPARATOR, 1)[1])


def format_subject(subject: dict) -> str:
    """The subject event of a step in words: the tracks it extracts ("Lead vocals, Backing vocals"), the pass of the
    Mega ("Pass 2 of 7", never the heads it tries: most of them are not in the song; what it finds goes in
    `format_found`) or the instrument and the engine that reads it ("4-string bass · SwiftF0")."""
    kind, items = subject.get("kind"), subject.get("items") or []
    if kind == "tracks":
        return ", ".join(track_name(item) for item in items)
    if kind == "heads":
        return format_pass(subject)
    if kind == "instrument" and items:
        engine = engine_name(subject.get("engine", ""))
        # A track whose instrument is unknown carries none: it names nothing.
        instrument = instrument_name(items[0]) if items[0] else ""
        return "  ·  ".join(part for part in (instrument, engine) if part)
    if kind == "downloads":
        return format_downloads(items)
    return ""


def format_pass(subject: dict) -> str:
    """"Pass 2 of 7" of a Mega `heads` subject; empty for any other subject or one without its pass."""
    if subject.get("kind") != "heads" or subject.get("pass") is None or subject.get("passes") is None:
        return ""
    return translate("Jobs", "Pass {pass_number} of {passes}").format(pass_number=subject["pass"],
                                                                       passes=subject["passes"])


def format_found(found: dict, earlier: list[str]) -> str:
    """What the Mega found so far, from its last `found` subject: "Found: Organ, Violin", growing as each pass is
    measured, with "Nothing new in pass 3" when the pass just measured added nothing to `earlier` (the items of the
    `found` subject before it). The last one, without a pass, is what the curation kept."""
    if not found:
        return ""
    items = found.get("items") or []
    names = translate("Jobs", "Found: {names}").format(names=", ".join(head_name(item) for item in items))
    if found.get("pass") is None:
        return names if items else translate("Jobs", "No other instruments found")
    if set(items) <= set(earlier):
        nothing_new = translate("Jobs", "Nothing new in pass {pass_number}").format(pass_number=found["pass"])
        return "  ·  ".join((names, nothing_new)) if items else nothing_new
    return names


def format_drums_found(found: dict, drums_kind: str) -> str:
    """What the drums step kept, from its `found` subject: "Found: Kick, Snare" for a kit, the tracks named as the
    mixer names them for percussion ("Found: Congas, Claves and cowbell"). Empty until the step reports it."""
    if not found:
        return ""
    items = found.get("items") or []
    if drums_kind == PERCUSSION:
        if not items:
            return translate("Jobs", "No percussion instruments found")
        names = [name_text(name) for _, _, name in named_percussion_tracks(tracks_of_found_items(items))]
    else:
        names = [track_name(piece) for piece in STEMS_FROM_DRUMS if piece in items]
    return translate("Jobs", "Found: {names}").format(names=", ".join(names)) if names else ""


def download_name(item: str) -> str:
    """What a `downloads` item is called to a person: a first start item (`kind:name`, docs/formats.md) is the model,
    Whisper, language or program it downloads. A wheel file of the engine (`torch-2.9.0-cp312-...whl`) means nothing to
    a musician: it has no name here and its package goes only to the job log."""
    kind, _, name = item.partition(":")
    if kind == first_start_downloads.MODEL:
        model = model_downloads.load_models().get(name)
        return model.name if model is not None else name
    if kind == first_start_downloads.WHISPER:
        return f"Whisper {name}"
    if kind == first_start_downloads.ALIGN:
        return translate("Jobs", "Lyrics alignment ({language})").format(language=i18n.language_name(name))
    if kind == first_start_downloads.ADDON:
        return addons.DISPLAY_NAMES.get(name, name)
    if kind == first_start_downloads.SOUND:
        return translate("Jobs", "Instrument sounds")
    return ""


MAX_NAMED_DOWNLOADS = 3


def format_downloads(items: list[str]) -> str:
    """The names of what a download step has in flight, the first few and how many more ("Whisper large-v3, MuseScore,
    Audiveris +2"); the items without a name (the engine's wheels) are left out."""
    names = [name for name in map(download_name, items) if name]
    shown = names[:MAX_NAMED_DOWNLOADS]
    hidden = len(names) - len(shown)
    if hidden <= 0:
        return ", ".join(shown)
    return f"{', '.join(shown)} +{hidden}"


def engine_name(engine: str) -> str:
    if engine == DRUM_HITS_ENGINE:
        return translate("Jobs", "drum hits")
    if engine == PERCUSSION_HITS_ENGINE:
        return translate("Jobs", "percussion hits")
    return ENGINE_NAMES.get(engine, engine)


def stage_row_label(stage: str, drums_kind: str = "") -> str:
    """Row of a pipeline step that has not sent its plan yet: the group that carries its name, or the step's."""
    return group_label(stage) if stage in STEP_GROUP_LABELS else stage_label(stage, drums_kind)


def task_heading(stage: str, is_redo: bool) -> str:
    """Title of the progress dialog of a single step: what the user just asked for."""
    if is_redo:
        return translate("TaskProgress", "Redoing: {step}").format(step=stage_label(stage))
    if stage == SCORE_STAGE:
        return translate("TaskProgress", "Generating score")
    if stage == IMPORT_SCORE_STAGE:
        return translate("TaskProgress", "Importing score")
    return translate("TaskProgress", "Running: {step}").format(step=stage_label(stage))


def step_label(step: str) -> str:
    """Translated label of a protocol step; a part's (`bass:transcribe`) carries its step's, and an id the app does not
    know is shown as is."""
    if step not in STEP_LABELS and STEP_SEPARATOR in step:
        step = step.rsplit(STEP_SEPARATOR, 1)[1]
    return QCoreApplication.translate("Steps", STEP_LABELS[step]) if step in STEP_LABELS else step


def format_bytes(count: float, scale: tuple[int, str] | None = None) -> str:
    divisor, name = scale or byte_scale(count)
    return f"{count / divisor:.1f} {name}" if divisor > 1 else f"{count:.0f} B"


def byte_scale(count: float) -> tuple[int, str]:
    return next(((divisor, name) for divisor, name in BYTE_UNITS if count >= divisor), (1, "B"))


def format_download_progress(done: float, total: float | None, rate: float | None) -> str:
    """'Downloading 1.2 of 3.3 GB  ·  4.8 MB/s': the bytes done of the total in the total's unit, and the speed."""
    if total is None:
        amount = translate("Jobs", "Downloading {amount}").format(amount=format_bytes(done))
    else:
        divisor, unit = byte_scale(total)
        done_figure, total_figure = (f"{count / divisor:.1f}" if divisor > 1 else f"{count:.0f}"
                                     for count in (done, total))
        amount = translate("Jobs", "Downloading {done} of {total} {unit}").format(
            done=done_figure, total=total_figure, unit=unit)
    return f"{amount}  ·  {format_bytes(rate)}/s" if rate else amount


def format_progress_detail(done: float | None, total: float | None, unit: str, rate: float | None,
                           is_running: bool) -> str:
    """'123.4 / 456.0 MB · 8.2 MB/s', '1:23 / 4:56 · 12.0x', 'Frame 1200 of 17000 · 310 fps', 'Segment 3 of 40'."""
    if done is None:
        return ""
    if unit == "bytes":
        scale = byte_scale(total or done)
        amount = format_bytes(done, scale) if total is None else (
            f"{format_bytes(done, scale).split()[0]} / {format_bytes(total, scale)}")
        speed = f"  ·  {format_bytes(rate)}/s" if rate and is_running else ""
        return amount + speed
    if unit == "seconds":
        amount = format_clock(done) if total is None else f"{format_clock(done)} / {format_clock(total)}"
        speed = f"  ·  {rate:.1f}×" if rate and is_running else ""
        return amount + speed
    counted = int(done)
    if unit == "sheets" and is_running and total is not None:
        counted = min(int(total), math.floor(done) + 1)
    totals = "" if total is None else str(int(total))
    templates = {
        "frames": (QT_TRANSLATE_NOOP("Jobs", "Frame {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Frame {done}")),
        "segments": (QT_TRANSLATE_NOOP("Jobs", "Segment {done} of {total}"),
                     QT_TRANSLATE_NOOP("Jobs", "Segment {done}")),
        "blocks": (QT_TRANSLATE_NOOP("Jobs", "Block {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Block {done}")),
        "tiles": (QT_TRANSLATE_NOOP("Jobs", "Tile {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Tile {done}")),
        "sheets": (QT_TRANSLATE_NOOP("Jobs", "Sheet {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Sheet {done}")),
        "tracks": (QT_TRANSLATE_NOOP("Jobs", "Track {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Track {done}")),
        "sounds": (QT_TRANSLATE_NOOP("Jobs", "Sound {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Sound {done}")),
        "files": (QT_TRANSLATE_NOOP("Jobs", "File {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "File {done}")),
        "packages": (QT_TRANSLATE_NOOP("Jobs", "Package {done} of {total}"),
                     QT_TRANSLATE_NOOP("Jobs", "Package {done}")),
        "modules": (QT_TRANSLATE_NOOP("Jobs", "Module {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Module {done}")),
    }
    with_total, without_total = templates.get(unit, ("{done} / {total}", "{done}"))
    text = translate("Jobs", with_total if total is not None else without_total).format(done=counted, total=totals)
    if unit == "frames" and rate and is_running:
        text += "  ·  " + translate("Jobs", "{rate} fps").format(rate=f"{rate:.0f}")
    return text


def format_device(device: str, is_fallback: bool = False) -> str:
    """Which processor a step runs on, for the detail next to the progress; empty if the step did not report it. Only
    a step that would use the graphics card and runs on the processor instead says it is slower."""
    if device == "gpu":
        return translate("Jobs", "on GPU")
    if device == "cpu":
        return translate("Jobs", "on CPU (slower)") if is_fallback else translate("Jobs", "on CPU")
    return ""


def format_first_device(steps: Iterable) -> str:
    """The processor of the first step that reported one (steps of a job or of a group), as `format_device` says it."""
    reporting = next((step for step in steps if step.device), None)
    return "" if reporting is None else format_device(reporting.device, reporting.is_fallback)


def format_remaining(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 1:
        return translate("Jobs", "almost done")
    return translate("Jobs", "{time} left").format(time=format_clock(seconds))


# Steps the import holds instead of queuing (pipeline.held_after_separation): what the row says.
HELD_NOTES = {
    pipeline.REASON_DRUMS_DOUBTFUL: QT_TRANSLATE_NOOP("TaskProgress",
                                                      "Waiting for your answer: drum kit or percussion?"),
    pipeline.REASON_DRUMS_DISCARDED: QT_TRANSLATE_NOOP("TaskProgress", "Skipped: the drums track is in Discarded"),
}


def held_note(reason: str) -> str:
    """What a held step says."""
    return QCoreApplication.translate("TaskProgress", HELD_NOTES[reason]) if reason in HELD_NOTES else ""


def held_answers(reason: str) -> tuple[tuple[str, str], ...]:
    """The (choice saved in curation.json, button text) a held step offers: the drums question has the 2 candidates
    of stem_curation.DRUMS_CANDIDATES."""
    if reason != pipeline.REASON_DRUMS_DOUBTFUL:
        return ()
    return (("Drum kit", instrument_name("drum-kit")), ("Percussion", head_name("percussion")))
