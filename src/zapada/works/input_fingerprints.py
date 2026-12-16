"""Content fingerprints of what a step reads from the steps before it.

A step that is downstream of another is not necessarily affected when that one is redone: recognizing the instruments
again can give the same verdicts and the same tracks, and then the chords, the lyrics and the sections would come out
the same. When a step ends, its record stores the fingerprint of the part of its inputs that other steps produce
(`input_fingerprint`); to know whether the step has to be redone, the fingerprint of today's inputs is compared with
the stored one (`has_changed_inputs`). Files are compared by content (SHA-256), never by date, so a step that rewrote
the same bytes changes nothing downstream. Standard library only at import; the readers of the curation and the tracks
are loaded when a fingerprint is computed, like `pipeline.stage_files` does.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
from collections.abc import Callable
from pathlib import Path

from zapada.errors import CodedError
from zapada.works.stages import (
    CHORDS_STAGE,
    LYRICS_STAGE,
    SEPARATE_DRUMS_STAGE,
    SEPARATE_OTHERS_STAGE,
    SEPARATE_VOCALS_STAGE,
    SING_LYRICS_STAGE,
    STRUCTURE_STAGE,
    TRACKS_ANALYSIS_STAGE,
    TRACKS_TRANSCRIPTION_STAGE,
)
from zapada.works.work import WorkPaths

LOGGER = logging.getLogger(__name__)

RECORD_INPUTS_KEY = "inputs"
READ_CHUNK_BYTES = 1 << 20
# Stored for a file that does not exist: a missing input is an input all the same.
ABSENT_FILE = "absent"


@functools.lru_cache(maxsize=512)
def _hash_file(path: str, _modified_ns: int, _size: int) -> str:
    """SHA-256 of a file; the date and size in the key make a rewritten file read again."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(READ_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_file_content(path: Path) -> str:
    try:
        status = path.stat()
    except FileNotFoundError:
        return ABSENT_FILE
    return _hash_file(str(path), status.st_mtime_ns, status.st_size)


def _stem_curation(paths: WorkPaths):
    from zapada.separation.stem_curation import read_curation_document_or_none, stem_curation_from_payload

    payload = read_curation_document_or_none(paths.curation_file)
    return None if payload is None else stem_curation_from_payload(payload)


def _split_verdict(paths: WorkPaths, stem: str) -> dict | None:
    """What a split step (vocals, drums) reads from the curation: whether its track stays, why it is not split and,
    for the drums, whether they are percussion (their tracks are then named by their sound)."""
    from zapada.separation.stem_curation import split_skip_reason
    from zapada.separation.stems import DRUMS_STEM

    curation = _stem_curation(paths)
    if curation is None:
        return None
    verdict = {"is_kept": curation.is_kept(stem), "skip_reason": split_skip_reason(curation, stem)}
    # Only when they are: the fingerprint of a drum kit stays the one 0.3.6 recorded.
    if stem == DRUMS_STEM and curation.is_percussion:
        verdict["is_percussion"] = True
    return verdict


def _vocals_inputs(paths: WorkPaths) -> object:
    from zapada.separation.stems import VOCALS_STEM

    return _split_verdict(paths, VOCALS_STEM)


def _drums_inputs(paths: WorkPaths) -> object:
    from zapada.separation.stems import DRUMS_STEM

    return _split_verdict(paths, DRUMS_STEM)


def _others_inputs(paths: WorkPaths) -> object:
    from zapada.separation.stems import OTHERS_STEM

    curation = _stem_curation(paths)
    return None if curation is None else {"is_kept": curation.is_kept(OTHERS_STEM)}


def _chords_inputs(paths: WorkPaths) -> object:
    """The files of the harmonic mix with their gain, which the curation picks, the whole mix, the beats and the notes
    of the parts with a role in the harmony."""
    from zapada.chords.harmonic_mix import select_harmonic_sources
    from zapada.chords.harmony_parts import notes_input_files

    return {"audio": hash_file_content(paths.audio_file),
            "sources": [[source.file.name, source.gain, hash_file_content(source.file)]
                        for source in select_harmonic_sources(paths)],
            "beats": hash_file_content(paths.beats_file),
            "notes": [[file.name, hash_file_content(file)] for file in notes_input_files(paths)]}


