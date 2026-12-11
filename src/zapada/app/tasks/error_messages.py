"""Catalog of the background process errors: the text the user sees comes from here, from the code and the parameters of
`ErrorInfo` (zapada.errors). The modules without Qt translate nothing; the app builds the message in the current
language every time it shows it, so an error already on screen follows a language change.

Each code has its English sentence with `{param}` placeholders; the translation lives in i18n/zapada_es.ts. The raw
text of the tool (`detail`) is shown as is, below the message and in a secondary tone. An unknown or missing code
falls back to the generic message. Contract of the codes in docs/formats.md.
"""
from __future__ import annotations

import html
from collections.abc import Callable

from zapada.app.ui.live_text import translate
from zapada.app.ui.theme import TEXT_MUTED
from zapada.errors import UNEXPECTED_ERROR, CodedError, ErrorInfo

# Each sentence is built when asked for (not on import) so it comes out in the current language; translate() receives
# the literal text so lupdate extracts it.
MESSAGES: dict[str, Callable[[], str]] = {
    "invalid-work-id": lambda: translate("Errors", "The work folder name \"{name}\" is not valid"),
    "invalid-frame-rate": lambda: translate("Errors", "The video frame rate \"{value}\" is not valid"),
    "command-not-run": lambda: translate("Errors", "Could not run {tool}"),
    "no-audio-track": lambda: translate("Errors", "The file has no audio track"),
    "no-video-track": lambda: translate("Errors", "The file has no video track"),
    "js-runtime-missing": lambda: translate(
        "Errors", "YouTube needs a JavaScript runtime (Deno or Node) and none is installed"),
    "download-report-missing": lambda: translate("Errors", "The download finished without reporting its file"),
    "download-file-missing": lambda: translate("Errors", "The downloaded {stream} file is missing: {path}"),
    "download-incomplete": lambda: translate(
        "Errors", "The downloaded {stream} is incomplete ({actual_bytes} of {expected_bytes} bytes)"),
    "source-invalid": lambda: translate("Errors", "\"{source}\" is not a link or a file that can be imported"),
    "spotify-collection-unsupported": lambda: translate(
        "Errors", "Spotify albums and playlists are not supported, use the link of a single track"),
    "youtube-match-missing": lambda: translate("Errors", "No YouTube video was found for \"{track}\""),
    "spotify-track-invalid": lambda: translate("Errors", "\"{source}\" is not a Spotify track"),
    "spotify-audio-missing": lambda: translate("Errors", "The Spotify track has no audio to download"),
    "thumbnail-download-failed": lambda: translate("Errors", "Could not download the thumbnail {url}"),
    "no-streams": lambda: translate("Errors", "The file has no audio or video streams"),
    "unreadable-media": lambda: translate("Errors", "Could not read {name}"),
    "spotify-page-empty": lambda: translate("Errors", "Spotify returned an empty page"),
    "spotify-page-unreadable": lambda: translate("Errors", "Could not read the Spotify page"),
    "spotify-title-missing": lambda: translate("Errors", "The Spotify page has no title"),
    "spotify-response-unreadable": lambda: translate("Errors", "Could not read the Spotify response"),
    "host-unreachable": lambda: translate("Errors", "Could not reach {host}"),
    "spotify-track-unreadable": lambda: translate("Errors", "Could not read the Spotify track information"),
    "midi-invalid": lambda: translate("Errors", "{name} is not a valid MIDI file"),
    "midi-no-piano-notes": lambda: translate("Errors", "{name} has no piano notes"),
    "fluidsynth-missing": lambda: translate("Errors", "FluidSynth is not installed"),
    "soundfont-missing": lambda: translate("Errors", "No General MIDI soundfont is installed"),
    "fluidsynth-failed": lambda: translate("Errors", "FluidSynth failed (exit code {exit_code})"),
    "sfizz-failed": lambda: translate("Errors", "sfizz failed to render the instrument (exit code {exit_code})"),
    "midi-render-source-missing": lambda: translate("Errors", "{path} does not exist: this source has no MIDI file"),
    "midi-render-normalize-failed": lambda: translate("Errors", "Could not normalize the rendered audio"),
    "midi-render-write-failed": lambda: translate("Errors", "Could not save the rendered audio in {path}"),
    "notes-load-failed": lambda: translate("Errors", "Could not load the notes of the work"),
    "render-parts-failed": lambda: translate(
        "Errors", "Could not render the MIDI of the parts (exit code {exit_code})"),
    "live-piano-library-missing": lambda: translate(
        "Errors", "The live piano is not installed (libsfizz is missing): playing the rendered audio instead"),
    "live-piano-library-unloadable": lambda: translate(
        "Errors", "Could not load the live piano library {path}: playing the rendered audio instead"),
    "live-piano-sfz-missing": lambda: translate(
        "Errors", "The open piano is not installed: playing the rendered audio instead"),
    "live-piano-load-failed": lambda: translate(
        "Errors", "The live piano could not load {path}: playing the rendered audio instead"),
    "live-piano-start-failed": lambda: translate(
        "Errors", "The live piano could not start: playing the rendered audio instead"),
    "live-piano-device-failed": lambda: translate(
        "Errors", "Could not open the audio output for the live piano: playing the rendered audio instead"),
    "live-piano-process-ended": lambda: translate(
        "Errors", "The live piano stopped unexpectedly: playing the rendered audio instead"),
    "title-empty": lambda: translate("Errors", "The title cannot be empty"),
    "title-save-failed": lambda: translate("Errors", "Could not save the title in {path}"),
    "name-empty": lambda: translate("Errors", "The name cannot be empty"),
    "project-exists": lambda: translate("Errors", "A project already exists at {path}"),
    "not-quick-work": lambda: translate("Errors", "{path} is not a quick work inside {quick_root}"),
    "work-file-missing": lambda: translate("Errors", "The work file is missing: {path}"),
    "target-exists": lambda: translate("Errors", "{path} already exists"),
    "trash-failed": lambda: translate("Errors", "Could not move {path} to the trash"),
    "score-file-required": lambda: translate("Errors", "Importing a score needs the score file"),
    "separation-no-gpu": lambda: translate("Errors",
                                           "Separating instruments needs a GPU that reports its free memory, and none "
                                           "is available (or the processor is set to CPU only)"),
    "separation-low-memory": lambda: translate("Errors",
                                               "The GPU has {free_mb} MB free and separating instruments needs "
                                               "{needed_mb} MB: close other programs that use it and try again"),
    "gpu-out-of-memory": lambda: translate("Errors",
                                           "The GPU ran out of memory: close the programs that use it (browsers, "
                                           "games, video editors) and press Retry"),
    "lyrics-no-gpu": lambda: translate("Errors",
                                       "Transcribing the lyrics needs a GPU that reports its free memory, and none is "
                                       "available"),
    "lyrics-low-memory": lambda: translate("Errors",
                                           "The GPU has {free_mb} MB free and transcribing the lyrics needs "
                                           "{needed_mb} MB: close other programs that use it and try again"),
    "lyrics-bad-language": lambda: translate("Errors",
                                             "The lyrics language set in the work is not a valid language code"),
    "lyrics-no-lead-vocals": lambda: translate(
        "Errors", "The lead vocals track is missing, so there are no lyrics to transcribe"),
    "lyrics-lead-vocals-silent": lambda: translate("Errors",
                                                   "The lead vocals track is silent, so there are no lyrics to "
                                                   "transcribe"),
    "lyrics-align-model-download": lambda: translate("Errors",
                                                     "Could not download the model that times the words of the lyrics "
                                                     "from {url}: check the internet connection and try again"),
    "lyrics-align-model-hash": lambda: translate("Errors",
                                                 "The model file {path} is not the official one (its checksum does not "
                                                 "match the model at {origin})"),
    "lyrics-edited-protected": lambda: translate("Errors",
                                                 "The lyrics in {path} were corrected by hand and are not replaced "
                                                 "unless you ask for it"),
    "chords-failed": lambda: translate("Errors", "Could not read the chords from the audio"),
    "chords-unreadable": lambda: translate("Errors", "Could not read the chords file {path}"),
    "structure-failed": lambda: translate("Errors", "Could not find the song sections"),
    "structure-unreadable": lambda: translate("Errors", "Could not read the song sections file {path}"),
    "structure-edited-protected": lambda: translate("Errors",
                                                    "The song sections in {path} were corrected by hand and are not "
                                                    "replaced unless you ask for it"),
    "lyrics-unreadable": lambda: translate("Errors", "Could not read the lyrics file {path}"),
    "lyrics-text-empty": lambda: translate("Errors", "The lyrics text has no lines"),
    "lyrics-file-unreadable": lambda: translate(
        "Errors", "Could not read the lyrics file {path}: it must be a text or .lrc file"),
    "lyrics-provided-missing": lambda: translate(
        "Errors", "The chosen lyrics are missing or damaged ({path}): choose them again"),
    "lyrics-lrclib-busy": lambda: translate("Errors", "LRCLIB asked to wait: try again in {seconds} s"),
    "lyrics-lrclib-unreachable": lambda: translate("Errors",
                                                   "Could not reach LRCLIB at {url}: check the internet connection and "
                                                   "try again"),
    "lyrics-lrclib-bad-response": lambda: translate("Errors", "LRCLIB answered something that is not a list of lyrics"),
    "lyrics-text-needs-timing": lambda: translate("Errors",
                                                  "Lyrics without times cannot be placed in this language "
                                                  "({language}): use a .lrc file with times or pick a language that "
                                                  "has a timing model"),
    "lyrics-language-required": lambda: translate("Errors",
                                                  "Pick the language of the lyrics before using your own text"),
    "notes-curve-unreadable": lambda: translate("Errors", "Could not read the pitch of the voice in {path}"),
    "separation-failed": lambda: translate("Errors", "The separation did not produce all the instrument tracks"),
    "separation-bad-source": lambda: translate("Errors", "An extra separation source is not written as track=file"),
    "model-missing": lambda: translate("Errors", "The model file {path} is missing (official origin: {origin})"),
    "model-hash": lambda: translate("Errors",
                                    "The model file {path} is not the official one (its checksum does not match the "
                                    "published one at {origin})"),
    "model-download": lambda: translate("Errors",
                                        "Could not download the model file {name} from {url}: check the internet "
                                        "connection and try again"),
    "model-write-failed": lambda: translate(
        "Errors",
        "Could not save the model file {name} in {path}: check that the disk has free space and can be written"),
    "model-no-space": lambda: translate("Errors",
                                        "There is not enough disk space in {path} for the models: {needed_mb} MB "
                                        "needed, {free_mb} MB free"),
    "detection-failed": lambda: translate("Errors", "Could not detect the kind of music of the work"),
    "stems-unreadable": lambda: translate("Errors", "Could not read the separated instrument tracks: {path}"),
    "mix-stem-unreadable": lambda: translate(
        "Errors", "Could not read the instrument track {path}: playing the original audio instead"),
    "mix-stem-rate": lambda: translate(
        "Errors",
        "The instrument track {path} has a different sample rate from the others: playing the original audio instead"),
    "mix-stretch-unavailable": lambda: translate(
        "Errors", "The time stretcher (Rubber Band) is not available: playing the original audio instead"),
    "mix-device-failed": lambda: translate(
        "Errors", "Could not open the audio output for the track mix: playing the original audio instead"),
    "mix-process-ended": lambda: translate(
        "Errors", "The track mixer stopped unexpectedly: playing the original audio instead"),
    "mix-state-invalid": lambda: translate(
        "Errors", "The saved track mix of this work is invalid: starting from the default mix"),
    "mix-proxy-write-failed": lambda: translate(
        "Errors", "Could not save the optimized mix in {path}"),
    "export-no-audio": lambda: translate("Errors", "This work has no audio to put in the video"),
    "export-no-video": lambda: translate("Errors", "This work has no original video to show above the viewers"),
    "export-range-invalid": lambda: translate("Errors", "The range from {start} s to {end} s is not inside the work"),
    "export-nothing-to-show": lambda: translate(
        "Errors", "Choose at least one viewer or the original video for the video"),
    "export-viewer-unavailable": lambda: translate("Errors", "There is no viewer called {viewer}"),
    "export-viewer-unsuitable": lambda: translate("Errors", "The {viewer} viewer cannot show the part {part}"),
    "export-part-missing": lambda: translate("Errors", "This work has no part {part}"),
    "export-encoder-failed": lambda: translate("Errors", "The video encoder ({encoder}) failed"),
    "export-render-failed": lambda: translate("Errors", "Drawing the video frames failed"),
    "export-write-failed": lambda: translate("Errors", "Could not save the video in {path}"),
    "audio-export-nothing": lambda: translate("Errors", "Choose the mix or at least one track to export"),
    "audio-export-track-missing": lambda: translate("Errors", "This work has no track {track}"),
    "audio-export-format-unsupported": lambda: translate("Errors", "The audio format {format} is not supported"),
    "audio-export-write-failed": lambda: translate("Errors", "Could not save the audio in {path}"),
    "clean-audio-no-audio": lambda: translate("Errors", "This work has no original audio to clean"),
    "clean-audio-write-failed": lambda: translate("Errors", "Could not save the cleaned audio in {path}"),
    "curation-unreadable": lambda: translate(
        "Errors", "Could not read the instruments found in Other ({path}): showing the separated tracks only"),
    "tempo-out-of-range": lambda: translate("Errors",
                                            "The tempo must be between {minimum} and {maximum} beats per minute"),
    "score-musicxml-missing": lambda: translate("Errors", "The score has no MusicXML file yet: {path}"),
    "score-unreadable": lambda: translate("Errors", "Could not read the score {name}"),
    "score-no-notes": lambda: translate("Errors", "The score {name} has no piano notes"),
    "score-format-unsupported": lambda: translate("Errors", "The score format {suffix} is not supported"),
    "score-import-failed": lambda: translate("Errors", "The score import failed (exit code {exit_code})"),
    "score-render-failed": lambda: translate("Errors", "Could not draw the score {name}"),
    "score-thumbnail-failed": lambda: translate("Errors", "Could not make the thumbnail of the score {name}"),
    "tile-encode-failed": lambda: translate("Errors", "Could not encode the image tile {tile}"),
    "track-audio-missing": lambda: translate("Errors", "This work has no audio for the track {track}"),
    "notes-version-unsupported": lambda: translate(
        "Errors", "The notes file {path} has an unsupported version ({version})"),
    "midi-ppq-unexpected": lambda: translate(
        "Errors", "The MIDI file {path} has {found} ticks per beat, {expected} were expected"),
    "hands-version-unsupported": lambda: translate(
        "Errors", "The hands file {path} has an unsupported version ({version})"),
    "hands-unreadable": lambda: translate("Errors", "Could not read the hands file {path}"),
    "downbeats-not-list": lambda: translate("Errors", "The downbeats in {path} are not a list"),
    "tempo-map-not-increasing": lambda: translate("Errors", "The tempo map times do not increase"),
    "downbeats-too-few": lambda: translate("Errors", "There are too few downbeats to build a tempo map"),
    "beats-missing": lambda: translate("Errors", "The beats file is missing"),
    "beats-too-few": lambda: translate("Errors", "There are too few beats to build the grid"),
    "downbeats-missing": lambda: translate("Errors", "The downbeats are missing"),
    "no-notes-for-tempo": lambda: translate("Errors", "There are no notes to measure the tempo"),
    "beat-model-missing": lambda: translate("Errors", "The beat detection model is missing: {path}"),
    "beats-unreadable": lambda: translate("Errors", "Could not read the beats file {path}"),
    "beats-audio-missing": lambda: translate("Errors", "This work has no audio to find the beat in: {path}"),
    "beats-not-found": lambda: translate("Errors", "No beat was found in the audio of this work"),
    "notes-unreadable": lambda: translate("Errors", "Could not read the notes {path}"),
    "notes-missing": lambda: translate("Errors", "No notes file was found in {directory}"),
    "notes-empty": lambda: translate("Errors", "The notes of {source} are empty"),
    "notes-outside-tempo-span": lambda: translate("Errors", "The notes fall outside the span of the tempo map"),
    "musescore-missing": lambda: translate("Errors", "MuseScore is not installed ({path})"),
    "musescore-timeout": lambda: translate("Errors", "MuseScore did not finish in {seconds} s"),
    "musescore-failed": lambda: translate("Errors", "MuseScore failed (exit code {exit_code})"),
    "audiveris-missing": lambda: translate("Errors", "Audiveris is not installed ({path})"),
    "audiveris-failed": lambda: translate("Errors", "Audiveris failed (exit code {exit_code})"),
    "addon-unsupported": lambda: translate("Errors", "{addon} cannot be installed on {platform}"),
    "addon-unpack-failed": lambda: translate("Errors", "Could not unpack the downloaded program"),
    "engine-manifest-unreadable": lambda: translate("Errors", "Could not read the AI engine list {path}"),
    "engine-install-failed": lambda: translate("Errors", "Could not install the AI engine ({tool})"),
    "engine-check-failed": lambda: translate("Errors",
                                             "The AI engine was installed but does not work on this computer"),
    "engine-no-space": lambda: translate("Errors",
                                         "There is not enough disk space in {path} for the AI engine: {needed_mb} MB "
                                         "needed, {free_mb} MB free"),
    "view-version-unsupported": lambda: translate("Errors", "The view file has an unsupported version ({version})"),
    "view-field-invalid": lambda: translate("Errors", "The view file has an invalid value in {field}: {value}"),
    "view-invalid": lambda: translate("Errors", "The view file is not valid"),
    "view-unreadable": lambda: translate("Errors", "Could not read {path}"),
    "view-not-object": lambda: translate("Errors", "{path} does not contain a JSON object"),
    "view-unsaveable": lambda: translate("Errors", "Could not save {path}"),
    "markers-version-unsupported": lambda: translate(
        "Errors", "The markers file has an unsupported version ({version})"),
    "markers-unreadable": lambda: translate("Errors", "Could not read the markers in {path}"),
    "markers-unsaveable": lambda: translate("Errors", "Could not save the markers in {path}"),
    "practice-version-unsupported": lambda: translate(
        "Errors", "The practice history has an unsupported version ({version})"),
    "practice-unreadable": lambda: translate("Errors", "Could not read the practice history in {path}"),
    "practice-unsaveable": lambda: translate("Errors", "Could not save the practice history in {path}"),
    "score-sync-unreadable": lambda: translate("Errors", "Could not read the score sync in {path}"),
    "score-sync-unsaveable": lambda: translate("Errors", "Could not save the score sync in {path}"),
    "annotations-version-unsupported": lambda: translate(
        "Errors", "The annotations file has an unsupported version ({version})"),
    "annotations-unreadable": lambda: translate("Errors", "Could not read the annotations in {path}"),
    "annotations-unsaveable": lambda: translate("Errors", "Could not save the annotations in {path}"),
    "export-no-notes": lambda: translate("Errors", "The work has no notes to export yet: transcribe a part first"),
    "export-notes-unreadable": lambda: translate("Errors", "Could not read the notes in {path}"),
    "export-unwritable": lambda: translate("Errors", "Could not write the file {path}"),
    "package-unreadable": lambda: translate("Errors", "{path} is not a valid Zapada package"),
    "package-version-unsupported": lambda: translate(
        "Errors", "The package has an unsupported version ({version}): update Zapada Studio"),
    "package-unsafe-entry": lambda: translate("Errors", "The package has an unsafe entry ({entry}) and was not opened"),
    "package-unwritable": lambda: translate("Errors", "Could not create the work in {path}"),
    "package-no-space": lambda: translate("Errors", "There is not enough disk space in {path} to import the package: "
                                                    "{needed_mb} MB needed, {free_mb} MB free"),
    "package-too-many-entries": lambda: translate("Errors", "The package has too many files ({count}) and was not "
                                                            "opened"),
    "work-file-unreadable": lambda: translate("Errors", "Could not read the work file {path}"),
    "work-layout-conflict": lambda: translate(
        "Errors", "The work {path} has both a Transcripcion and a Transcription folder: keep only one"),
    "tempo-map-unreadable": lambda: translate("Errors", "Could not read the tempo map {path}"),
    "write-midi-failed": lambda: translate("Errors", "Transkun could not write the MIDI file"),
    "step-not-run": lambda: translate("Errors", "Not run: a step it needs failed"),
    "start-failed": lambda: translate("Errors", "Could not start {script}"),
    "midi-unavailable": lambda: translate("Errors", "MIDI is not available on this computer"),
    "midi-input-lost": lambda: translate("Errors", "The MIDI keyboard \"{port}\" was disconnected"),
    "midi-input-missing": lambda: translate("Errors", "The MIDI keyboard \"{port}\" is not connected"),
    "midi-input-open-failed": lambda: translate("Errors", "Could not open the MIDI keyboard \"{port}\""),
    "midi-output-lost": lambda: translate("Errors", "The MIDI output \"{port}\" was disconnected"),
    "midi-output-missing": lambda: translate("Errors", "The MIDI output \"{port}\" is not connected"),
    "midi-output-open-failed": lambda: translate("Errors", "Could not open the MIDI output \"{port}\""),
    "audio-input-unavailable": lambda: translate("Errors", "Audio input is not available on this computer"),
    "audio-input-device-failed": lambda: translate("Errors", "Could not open the microphone"),
    "latency-not-heard": lambda: translate(
        "Errors", "The microphone did not pick up the calibration clicks: raise the volume or move it closer"),
    "tap-latency-few-taps": lambda: translate(
        "Errors", "Too few regular taps: tap along with every click, and try again"),
    "tap-latency-implausible": lambda: translate(
        "Errors", "The taps came before the click or too long after it: tap exactly with the click"),
    "takes-unreadable": lambda: translate("Errors", "Could not read the recorded takes of this work"),
    "takes-version-unsupported": lambda: translate(
        "Errors", "The recorded takes were saved by a newer version of the app"),
    "takes-unsaveable": lambda: translate("Errors", "Could not save the take"),
    "take-empty": lambda: translate("Errors", "Nothing was recorded: play along while the recording is on"),
    "take-not-found": lambda: translate("Errors", "That take no longer exists"),
    "recorded-track-not-found": lambda: translate("Errors", "That recorded track no longer exists"),
    "recorded-track-empty": lambda: translate(
        "Errors", "The track \"{track}\" has no take yet: record into it first"),
    "take-needs-mix": lambda: translate("Errors", "Recording needs the separated tracks of the work"),
    "take-needs-normal-speed": lambda: translate(
        "Errors", "Record at 100 % speed and without transposing, so the take stays in time with the work"),
    "camera-unavailable": lambda: translate(
        "Errors", "Could not open the camera: the take is recorded with the audio only"),
    "camera-failed": lambda: translate(
        "Errors", "The camera recording failed: the take was saved with the audio only"),
    "export-no-take-video": lambda: translate("Errors", "None of the takes has a camera video to show"),
    "backup-failed": lambda: translate("Errors", "Could not back up the previous results"),
    "audio-missing": lambda: translate("Errors", "The work has no audio to transcribe"),
    "track-missing": lambda: translate("Errors", "The work has no separated track \"{track}\""),
    "track-silent": lambda: translate("Errors", "The track \"{track}\" is silent: there is nothing to transcribe"),
    "track-is-line": lambda: translate(
        "Errors", "\"{track}\" is a line of its section: it is transcribed when the section is transcribed"),
    "instrument-unknown": lambda: translate("Errors", "There is no instrument \"{instrument}\""),
    "instrument-not-transcribable": lambda: translate(
        "Errors", "The instrument \"{instrument}\" cannot be transcribed from the track \"{track}\""),
    "drums-not-separated": lambda: translate(
        "Errors", "The drum kit is not separated into its pieces yet: separate vocals and drums first"),
    "pitch-engine-failed": lambda: translate("Errors", "The note transcription failed (exit code {exit_code})"),
    "pitch-model-invalid": lambda: translate(
        "Errors", "The note transcription model {path} is damaged or is not the expected one"),
    "tracks-manifest-unreadable": lambda: translate("Errors", "Could not read the list of transcribed parts {path}"),
    "engine-not-available": lambda: translate("Errors", "The {engine} engine cannot transcribe {instrument}"),
    "note-candidates-unreadable": lambda: translate(
        "Errors", "Could not read the saved transcriptions of a part {path}"),
    UNEXPECTED_ERROR: lambda: translate("Errors", "The step ended with an unexpected error"),
}

