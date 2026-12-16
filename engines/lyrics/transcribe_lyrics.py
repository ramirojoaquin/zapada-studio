"""Lyrics of the lead vocals with WhisperX large-v3. Contract in docs/formats.md.

Usage: transcribe_lyrics.py <work-folder> [--provided | --realign-verse N ...]
It reads the lead_vocals track of Transcription/stems and `lyrics_language` of work.json (if missing, Whisper detects
the language), transcribes, aligns by characters with the free model of the language (zapada.lyrics.align_models;
without a model, the lyrics come out by verses with Whisper's timing) and writes Transcription/lyrics/lyrics.json. It
loads each model once and frees Whisper before loading the alignment one.

With `--provided` it does not transcribe: it aligns the lyrics the user chose (lyrics/provided.json: LRCLIB, pasted
text or `.lrc`) with the voice using only the alignment model of the language. With `--realign-verse N`
(the lyrics editor; repeatable, one model load) it aligns again the text of verse N of lyrics.json in its window of
the voice.
Neither loads Whisper.
"""
from __future__ import annotations

import argparse
import gc
import sys
import time
from pathlib import Path

import torch
import whisperx

from zapada.errors import CodedError, run_cli
from zapada.lyrics import align_models
from zapada.lyrics.alignment import words_from_alignment
from zapada.lyrics.chunked_alignment import ChunkedEmissionModel
from zapada.lyrics.document import (
    LANGUAGE_DETECTED,
    LANGUAGE_FIXED,
    LyricsHeader,
    build_lyrics_document,
    build_verse_lyrics_document,
    ensure_edited_lyrics_can_be_replaced,
    read_fixed_language,
    read_lyrics_document,
    read_lyrics_language,
    write_lyrics_document,
)
from zapada.lyrics.editing import LyricsEditSession, verse_text
from zapada.lyrics.language import pick_language
from zapada.lyrics.provided import alignment_segments, build_provided_document, build_provided_verse_document
from zapada.lyrics.sources import read_provided
from zapada.progress import PHASE_LOADING_MODEL, PHASE_WAITING_FOR_MEMORY, PlannedStep, ProgressReporter
from zapada.runtime import locations, resource_budget, whisper_model
from zapada.runtime.device import (
    BYTES_PER_MB,
    CPU,
    CUDA,
    MPS,
    cpu_thread_count,
    empty_cache,
    progress_device,
    read_preference,
    report_device,
    resolve_backend,
    select_device,
)
from zapada.runtime.engine_options import wants_reduced_memory
from zapada.runtime.resource_budget import read_free_vram_mb
from zapada.separation import stems
from zapada.works import pipeline
from zapada.works.media import work_kind
from zapada.works.stages import LYRICS_STAGE
from zapada.works.work import WorkPaths, load_work

MODEL_NAME = "large-v3"
COMPUTE_TYPE = "int8_float16"
# Whisper (CTranslate2) only runs on an NVIDIA GPU: on the CPU (no GPU, "CPU only", or an AMD or Intel GPU) it uses int8
# weights, because float16 does not exist there. The alignment (torch) does run on whatever GPU there is.
CPU_COMPUTE_TYPE = "int8"
BATCH_SIZE = 4
# The memory-saving way (reduced profile): one window at a time.
REDUCED_BATCH_SIZE = 1
SAMPLE_RATE = 16000
# 30 s windows spread over the song to detect the language (a single one may be the instrumental intro).
LANGUAGE_WINDOWS = 8
LANGUAGE_WINDOW_SECONDS = 30
# The alignment runs with Whisper already freed: it asks for its model weights plus this margin for the computation (in
# a band work, 1204 MB of weights and a process peak of 2768 MB when aligning; docs/app.md).
ALIGN_WORKSPACE_MB = 1600
# Alignment models are downloaded from their official origin (first use of each language); afterwards the stage does not
# use the network.
LYRICS_GROUP = "lyrics"
LYRICS_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("load-models", 2, LYRICS_GROUP),
               PlannedStep("transcribe-vocals", 6, LYRICS_GROUP), PlannedStep("download-model", 2, LYRICS_GROUP),
               PlannedStep("align-words", 2, LYRICS_GROUP), PlannedStep("write-lyrics", 1, LYRICS_GROUP))


ALIGN_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("download-model", 2, LYRICS_GROUP),
              PlannedStep("align-words", 6, LYRICS_GROUP), PlannedStep("write-lyrics", 1, LYRICS_GROUP))


