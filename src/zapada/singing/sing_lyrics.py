"""The `sing-lyrics` step: the lyrics of the work sung by the CHiAKi voice over the lead vocals notes, as one more
track of the mixer (docs/formats.md, "Sung lyrics"; docs/app.md, "Sung by the synthetic voice").

It reads `lyrics/lyrics.json` and `midi/track-lead_vocals.notes.json`, builds the sung score (`sung_score`), picks the
phonemizer of the lyrics' language (`phonemizers`; a language the voice does not sing skips the step with
`singing-language-unsupported`), renders it with OpenUtau on the processor and writes `singing/lead_vocals.flac`, at the
rate and with the length of the lead vocals track and its loudness, plus `singing/lead_vocals.json` with how it was
made. Usage: `zapada-studio sing-lyrics <work-folder>`. Without Qt.
"""
from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import numpy
import soundfile

from zapada import formats
from zapada.audio.part_audio import level_render, mix_sample_rate, reference_level
from zapada.errors import CodedError, ErrorInfo, run_cli
from zapada.files import atomic_destination, write_json_atomically
from zapada.lyrics.document import read_lyrics_document
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import addons, locations
from zapada.singing.availability import CREDIT, NOTES_SOURCE, SUNG_TRACK
from zapada.singing.openutau import (
    LEAD_SECONDS,
    OpenUtauRunner,
    find_program,
    phoneme_errors,
    phrase_count,
    score_document,
)
from zapada.singing.phonemizers import phonemizer_for
from zapada.singing.sung_score import SungScore, build_sung_score, read_syllables
from zapada.transcription.notes_io import read_notes_file
from zapada.works.stages import SING_LYRICS_STAGE
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

VOICE_NAME = "CHiAKi"
BUILD_STEP = "build-sung-score"
PHONEMIZE_STEP = "phonemize-lyrics"
RENDER_STEP = SING_LYRICS_STAGE
WRITE_STEP = "write-sung-track"
STEPS = (BUILD_STEP, PHONEMIZE_STEP, RENDER_STEP, WRITE_STEP)
# More unread lyrics than this are left out of singing/<track>.json (the count stays whole).
LISTED_UNREAD_LYRICS = 20

RunnerFactory = Callable[[Path], OpenUtauRunner]


def read_inputs(paths: WorkPaths) -> tuple[dict, list[dict]]:
    """The lyrics document and the lead vocals notes; `singing-lyrics-missing` or `singing-notes-missing` if one of
    them was not made yet."""
    if not paths.lyrics_file.is_file():
        raise CodedError("singing-lyrics-missing")
    document = read_lyrics_document(paths.lyrics_file)
    if document is None:
        raise CodedError("lyrics-unreadable", path=str(paths.lyrics_file))
    notes_file = paths.notes_file(NOTES_SOURCE)
    if not notes_file.is_file():
        raise CodedError("singing-notes-missing")
    notes, _pedal = read_notes_file(notes_file)
    return document, notes