# A failed external command says what it was doing; the ids are the fetch steps and the previous queries.
OPERATIONS: dict[str, Callable[[], str]] = {
    "metadata": lambda: translate("Errors", "Could not read the video information (exit code {exit_code})"),
    "thumbnail": lambda: translate("Errors", "Could not get the thumbnail (exit code {exit_code})"),
    "youtube-search": lambda: translate("Errors", "The YouTube search failed (exit code {exit_code})"),
    "playlist-listing": lambda: translate("Errors", "Could not read the list (exit code {exit_code})"),
    "probe": lambda: translate("Errors", "Could not inspect the file (exit code {exit_code})"),
    "proxy": lambda: translate("Errors", "Could not build the editing video (exit code {exit_code})"),
    "audio-wav": lambda: translate("Errors", "Could not extract the audio (exit code {exit_code})"),
    "merge": lambda: translate("Errors", "Could not merge video and audio (exit code {exit_code})"),
    "remux": lambda: translate("Errors", "Could not repackage the video (exit code {exit_code})"),
    "download-video": lambda: translate("Errors", "The video download failed (exit code {exit_code})"),
    "download-audio": lambda: translate("Errors", "The audio download failed (exit code {exit_code})"),
}

DECODE_ERRORS: dict[str, Callable[[], str]] = {
    "audio": lambda: translate("Errors", "The audio has decoding errors"),
    "video": lambda: translate("Errors", "The video has decoding errors"),
}