def plan_devices(torch_module) -> tuple[str, str, str]:
    """Device of the alignment, device of Whisper and Whisper's compute type.

    Whisper (CTranslate2) runs on the GPU only if it is NVIDIA; on AMD (ROCm) and Intel (XPU) it transcribes on the CPU
    and the alignment (torch) goes to whatever GPU there is.
    """
    align_device = select_device(torch_module)
    if resolve_backend(read_preference(), torch_module) == CUDA:
        return align_device, CUDA, COMPUTE_TYPE
    return align_device, CPU, CPU_COMPUTE_TYPE


def require_gpu_memory(needed_mb: int, torch_device: str) -> None:
    free = read_free_vram_mb()
    if free is None:
        if torch_device == MPS:
            return
        raise CodedError("lyrics-no-gpu", "the GPU does not report its free memory")
    if free < needed_mb:
        raise CodedError("lyrics-low-memory", f"{free} MB free", free_mb=free, needed_mb=needed_mb)


def fit_whisper_memory(torch_device: str, reporter: ProgressReporter) -> int:
    """The batch size Whisper runs with: the normal one if it fits in the free VRAM, one window at a time if only that
    does (it waits a little for the memory other steps hold first); fails with the least it needs if neither fits."""
    fit, free = resource_budget.wait_for_gpu_fit(
        "lyrics", read_free_vram_mb, wants_reduced_memory(),
        on_wait=lambda free_mb, needed_mb: reporter.phase("check-memory", PHASE_WAITING_FOR_MEMORY, free_mb=free_mb,
                                                          needed_mb=needed_mb))
    if free is None:
        require_gpu_memory(0, torch_device)
    elif not fit.fits:
        raise CodedError("lyrics-low-memory", f"{free} MB free", free_mb=free, needed_mb=fit.needed_mb)
    return REDUCED_BATCH_SIZE if fit.is_reduced else BATCH_SIZE


def detect_language(model, audio) -> tuple[str, float]:
    """Language of the song: Whisper detects on several spread windows and their probabilities are added up."""
    window = SAMPLE_RATE * LANGUAGE_WINDOW_SECONDS
    if len(audio) <= window:
        starts = [0]
    else:
        last_start = len(audio) - window
        starts = [round(last_start * index / (LANGUAGE_WINDOWS - 1)) for index in range(LANGUAGE_WINDOWS)]
    probabilities = []
    for start in starts:
        _, _, language_probabilities = model.model.detect_language(audio[start:start + window])
        probabilities.append(dict(language_probabilities))
    return pick_language(probabilities)


def ensure_align_model(model: align_models.AlignModel, reporter: ProgressReporter) -> Path:
    """Folder of the alignment model with its weights verified; the first use of the language downloads it."""
    if align_models.is_downloaded(model, locations.align_models_dir()):
        reporter.skip("download-model")
    else:
        with reporter.step("download-model"):
            align_models.download_align_model(
                model, locations.align_models_dir(),
                lambda done, total: reporter.update("download-model", done, total or None, "bytes"))
    return align_models.verify_weights(model, locations.align_models_dir())


def free_gpu_memory(torch_device: str) -> None:
    """Returns to the GPU the memory of the models already released (Whisper, before loading the alignment one)."""
    gc.collect()
    empty_cache(torch, torch_device)


