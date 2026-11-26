"""score: notes.json (segundos, sin cuantizar) a un borrador MusicXML y PDF."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from omr_tools.beats import load_or_track_beats
from omr_tools.build_score import build_score
from omr_tools.engrave import engrave_pdf
from omr_tools.grid import (estimate_fixed_beats, fit_beats_to_notes, measure_lengths, measure_starts,
                            quantize_notes)
from omr_tools.hands import split_hands

SOURCE_ORDER = ("fused", "audio", "video")


def find_source(transcription_dir: Path, requested: str | None) -> str:
    candidates = (requested,) if requested else SOURCE_ORDER
    for source in candidates:
        if (transcription_dir / "midi" / f"{source}.notes.json").is_file():
            return source
    raise FileNotFoundError(
        f"No hay notas en {transcription_dir / 'midi'} (se buscó: {', '.join(candidates)}): "
        "corré antes transcribe-audio, transcribe-video o fuse"
    )


def draft_score(transcription_dir: Path, source: str, title: str) -> tuple[Path, Path, dict]:
    notes_document = json.loads((transcription_dir / "midi" / f"{source}.notes.json").read_text(encoding="utf-8"))
    notes = sorted(notes_document["notes"], key=lambda item: (item["start"], item["pitch"]))
    if not notes:
        raise ValueError(f"{source}.notes.json no tiene notas")

    audio_path = transcription_dir / "audio.wav"
    beats_cache = transcription_dir / "score" / f"{source}.beats.json"
    if audio_path.is_file():
        beats, downbeats = load_or_track_beats(audio_path, beats_cache)
    elif beats_cache.is_file():
        cached = json.loads(beats_cache.read_text(encoding="utf-8"))
        beats, downbeats = cached["beats"], cached["downbeats"]
    else:
        print("Aviso: no hay audio.wav, se usa un tempo fijo estimado de las notas (sin seguir el rubato)", file=sys.stderr)
        beats, downbeats = estimate_fixed_beats(notes)

    for note, hand in zip(notes, split_hands(notes)):
        note["hand"] = hand
    beats = fit_beats_to_notes(notes, beats)
    quantized = quantize_notes(notes, beats)
    starts = measure_starts(beats, downbeats)
    last_beat = math.ceil(max(item.end for item in quantized))
    measures = measure_lengths([start for start in starts if start < last_beat], last_beat)
    score = build_score(quantized, measures, beats, title)

    score_dir = transcription_dir / "score"
    score_dir.mkdir(parents=True, exist_ok=True)
    musicxml_path = score_dir / f"{source}.musicxml"
    pdf_path = score_dir / f"{source}.pdf"
    score.write("musicxml", fp=str(musicxml_path))
    engrave_pdf(musicxml_path, pdf_path)
    return musicxml_path, pdf_path, {"notes": len(notes), "measures": len(measures), "key": str(score.analyze("key"))}


def main() -> int:
    parser = argparse.ArgumentParser(prog="score", description="notes.json a borrador de partitura (MusicXML y PDF)")
    parser.add_argument("work_dir", type=Path, help="Carpeta de la obra (con Transcripcion/) o la carpeta Transcripcion")
    parser.add_argument("source", nargs="?", help="Fuente: fused, audio o video (por defecto la primera que exista)")
    arguments = parser.parse_args()
    root = arguments.work_dir.expanduser().resolve()
    transcription_dir = root / "Transcripcion" if (root / "Transcripcion").is_dir() else root
    source = find_source(transcription_dir, arguments.source)
    work_file = transcription_dir / "obra.json"
    title = json.loads(work_file.read_text(encoding="utf-8")).get("title", root.name) if work_file.is_file() else root.name
    musicxml_path, pdf_path, summary = draft_score(transcription_dir, source, title)
    print(f"Borrador listo desde {source}: {summary['measures']} compases, {summary['notes']} notas, tonalidad {summary['key']}")
    print(f"  MusicXML: {musicxml_path}")
    print(f"  PDF:      {pdf_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