def _tracks_inputs(paths: WorkPaths) -> object:
    """The curation document and the audio of every track the mixer plays."""
    from zapada.audio.track_spectrogram import track_audio_files

    try:
        audio_files = track_audio_files(paths)
        curation = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        curation, audio_files = None, {}
    except (CodedError, OSError, ValueError) as error:
        LOGGER.warning("Cannot fingerprint the tracks of %s: %s", paths.root, error)
        return None
    return {"curation": curation, "tracks": {track: hash_file_content(file) for track, file in audio_files.items()}}


def _lyrics_inputs(paths: WorkPaths) -> object:
    from zapada.separation.stems import LEAD_VOCALS_STEM

    return hash_file_content(paths.stem_file(LEAD_VOCALS_STEM))


def _structure_inputs(paths: WorkPaths) -> object:
    return [hash_file_content(paths.chords_file), hash_file_content(paths.lyrics_file)]


def _sung_lyrics_inputs(paths: WorkPaths) -> object:
    """The lyrics and the lead vocals notes the voice sings: correcting either one makes the sung track outdated."""
    from zapada.singing.availability import NOTES_SOURCE

    return [hash_file_content(paths.lyrics_file), hash_file_content(paths.notes_file(NOTES_SOURCE))]


# What each step reads of the output of the steps before it: only the steps with a reader here are compared; one
# without it counts as changed (the conservative answer).
INPUT_READERS: dict[str, Callable[[WorkPaths], object]] = {
    SEPARATE_VOCALS_STAGE: _vocals_inputs,
    SEPARATE_DRUMS_STAGE: _drums_inputs,
    SEPARATE_OTHERS_STAGE: _others_inputs,
    CHORDS_STAGE: _chords_inputs,
    TRACKS_ANALYSIS_STAGE: _tracks_inputs,
    TRACKS_TRANSCRIPTION_STAGE: _tracks_inputs,
    LYRICS_STAGE: _lyrics_inputs,
    STRUCTURE_STAGE: _structure_inputs,
    SING_LYRICS_STAGE: _sung_lyrics_inputs,
}
# Steps whose own check by date compares only the inputs that `INPUT_READERS` fingerprints in full: a newer input with
# the same fingerprint is a rewrite of the same content, not a change (see `pipeline.derive_stage_state`).
STEPS_COMPARED_BY_CONTENT = frozenset({CHORDS_STAGE, LYRICS_STAGE, STRUCTURE_STAGE, SING_LYRICS_STAGE})


def input_fingerprint(paths: WorkPaths, stage: str) -> str | None:
    """Fingerprint of what `stage` reads from the steps before it, as it is now; None if the step has no fingerprint
    or its inputs cannot be read."""
    reader = INPUT_READERS.get(stage)
    if reader is None:
        return None
    try:
        inputs = reader(paths)
    except (CodedError, OSError, ValueError, KeyError) as error:
        LOGGER.warning("Cannot fingerprint the inputs of %s in %s: %s", stage, paths.root, error)
        return None
    if inputs is None:
        return None
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_recorded_inputs(paths: WorkPaths, stage: str) -> str:
    """The fingerprint stored in the record of `stage` when it last ran; "" if the record has none (a work made before
    the fingerprints, or a step without one) or cannot be read."""
    try:
        document = json.loads(paths.step_record_file(stage).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as error:
        LOGGER.warning("Cannot read the record of the step %s in %s: %s", stage, paths.root, error)
        return ""
    recorded = document.get(RECORD_INPUTS_KEY) if isinstance(document, dict) else None
    return recorded if isinstance(recorded, str) else ""


def has_changed_inputs(paths: WorkPaths, stage: str) -> bool:
    """Whether what `stage` reads from the steps before it differs from what it read when it last ran. True when that
    cannot be told (no fingerprint for the step, none recorded or its inputs unreadable): the step is redone."""
    recorded = read_recorded_inputs(paths, stage)
    current = input_fingerprint(paths, stage) if recorded else None
    return current is None or current != recorded


def is_rewrite_of_same_content(paths: WorkPaths, stage: str) -> bool:
    """A step compared by content whose inputs are newer by date but have the very content it was made from."""
    return stage in STEPS_COMPARED_BY_CONTENT and not has_changed_inputs(paths, stage)
