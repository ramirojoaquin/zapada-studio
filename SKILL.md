---
name: piano-lab
description: Sacar piezas de piano desde videos. App de escritorio (PySide6 + libmpv) con biblioteca, reproductor de práctica (velocidad, loops, marcadores, transposición, cuadro a cuadro instantáneo con proxy all-intra) y piano roll; pipeline de transcripción audio a MIDI (Transkun), espectrograma CQT, PDF a MusicXML/MIDI (Audiveris) y MIDI a partitura borrador (MuseScore).
run: ./run.sh <comando> [args]
---

# PianoLab

Contrato de archivos: `docs/formats.md`. Guía de la app y atajos: `docs/app.md`. Partituras y OMR: `docs/omr.md`.

## Comandos

| Comando | Qué hace |
|---|---|
| `./run.sh app` | Abre la app (también desde el menú: `scripts/install-desktop.sh` instala el lanzador). |
| `./run.sh fetch <url\|archivo> <carpeta-obra> [--title T] [--force]` | Baja el video (yt-dlp en paralelo), arma `Video/original.mkv`, el proxy all-intra en `<carpeta de proxies>` y `audio.wav`. Idempotente. |
| `./run.sh transcribe-audio <obra>` | Audio a MIDI con Transkun 2.0.1 (velocidad y pedal). En GPU ~22x tiempo real (medido 60 s en 5 a 7 s); sin GPU NVIDIA o con `PIANO_LAB_DEVICE=cpu` corre en CPU, ~2x tiempo real con 8 hilos (60 s en 27 s). |
| `./run.sh analyze <obra>` | Espectrograma CQT en teselas para el piano roll. |
| `./run.sh import-score <archivo> <carpeta>` | Partitura a MusicXML, MIDI, notes.json y PDF: PDF e imágenes con Audiveris 5.11 (JRE propio en `engines/omr/vendor`); MusicXML, mxl, MuseScore, MEI, ABC y Humdrum sin reconocimiento. |
| `./run.sh score <obra> [fuente]` | Notas transcriptas a MusicXML y PDF borrador (pulso, cuantización, manos). |

## Dónde vive cada cosa

- Obras con proyecto: `~/projects/<Nombre>/` (`Video/`, `Transcripcion/`, opcional `Partitura/`). Obras rápidas: `<ruta local>>/`.
- Proxies regenerables: `<carpeta de proxies>`.
- Runtimes aislados: `.venv` (app y pipeline liviano), `engines/transkun/.venv` (torch CUDA, 5,7 GB; sin GPU NVIDIA, `scripts/build-transkun-cpu.sh` arma uno de torch CPU de 1,2 GB, ver docs/app.md), `engines/omr/.venv` (music21, beat tracking). Pesos en `<ruta local>`.

## Tests

```bash
PYTHONPATH=src uv run --with pytest pytest tests -q
engines/omr/.venv/bin/python -m pytest tests/test_omr*.py tests/test_score*.py -q
```

## Límites conocidos

- Partitura desde transcripción: borrador poco confiable con rubato fuerte (el pulso detectado no coincide con los compases reales).
- OMR: en la Balada 1 reconoce 81,5 % de las notas con 99,2 % de precisión; pierde el 6/4 desde el compás 8 y el MusicXML no abre en MuseScore.
- Video a MIDI: ~7 % de las notas no tienen el final detectado y usan el del audio o 0,1 s.
- Video a MIDI no separa manos cuando ambas tienen el mismo color.
