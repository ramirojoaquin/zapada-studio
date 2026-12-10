"""Letra de la voz principal con WhisperX large-v3 (entorno propio de CUDA 12). Contrato en docs/formats.md.

Uso: transcribe_lyrics.py <carpeta-obra> [--provided | --realign-verse N]
Lee la pista lead_vocals de Transcripcion/stems y `lyrics_language` de obra.json (si falta, Whisper detecta el
idioma), transcribe, alinea por caracteres con el modelo libre del idioma (zapada.lyrics.align_models; sin modelo, la
letra sale por versos con los tiempos de Whisper) y escribe Transcripcion/lyrics/lyrics.json. Carga cada modelo una
vez y libera Whisper antes de cargar el de alineación.

Con `--provided` no transcribe: alinea la letra que el usuario eligió (lyrics/provided.json: LRCLIB, texto pegado o
`.lrc`, COMP-16) con la voz usando solo el modelo de alineación del idioma. Con `--realign-verse N` (COMP-17) alinea de
nuevo el texto del verso N de lyrics.json en su ventana de la voz. Ninguno de los 2 carga Whisper.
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
from zapada.lyrics.editing import LyricsEditSession
from zapada.lyrics.language import pick_language
from zapada.lyrics.provided import alignment_segments, build_provided_document, build_provided_verse_document
from zapada.lyrics.sources import read_provided
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import locations
from zapada.runtime.device import (
    CPU,
    CUDA,
    MPS,
    cpu_thread_count,
    empty_cache,
    read_preference,
    resolve_backend,
    select_device,
)
from zapada.runtime.resource_budget import read_free_vram_mb, vram_needed_mb
from zapada.separation import stems
from zapada.works.work import load_work

MODEL_NAME = "large-v3"
COMPUTE_TYPE = "int8_float16"
# Whisper (CTranslate2) solo corre en GPU NVIDIA: en CPU (sin GPU, con "solo CPU", o con una GPU AMD o Intel) usa pesos
# int8, porque float16 no existe allí. La alineación (torch) sí corre en la GPU que haya.
CPU_COMPUTE_TYPE = "int8"
BATCH_SIZE = 4
SAMPLE_RATE = 16000
# Ventanas de 30 s repartidas en la canción para detectar el idioma (una sola puede ser la intro instrumental).
LANGUAGE_WINDOWS = 8
LANGUAGE_WINDOW_SECONDS = 30
# La alineación corre con Whisper ya liberado: pide los pesos de su modelo más este margen para el cómputo (en una obra de banda,
# 1204 MB de pesos y un pico de 2768 MB del proceso al alinear; docs/app.md).
ALIGN_WORKSPACE_MB = 1600
# Modelos de alineación bajados de su origen oficial (primer uso de cada idioma); después la etapa no usa la red.
LYRICS_GROUP = "lyrics"
LYRICS_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("load-models", 2, LYRICS_GROUP),
               PlannedStep("transcribe-vocals", 6, LYRICS_GROUP), PlannedStep("download-model", 2, LYRICS_GROUP),
               PlannedStep("align-words", 2, LYRICS_GROUP), PlannedStep("write-lyrics", 1, LYRICS_GROUP))


ALIGN_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("download-model", 2, LYRICS_GROUP),
              PlannedStep("align-words", 6, LYRICS_GROUP), PlannedStep("write-lyrics", 1, LYRICS_GROUP))


def plan_devices(torch_module) -> tuple[str, str, str]:
    """Dispositivo de la alineación, de Whisper y el tipo de cómputo de Whisper.

    Whisper (CTranslate2) corre en la GPU solo si es NVIDIA; en AMD (ROCm) e Intel (XPU) transcribe en CPU y la
    alineación (torch) va a la GPU que haya.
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
        raise CodedError("lyrics-no-gpu", "la GPU no informa su memoria libre")
    if free < needed_mb:
        raise CodedError("lyrics-low-memory", f"libres {free} MB", free_mb=free, needed_mb=needed_mb)


