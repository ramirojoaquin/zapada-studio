"""Letra de la voz principal con WhisperX large-v3 (entorno de whisper-ffmpeg). Contrato en docs/formats.md.

Uso: transcribe_lyrics.py <carpeta-obra>
Lee la pista lead_vocals de Transcripcion/stems y `lyrics_language` de obra.json (si falta, Whisper detecta el
idioma), transcribe, alinea por caracteres con el modelo libre del idioma (zapada.lyrics.align_models; sin modelo, la
letra sale por versos con los tiempos de Whisper) y escribe Transcripcion/lyrics/lyrics.json. Carga cada modelo una
vez y libera Whisper antes de cargar el de alineación.
"""
from __future__ import annotations

import argparse
import gc
import os
import subprocess
import sys
import time
from pathlib import Path

import torch
import whisperx

from zapada import stems
from zapada.device import cpu_thread_count, select_device
from zapada.errors import CodedError, run_cli
from zapada.lyrics import align_models
from zapada.lyrics.alignment import words_from_alignment
from zapada.lyrics.language import pick_language
from zapada.lyrics.document import (LANGUAGE_DETECTED, LANGUAGE_FIXED, LyricsHeader, build_lyrics_document,
                                    build_verse_lyrics_document, read_fixed_language, write_lyrics_document)
from zapada.progress import PlannedStep, ProgressReporter
from zapada.resource_budget import vram_needed_mb
from zapada.work import load_work

MODEL_NAME = "large-v3"
COMPUTE_TYPE = "int8_float16"
# Sin GPU NVIDIA (o con "solo CPU") Whisper corre en CPU con pesos int8: float16 no existe allí.
CPU_COMPUTE_TYPE = "int8"
BATCH_SIZE = 4
SAMPLE_RATE = 16000
# Ventanas de 30 s repartidas en la canción para detectar el idioma (una sola puede ser la intro instrumental).
LANGUAGE_WINDOWS = 8
LANGUAGE_WINDOW_SECONDS = 30
# La alineación corre con Whisper ya liberado: pide los pesos de su modelo más este margen para el cómputo (en BAND,
# 1204 MB de pesos y un pico de 2768 MB del proceso al alinear; docs/app.md).
ALIGN_WORKSPACE_MB = 1600
# Modelos de alineación bajados de su origen oficial (primer uso de cada idioma); después la etapa no usa la red.
ALIGN_MODELS_DIR = Path(os.environ.get("ZAPADA_ALIGN_MODELS", "<ruta local>"))
LYRICS_GROUP = "lyrics"
LYRICS_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("load-models", 2, LYRICS_GROUP),
               PlannedStep("transcribe-vocals", 6, LYRICS_GROUP), PlannedStep("download-model", 2, LYRICS_GROUP),
               PlannedStep("align-words", 2, LYRICS_GROUP), PlannedStep("write-lyrics", 1, LYRICS_GROUP))


def free_vram_mb() -> int:
    """Memoria libre de la GPU 0 según nvidia-smi; lanza CodedError si no hay GPU NVIDIA que responda."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=20)
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        raise CodedError("lyrics-no-gpu", str(error)) from error


def require_gpu_memory(needed_mb: int) -> None:
    free = free_vram_mb()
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
    if align_models.is_downloaded(model, ALIGN_MODELS_DIR):
        reporter.skip("download-model")
    else:
        with reporter.step("download-model"):
            align_models.download_align_model(
                model, ALIGN_MODELS_DIR,
                lambda done, total: reporter.update("download-model", done, total or None, "bytes"))
    return align_models.verify_weights(model, ALIGN_MODELS_DIR)


def free_gpu_memory() -> None:
    """Devuelve a la GPU la memoria de los modelos ya soltados (Whisper, antes de cargar el de alineación)."""
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def run_lyrics(work_dir: Path) -> int:
    paths, document = load_work(work_dir)
    manifest = stems.read_manifest(paths.stems_manifest_file)
    stem_file = paths.stem_file(stems.LEAD_VOCALS_STEM)
    if manifest.entry(stems.LEAD_VOCALS_STEM) is None or not stem_file.is_file():
        raise CodedError("lyrics-no-lead-vocals", path=str(stem_file))
    if not stems.is_stem_audible(manifest, stems.LEAD_VOCALS_STEM):
        raise CodedError("lyrics-lead-vocals-silent", path=str(stem_file))
    fixed_language = read_fixed_language(document)
    reporter = ProgressReporter()
    reporter.plan(LYRICS_PLAN)
    device = select_device(torch)
    is_gpu = device == "cuda"
    compute_type = COMPUTE_TYPE if is_gpu else CPU_COMPUTE_TYPE
    with reporter.step("check-memory"):
        if is_gpu:
            require_gpu_memory(vram_needed_mb("lyrics"))
    reporter.device("load-models", "gpu" if is_gpu else "cpu")
    started = time.perf_counter()
    with reporter.step("load-models"):
        model = whisperx.load_model(MODEL_NAME, device=device, compute_type=compute_type, language=fixed_language,
                                    threads=cpu_thread_count() if not is_gpu else 4)
    loaded = time.perf_counter()
    audio = whisperx.load_audio(str(stem_file))
    with reporter.step("transcribe-vocals"):
        if fixed_language:
            language, confidence = fixed_language, None
        else:
            language, confidence = detect_language(model, audio)
        transcription = model.transcribe(audio, batch_size=BATCH_SIZE, language=language)
    del model
    free_gpu_memory()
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
        with reporter.step("align-words"):
            if is_gpu:
                require_gpu_memory(align_model.weights_bytes // (1 << 20) + ALIGN_WORKSPACE_MB)
            loaded_align_model, metadata = whisperx.load_align_model(language, device, model_name=str(model_dir))
            aligned = whisperx.align(transcription["segments"], loaded_align_model, metadata, audio, device,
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
    return run_lyrics(parser.parse_args().work_dir)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