GENERIC_MESSAGE: Callable[[], str] = lambda: translate("Errors", "The step failed")


def _template(info: ErrorInfo) -> Callable[[], str] | None:
    if info.code == "command-failed":
        return OPERATIONS.get(str(info.params.get("operation", "")))
    if info.code == "decode-errors":
        return DECODE_ERRORS.get(str(info.params.get("media", "")))
    return MESSAGES.get(info.code)


def error_message(info: ErrorInfo) -> str:
    """The translated message of an error, without the raw detail; without a known code (or with parameters that fall
    short), the generic message."""
    template = _template(info)
    if template is None:
        return GENERIC_MESSAGE()
    try:
        return template().format(**info.params)
    except (KeyError, IndexError, ValueError):
        return GENERIC_MESSAGE()


def error_text(info: ErrorInfo) -> str:
    """Plain text: the message and, on another line, the raw detail. Without a code only the detail is left."""
    if not info.code:
        return info.detail
    return f"{error_message(info)}\n{info.detail}" if info.detail else error_message(info)


def error_html(info: ErrorInfo) -> str:
    """Like `error_text` but for a rich text label: the detail goes in a secondary tone."""
    if not info.code:
        return html.escape(info.detail).replace("\n", "<br>")
    message = html.escape(error_message(info))
    if not info.detail:
        return message
    detail = html.escape(info.detail).replace("\n", "<br>")
    return f"{message}<br><span style=\"color: {TEXT_MUTED.name()};\">{detail}</span>"


def exception_text(error: BaseException) -> str:
    """The text of an exception for a notice: an error with a code is translated, any other shows its text."""
    if isinstance(error, CodedError):
        return error_text(error.info)
    return str(error)