def detect_language(model, audio) -> tuple[str, float]:
    """Idioma de la canción: Whisper detecta en varias ventanas repartidas y se suman sus probabilidades."""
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
    """Carpeta del modelo de alineación con sus pesos verificados; el primer uso del idioma lo baja (OSS-06)."""
    if align_models.is_downloaded(model, locations.align_models_dir()):
        reporter.skip("download-model")
    else:
        with reporter.step("download-model"):
            align_models.download_align_model(
                model, locations.align_models_dir(),
                lambda done, total: reporter.update("download-model", done, total or None, "bytes"))
    return align_models.verify_weights(model, locations.align_models_dir())


def free_gpu_memory(torch_device: str) -> None:
    """Devuelve a la GPU la memoria de los modelos ya soltados (Whisper, antes de cargar el de alineación)."""
    gc.collect()
    empty_cache(torch, torch_device)


def align_segments(segments: list[dict], audio, language: str, align_model: align_models.AlignModel,
                   align_device: str, reporter: ProgressReporter) -> dict:
    """Alinea por letra los segmentos (text, start, end) con el modelo de alineación del idioma: lo baja la primera vez,
    lo carga una vez y lo suelta al terminar."""
    model_dir = ensure_align_model(align_model, reporter)
    with reporter.step("align-words"):
        if align_device != CPU:
            require_gpu_memory(align_model.weights_bytes // (1 << 20) + ALIGN_WORKSPACE_MB, align_device)
        loaded_align_model, metadata = whisperx.load_align_model(language, align_device, model_name=str(model_dir))
        chunked_model = ChunkedEmissionModel(loaded_align_model, metadata["type"])
        aligned = whisperx.align(segments, chunked_model, metadata, audio, align_device, return_char_alignments=True)
    del loaded_align_model, chunked_model
    free_gpu_memory(align_device)
    return aligned


def load_lead_vocals(paths):
    """La pista de la voz principal como audio de WhisperX; los mismos errores que la etapa completa si falta o está en silencio."""
    manifest = stems.read_manifest(paths.stems_manifest_file)
    stem_file = paths.stem_file(stems.LEAD_VOCALS_STEM)
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None or not stem_file.is_file():
        raise CodedError("lyrics-no-lead-vocals", path=str(stem_file))
    if not stems.is_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        raise CodedError("lyrics-lead-vocals-silent", path=str(stem_file))
    return whisperx.load_audio(str(stem_file))


def run_aligned_text(work_dir: Path, is_replacing_allowed: bool) -> int:
    """Alinea la letra elegida (lyrics/provided.json) sin transcribir y escribe lyrics.json."""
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
    print(f"Letra de {provided.source}: idioma {language}, {len(lyrics['verses'])} versos, alineación "
          f"{lyrics['alignment']}, alineación del texto dado {aligned_at - started:.1f} s", file=sys.stderr)
    return 0


def run_realign_verse(work_dir: Path, verse_index: int) -> int:
    """Alinea de nuevo el texto de un verso de lyrics.json en su ventana de la voz y lo reescribe."""
    paths, _ = load_work(work_dir)
    document = read_lyrics_document(paths.lyrics_file)
    if document is None or not 0 <= verse_index < len(document.get("verses", [])):
        raise CodedError("lyrics-unreadable", path=str(paths.lyrics_file))
    session = LyricsEditSession(document)
    text, window_start, window_end = session.realign_window(verse_index)
    language = session.language
    align_model = align_models.align_model_for(language)
    reporter = ProgressReporter()
    reporter.plan(ALIGN_PLAN)
    reporter.skip("check-memory")
    started = time.perf_counter()
    if align_model is None:
        reporter.skip("download-model")
        reporter.skip("align-words")
        session.verses[verse_index].pop("needs_realign", None)
        session.document["is_edited"] = True
    else:
        audio = load_lead_vocals(paths)
        aligned = align_segments([{"text": text, "start": window_start, "end": window_end}], audio, language,
                                 align_model, select_device(torch), reporter)
        session.apply_realigned_words(verse_index, words_from_alignment(aligned))
    with reporter.step("write-lyrics"):
        write_lyrics_document(paths.lyrics_file, session.document)
    print(f"Verso {verse_index} realineado en {time.perf_counter() - started:.1f} s", file=sys.stderr)
    return 0


def run_lyrics(work_dir: Path, is_replacing_allowed: bool) -> int:
    paths, document = load_work(work_dir)
    ensure_edited_lyrics_can_be_replaced(paths.lyrics_file, is_replacing_allowed)
    manifest = stems.read_manifest(paths.stems_manifest_file)
    stem_file = paths.stem_file(stems.LEAD_VOCALS_STEM)
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None or not stem_file.is_file():
        raise CodedError("lyrics-no-lead-vocals", path=str(stem_file))
    if not stems.is_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        raise CodedError("lyrics-lead-vocals-silent", path=str(stem_file))
    fixed_language = read_fixed_language(document)
    reporter = ProgressReporter()
    reporter.plan(LYRICS_PLAN)
    align_device, transcribe_device, compute_type = plan_devices(torch)
    is_transcribing_on_gpu = transcribe_device == CUDA
    with reporter.step("check-memory"):
        if is_transcribing_on_gpu:
            require_gpu_memory(vram_needed_mb("lyrics"), align_device)
    reporter.device("load-models", "gpu" if is_transcribing_on_gpu else "cpu")
    started = time.perf_counter()
    with reporter.step("load-models"):
        model = whisperx.load_model(MODEL_NAME, device=transcribe_device, compute_type=compute_type,
                                    language=fixed_language, threads=4 if is_transcribing_on_gpu else cpu_thread_count())
    loaded = time.perf_counter()
    audio = whisperx.load_audio(str(stem_file))
    with reporter.step("transcribe-vocals"):
        if fixed_language:
            language, confidence = fixed_language, None
        else:
            language, confidence = detect_language(model, audio)
        transcription = model.transcribe(audio, batch_size=BATCH_SIZE, language=language)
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
        model_dir = ensure_align_model(align_model, reporter)
        if is_transcribing_on_gpu != (align_device != CPU):
            reporter.device("align-words", "gpu" if align_device != CPU else "cpu")
        with reporter.step("align-words"):
            if align_device != CPU:
                require_gpu_memory(align_model.weights_bytes // (1 << 20) + ALIGN_WORKSPACE_MB, align_device)
            loaded_align_model, metadata = whisperx.load_align_model(language, align_device, model_name=str(model_dir))
            aligned = whisperx.align(transcription["segments"], loaded_align_model, metadata, audio, align_device,
                                     return_char_alignments=True)
        lyrics = build_lyrics_document(words_from_alignment(aligned), header, align_model.repository)
    aligned_at = time.perf_counter()
    with reporter.step("write-lyrics"):
        write_lyrics_document(paths.lyrics_file, lyrics)
    print(f"Letra: idioma {language}, {len(lyrics['verses'])} versos, alineación {lyrics['alignment']} "
          f"({lyrics['align_model'] or 'sin modelo libre'}), carga {loaded - started:.1f} s, "
          f"transcripción {transcribed - loaded:.1f} s, alineación {aligned_at - transcribed:.1f} s",
          file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Letra de la voz principal con WhisperX")
    parser.add_argument("work_dir", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provided", action="store_true", help="alinea la letra de lyrics/provided.json sin transcribir")
    mode.add_argument("--realign-verse", type=int, metavar="N", help="alinea de nuevo el verso N de lyrics.json")
    parser.add_argument("--replace-edited", action="store_true",
                        help="permite pisar una letra corregida a mano (sin esto el motor la protege)")
    arguments = parser.parse_args()
    if arguments.provided:
        return run_aligned_text(arguments.work_dir, arguments.replace_edited)
    if arguments.realign_verse is not None:
        return run_realign_verse(arguments.work_dir, arguments.realign_verse)
    return run_lyrics(arguments.work_dir, arguments.replace_edited)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