def align_segments(segments: list[dict], audio, language: str, align_model: align_models.AlignModel,
                   align_device: str, reporter: ProgressReporter) -> dict:
    """Aligns the segments (text, start, end) by character with the alignment model of the language: it downloads it
    the first time, loads it once and releases it when done."""
    model_dir = ensure_align_model(align_model, reporter)
    with reporter.step("align-words"):
        if align_device != CPU:
            require_gpu_memory(align_model.weights_bytes // BYTES_PER_MB + ALIGN_WORKSPACE_MB, align_device)
        loaded_align_model, metadata = whisperx.load_align_model(language, align_device, model_name=str(model_dir))
        chunked_model = ChunkedEmissionModel(loaded_align_model, metadata["type"])
        aligned = whisperx.align(segments, chunked_model, metadata, audio, align_device, return_char_alignments=True)
    del loaded_align_model, chunked_model
    free_gpu_memory(align_device)
    return aligned


def load_lead_vocals(paths):
    """The lead vocals track as WhisperX audio; it fails if the track is missing or silent."""
    manifest = stems.read_manifest(paths.stems_manifest_file)
    stem_file = paths.stem_file(stems.LEAD_VOCALS_STEM)
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None or not stem_file.is_file():
        raise CodedError("lyrics-no-lead-vocals", path=str(stem_file))
    if not stems.is_child_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        raise CodedError("lyrics-lead-vocals-silent", path=str(stem_file))
    return whisperx.load_audio(str(stem_file))


def skip_if_not_applicable(paths: WorkPaths, document: dict, reporter: ProgressReporter) -> bool:
    """The import queues the lyrics together with separate-vocals, before anyone knows whether the lead vocals have
    sound. When the stage runs it asks the planner's own rule (`pipeline.not_applicable_reason`): if the lead vocals
    came out silent or missing, or the vocals were discarded, every step is skipped and the job ends well. The app
    then derives "not applicable" with its reason from the disk, as it does for a stage it never queued."""
    reason = pipeline.not_applicable_reason(paths, LYRICS_STAGE, work_kind(document))
    if not reason:
        return False
    for planned in LYRICS_PLAN:
        reporter.skip(planned.id)
    print(f"Lyrics do not apply to this work: {reason}", file=sys.stderr)
    return True


def run_aligned_text(work_dir: Path, is_replacing_allowed: bool) -> int:
    """Aligns the chosen lyrics (lyrics/provided.json) without transcribing and writes lyrics.json."""
    paths, document = load_work(work_dir)
    ensure_edited_lyrics_can_be_replaced(paths.lyrics_file, is_replacing_allowed)
    provided = read_provided(paths.lyrics_file.parent / "provided.json")
    existing = read_lyrics_language(paths.lyrics_file)
    language = read_fixed_language(document) or (existing.code if existing is not None else None)
    if language is None:
        raise CodedError("lyrics-language-required")
    reporter = ProgressReporter()
    reporter.plan(ALIGN_PLAN)
    align_device = select_device(torch)
    reporter.skip("check-memory")
    started = time.perf_counter()
    audio = load_lead_vocals(paths)
    header = LyricsHeader(language, LANGUAGE_FIXED, None, "provided", "", len(audio) / SAMPLE_RATE,
                          provided.source, provided.lrclib_id)
    align_model = align_models.align_model_for(language)
    if align_model is None:
        reporter.skip("download-model")
        reporter.skip("align-words")
        lyrics = build_provided_verse_document(provided, header)
    else:
        aligned = align_segments(alignment_segments(provided, header.duration_seconds), audio, language, align_model,
                                 align_device, reporter)
        lyrics = build_provided_document(provided, words_from_alignment(aligned), header, align_model.repository)
    aligned_at = time.perf_counter()
    with reporter.step("write-lyrics"):
        write_lyrics_document(paths.lyrics_file, lyrics)
    print(f"Lyrics from {provided.source}: language {language}, {len(lyrics['verses'])} verses, alignment "
          f"{lyrics['alignment']}, alignment of the given text {aligned_at - started:.1f} s", file=sys.stderr)
    return 0


def run_realign_verses(work_dir: Path, verse_indexes: list[int]) -> int:
    """Aligns again the text of some verses of lyrics.json, each in its window of the voice, loading the model once,
    and rewrites them. The file is read again before writing: a verse corrected while the model worked (its text no
    longer the one aligned) keeps its correction and its mark."""
    paths, _ = load_work(work_dir)
    document = read_lyrics_document(paths.lyrics_file)
    verse_count = 0 if document is None else len(document.get("verses", []))
    if document is None or not verse_indexes or not all(0 <= index < verse_count for index in verse_indexes):
        raise CodedError("lyrics-unreadable", path=str(paths.lyrics_file))
    session = LyricsEditSession(document)
    windows = {index: session.realign_window(index) for index in sorted(set(verse_indexes))}
    language = session.language
    align_model = align_models.align_model_for(language)
    reporter = ProgressReporter()
    reporter.plan(ALIGN_PLAN)
    reporter.skip("check-memory")
    started = time.perf_counter()
    aligned_words = {}
    if align_model is None:
        reporter.skip("download-model")
        reporter.skip("align-words")
    else:
        audio = load_lead_vocals(paths)
        segments = [{"text": text, "start": start, "end": end} for text, start, end in windows.values()]
        aligned = align_segments(segments, audio, language, align_model, select_device(torch), reporter)
        if len(aligned["segments"]) != len(windows):
            raise CodedError("lyrics-unreadable", path=str(paths.lyrics_file))
        aligned_words = {index: words_from_alignment({"segments": [segment]})
                         for index, segment in zip(windows, aligned["segments"], strict=True)}
    fresh = read_lyrics_document(paths.lyrics_file)
    if fresh is None:
        raise CodedError("lyrics-unreadable", path=str(paths.lyrics_file))
    session = LyricsEditSession(fresh)
    realigned = 0
    for index, (text, _start, _end) in windows.items():
        if index >= len(session.verses) or verse_text(session.verses[index]) != text:
            continue
        realigned += 1
        if align_model is None:
            session.verses[index].pop("needs_realign", None)
            session.document["is_edited"] = True
        else:
            session.apply_realigned_words(index, aligned_words[index])
    with reporter.step("write-lyrics"):
        write_lyrics_document(paths.lyrics_file, session.document)
    print(f"{realigned} of {len(windows)} verses realigned in {time.perf_counter() - started:.1f} s",
          file=sys.stderr)
    return 0


def run_lyrics(work_dir: Path, is_replacing_allowed: bool) -> int:
    """Transcribes the lead vocals with Whisper, aligns the words and writes lyrics.json. If the stage does not apply
    to the work it skips every step and writes nothing (see `skip_if_not_applicable`)."""
    paths, document = load_work(work_dir)
    reporter = ProgressReporter()
    reporter.plan(LYRICS_PLAN)
    if skip_if_not_applicable(paths, document, reporter):
        return 0
    ensure_edited_lyrics_can_be_replaced(paths.lyrics_file, is_replacing_allowed)
    audio = load_lead_vocals(paths)
    transcribe_and_write(audio, document, reporter, paths.lyrics_file)
    return 0


def transcribe_and_write(audio, document: dict, reporter: ProgressReporter, output: Path) -> None:
    """The steps after the audio is loaded, language rules of the
    work, Whisper, alignment and the lyrics document written to `output`."""
    fixed_language = read_fixed_language(document)
    align_device, transcribe_device, compute_type = plan_devices(torch)
    is_transcribing_on_gpu = transcribe_device == CUDA
    batch_size = BATCH_SIZE
    with reporter.step("check-memory"):
        if is_transcribing_on_gpu:
            batch_size = fit_whisper_memory(align_device, reporter)
    # Whisper runs on the processor by design where it cannot use the card (AMD, Intel): only without a usable GPU is
    # that a fallback.
    report_device(reporter, "load-models", transcribe_device, is_fallback=align_device == CPU)
    started = time.perf_counter()
    with reporter.step("load-models"):
        reporter.phase("load-models", PHASE_LOADING_MODEL, model=f"whisper:{MODEL_NAME}",
                       device=progress_device(transcribe_device))
        model = whisperx.load_model(str(whisper_model.ensure_whisper_model()), device=transcribe_device,
                                    compute_type=compute_type, language=fixed_language,
                                    threads=4 if is_transcribing_on_gpu else cpu_thread_count())
    loaded = time.perf_counter()
    with reporter.step("transcribe-vocals"):
        if fixed_language:
            language, confidence = fixed_language, None
        else:
            language, confidence = detect_language(model, audio)
        transcription = model.transcribe(audio, batch_size=batch_size, language=language)
    del model
    free_gpu_memory(align_device)
    transcribed = time.perf_counter()
    header = LyricsHeader(language, LANGUAGE_FIXED if fixed_language else LANGUAGE_DETECTED, confidence, MODEL_NAME,
                          compute_type, len(audio) / SAMPLE_RATE)
    align_model = align_models.align_model_for(language)
    if align_model is None:
        reporter.skip("download-model")
        reporter.skip("align-words")
        lyrics = build_verse_lyrics_document(transcription["segments"], header)
    else:
        if is_transcribing_on_gpu != (align_device != CPU):
            report_device(reporter, "align-words", align_device)
        aligned = align_segments(transcription["segments"], audio, language, align_model, align_device, reporter)
        lyrics = build_lyrics_document(words_from_alignment(aligned), header, align_model.repository)
    aligned_at = time.perf_counter()
    with reporter.step("write-lyrics"):
        write_lyrics_document(output, lyrics)
    print(f"Lyrics: language {language}, {len(lyrics['verses'])} verses, alignment {lyrics['alignment']} "
          f"({lyrics['align_model'] or 'no free model'}), load {loaded - started:.1f} s, "
          f"transcription {transcribed - loaded:.1f} s, alignment {aligned_at - transcribed:.1f} s",
          file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Lyrics of the lead vocals with WhisperX")
    parser.add_argument("work_dir", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provided", action="store_true",
                      help="align the lyrics of lyrics/provided.json without transcribing")
    mode.add_argument("--realign-verse", type=int, metavar="N", action="append",
                      help="align verse N of lyrics.json again (repeat it for several verses: one model load)")
    parser.add_argument("--replace-edited", action="store_true",
                        help="allow overwriting lyrics corrected by hand (without this the engine protects them)")
    arguments = parser.parse_args()
    if arguments.provided:
        return run_aligned_text(arguments.work_dir, arguments.replace_edited)
    if arguments.realign_verse:
        return run_realign_verses(arguments.work_dir, arguments.realign_verse)
    return run_lyrics(arguments.work_dir, arguments.replace_edited)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
