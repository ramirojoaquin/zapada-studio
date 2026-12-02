"""Letra de la voz principal con WhisperX large-v3 (entorno de whisper-ffmpeg). Contrato en docs/formats.md.

Uso: transcribe_lyrics.py <carpeta-obra>
Lee la pista lead_vocals de Transcripcion/stems y `lyrics_language` de obra.json (si falta, Whisper detecta el
idioma), transcribe, alinea por caracteres y escribe Transcripcion/lyrics/lyrics.json. Carga cada modelo una vez.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import whisperx

from zapada import stems
from zapada.errors import CodedError, run_cli
from zapada.lyrics.alignment import words_from_alignment
from zapada.lyrics.language import pick_language
from zapada.lyrics.document import build_lyrics_document, read_fixed_language, write_lyrics_document
from zapada.progress import PlannedStep, ProgressReporter
from zapada.work import load_work

MODEL_NAME = "large-v3"
COMPUTE_TYPE = "int8_float16"
DEVICE = "cuda"
BATCH_SIZE = 4
SAMPLE_RATE = 16000
# Ventanas de 30 s repartidas en la canción para detectar el idioma (una sola puede ser la intro instrumental).
LANGUAGE_WINDOWS = 8
LANGUAGE_WINDOW_SECONDS = 30
# Memoria de GPU libre que pide la etapa: pico medido de unos 3,7 GB (docs/app.md) más margen; con menos no se arranca.
NEEDED_VRAM_MB = 4000
LYRICS_GROUP = "lyrics"
LYRICS_PLAN = (PlannedStep("check-memory", 1, LYRICS_GROUP), PlannedStep("load-models", 2, LYRICS_GROUP),
               PlannedStep("transcribe-vocals", 6, LYRICS_GROUP), PlannedStep("align-words", 2, LYRICS_GROUP),
               PlannedStep("write-lyrics", 1, LYRICS_GROUP))


def free_vram_mb() -> int:
    """Memoria libre de la GPU 0 según nvidia-smi; lanza CodedError si no hay GPU NVIDIA que responda."""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, check=True, timeout=20)
        return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        raise CodedError("lyrics-no-gpu", str(error)) from error


def require_gpu_memory() -> None:
    free = free_vram_mb()
    if free < NEEDED_VRAM_MB:
        raise CodedError("lyrics-low-memory", f"libres {free} MB", free_mb=free, needed_mb=NEEDED_VRAM_MB)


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


def load_align_model_for(language: str):
    """Modelo de alineación del idioma; el idioma sin modelo de alineación falla con un código claro."""
    try:
        return whisperx.load_align_model(language_code=language, device=DEVICE)
    except ValueError as error:
        raise CodedError("lyrics-no-align-model", str(error), language=language) from error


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
    with reporter.step("check-memory"):
        require_gpu_memory()
    reporter.device("load-models", "gpu")
    started = time.perf_counter()
    with reporter.step("load-models"):
        model = whisperx.load_model(MODEL_NAME, device=DEVICE, compute_type=COMPUTE_TYPE, language=fixed_language)
    loaded = time.perf_counter()
    audio = whisperx.load_audio(str(stem_file))
    with reporter.step("transcribe-vocals"):
        if fixed_language:
            language, confidence = fixed_language, None
        else:
            language, confidence = detect_language(model, audio)
        transcription = model.transcribe(audio, batch_size=BATCH_SIZE, language=language)
    transcribed = time.perf_counter()
    with reporter.step("align-words"):
        align_model, metadata = load_align_model_for(language)
        aligned = whisperx.align(transcription["segments"], align_model, metadata, audio, DEVICE,
                                 return_char_alignments=True)
    aligned_at = time.perf_counter()
    with reporter.step("write-lyrics"):
        lyrics = build_lyrics_document(words_from_alignment(aligned), language,
                                       "fixed" if fixed_language else "detected", confidence, MODEL_NAME,
                                       COMPUTE_TYPE, len(audio) / SAMPLE_RATE)
        write_lyrics_document(paths.lyrics_file, lyrics)
    print(f"Letra: idioma {language}, {len(lyrics['verses'])} versos, carga {loaded - started:.1f} s, "
          f"transcripción {transcribed - loaded:.1f} s, alineación {aligned_at - transcribed:.1f} s",
          file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Letra de la voz principal con WhisperX")
    parser.add_argument("work_dir", type=Path)
    return run_lyrics(parser.parse_args().work_dir)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