def to_track_audio(samples: numpy.ndarray, rate: int, track_rate: int) -> numpy.ndarray:
    """OpenUtau's mono render as the mixer's tracks are: without the lead OpenUtau puts before the first note, at the
    tracks' rate and in stereo."""
    samples = samples[round(LEAD_SECONDS * rate):]
    if rate != track_rate:
        from math import gcd

        from scipy.signal import resample_poly

        divisor = gcd(rate, track_rate)
        samples = resample_poly(samples, track_rate // divisor, rate // divisor).astype(numpy.float32)
    return numpy.repeat(samples.reshape(-1, 1), 2, axis=1).astype(numpy.float32)


def sung_info(language: str, phonemizer: str, score: SungScore, unread: list[str], seconds: float) -> dict:
    return {
        "version": formats.SUNG_LYRICS_VERSION, "track": SUNG_TRACK, "language": language, "phonemizer": phonemizer,
        "voice": VOICE_NAME, "voice_version": addons.CHIAKI_VERSION,
        "engine": f"OpenUtau-Chiaki {addons.OPENUTAU_VERSION}",
        "credit": CREDIT, "syllables": score.syllable_count, "notes": len(score.notes),
        "melisma_notes": score.melisma_count, "nearest_note_syllables": score.nearest_note_syllables,
        "dropped_notes": score.dropped_notes, "shifted_notes": score.shifted_notes, "phoneme_errors": len(unread),
        "unread_lyrics": unread[:LISTED_UNREAD_LYRICS], "render_seconds": round(seconds, 1),
    }


def installed_runner_factory() -> RunnerFactory:
    """The runner of the installed OpenUtau-Chiaki; `singing-voice-missing` if it is not installed."""
    program = find_program()

    def create(scratch: Path) -> OpenUtauRunner:
        return OpenUtauRunner(program, scratch)

    return create


def sing_work(work_root: Path, reporter: ProgressReporter | None = None,
              runner_factory: RunnerFactory | None = None) -> Path | None:
    """Sings the lyrics of the work into `singing/lead_vocals.flac`; returns it, or None when the voice does not sing
    the lyrics' language (every step skipped with the reason). `runner_factory(scratch)` gives the OpenUtau runner
    (the tests pass a fake one)."""
    paths = WorkPaths(Path(work_root))
    reporter = reporter or ProgressReporter()
    reporter.plan([PlannedStep(BUILD_STEP, 0.02), PlannedStep(PHONEMIZE_STEP, 0.05), PlannedStep(RENDER_STEP, 0.88),
                   PlannedStep(WRITE_STEP, 0.05)])
    document, notes = read_inputs(paths)
    language = str(document.get("language") or "")
    phonemizer = phonemizer_for(language)
    if phonemizer is None:
        reason = ErrorInfo("singing-language-unsupported", {"language": language or "?"})
        for step in STEPS:
            reporter.skip(step, reason)
        logger.info("The voice does not sing %r: nothing to sing in %s", language, paths.root)
        return None
    with reporter.step(BUILD_STEP):
        score = build_sung_score(read_syllables(document), notes)
        if not score.notes:
            raise CodedError("singing-score-empty")
    if runner_factory is None:
        runner_factory = installed_runner_factory()
    cache = locations.resolve(locations.CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="zapada-sing-", dir=cache) as folder:
        scratch = Path(folder)
        runner = runner_factory(scratch)
        project, rendered = scratch / "song.ustx", scratch / "song.wav"
        with reporter.step(PHONEMIZE_STEP):
            runner.write_project(score_document(score.notes, runner.program.voice, phonemizer), project)
            phonemes = runner.phonemize(project, phonemizer)
            unread = phoneme_errors(phonemes)
            if len(unread) >= sum(not note.is_melisma for note in score.notes):
                raise CodedError("singing-phonemes-failed", ", ".join(unread[:5]), language=language)
        phrases = max(phrase_count(phonemes), 1)
        started = time.monotonic()
        with reporter.step(RENDER_STEP):
            reporter.device(RENDER_STEP, "cpu")
            reporter.update(RENDER_STEP, 0, phrases, "segments")
            runner.render(project, phonemizer, rendered,
                          lambda done: reporter.update(RENDER_STEP, min(done, phrases), phrases, "segments"))
        seconds = time.monotonic() - started
        with reporter.step(WRITE_STEP):
            samples, rate = soundfile.read(rendered, dtype="float32", always_2d=False)
            if samples.ndim > 1:
                samples = samples.mean(axis=1)
            track_rate = mix_sample_rate(paths)
            target_rms, frames = reference_level(paths.stem_file(SUNG_TRACK))
            audio = level_render(to_track_audio(samples, rate, track_rate), target_rms, frames)
            output = paths.sung_track_file(SUNG_TRACK)
            with atomic_destination(output) as temporary:
                soundfile.write(temporary, audio, track_rate, subtype="PCM_16", format="FLAC")
            write_json_atomically(paths.sung_info_file(SUNG_TRACK),
                                  sung_info(language, phonemizer, score, unread, seconds))
    logger.info("Sang %d notes (%d syllables) of %s in %.1f s", len(score.notes), score.syllable_count, paths.root,
                seconds)
    return output


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="zapada-studio sing-lyrics",
                                     description="The lyrics sung by the synthetic voice over the lead vocals notes")
    parser.add_argument("work", type=Path)
    parsed = parser.parse_args(arguments)

    def sing() -> int:
        output = sing_work(parsed.work)
        if output is not None:
            print(f"Sung: {output}", flush=True)
        return 0

    return run_cli(sing)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main(sys.argv[1:]))
