"""Una obra de prueba con pistas separadas, notas, marcadores y anotaciones, para las pruebas de exportación."""
import json
from pathlib import Path

import numpy as np
import soundfile

from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription.track_notes import record_track
from zapada.works.annotations import add_annotation, write_annotations_file
from zapada.works.work import WorkPaths

SOURCE_URL = "https://example.com/watch?v=sample"
SAMPLE_RATE = 8000


def write_tone(path: Path, seconds: float = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = np.sin(np.linspace(0, 440 * seconds, int(SAMPLE_RATE * seconds)))[:, None] * np.ones((1, 2)) * 0.3
    soundfile.write(str(path), samples, SAMPLE_RATE)


def write_notes(path: Path, notes: list[tuple[int, float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "source": path.stem, "pedal": [],
               "notes": [{"pitch": pitch, "start": start, "end": end, "velocity": 90} for pitch, start, end in notes]}
    path.write_text(json.dumps(payload), encoding="utf-8")


def make_sample_work(root: Path) -> WorkPaths:
    """Obra con 2 pistas separadas (bass, drums) transcriptas, 2 marcadores, 1 loop y 2 anotaciones."""
    paths = WorkPaths(root)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({
        "version": 1, "id": "sample", "title": "Obra de prueba", "source_url": SOURCE_URL, "artist": "Banda",
        "duration": 1.0, "kind": "audio", "original": "Video/original.wav", "proxy": "/tmp/proxy.mp4",
        "audio": "Transcripcion/audio.wav", "created": "2026-12-08T10:00:00+00:00"}), encoding="utf-8")
    write_tone(paths.video_dir / "original.wav")
    write_tone(paths.audio_file)
    entries = []
    for name in ("bass", "drums"):
        write_tone(paths.stem_file(name))
        entries.append(StemEntry(name, f"{name}.flac", "prueba", -20.0))
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=SAMPLE_RATE, stems=entries))
    for track, notes in {"bass": [(40, 0.0, 0.5), (43, 0.5, 1.0)], "drums": [(36, 0.0, 0.1), (38, 0.5, 0.6)]}.items():
        write_notes(paths.midi_dir / f"track-{track}.notes.json", notes)
        record_track(paths, track, {"instrument": track, "instrument_choice": "suggested"})
    paths.markers_file.write_text(json.dumps({
        "version": 1, "updated": "2026-12-08T10:00:00+00:00",
        "markers": [{"id": "m-1", "time": 0.25, "label": "Intro"}, {"id": "m-2", "time": 0.75, "label": "Estribillo"}],
        "loops": [{"id": "l-1", "start": 0.25, "end": 0.75, "label": "Puente"}], "downbeats": []}), encoding="utf-8")
    annotations, _ = add_annotation([], 0.2, 0.2, "Entra el bajo", "Ana")
    annotations, _ = add_annotation(annotations, 0.5, 0.9, "Cuidado con el cierre", "Luis", "drums")
    write_annotations_file(paths.annotations_file, annotations)
    return paths
