---
name: zapada
description: Sacar piezas de piano desde videos. App de escritorio (PySide6 + libmpv) con biblioteca, reproductor de práctica (velocidad, loops, marcadores, transposición, cuadro a cuadro instantáneo con proxy all-intra) y piano roll; pipeline de transcripción audio a MIDI (Transkun), espectrograma CQT, PDF a MusicXML/MIDI (Audiveris) y MIDI a partitura borrador (MuseScore).
run: zapada-studio <comando> [args]
---

# Zapada Studio

Contrato de archivos: `docs/formats.md`. Guía de la app y atajos: `docs/app.md`. Partituras y OMR: `docs/omr.md`.

## Comandos

| Comando | Qué hace |
|---|---|
| `zapada-studio app` | Abre la app (también desde el menú: `zapada-studio install-desktop` instala el lanzador). |
| `zapada-studio fetch <url\|archivo> <carpeta-obra> [--title T] [--force]` | Baja el video (yt-dlp en paralelo), arma `Video/original.mkv`, el proxy all-intra en la carpeta de proxies y `audio.wav`. Idempotente. |
| `zapada-studio transcribe-audio <obra>` | Audio a MIDI con Transkun 2.0.1 (velocidad y pedal). En GPU ~22x tiempo real (medido 60 s en 5 a 7 s); sin GPU NVIDIA o con `ZAPADA_DEVICE=cpu` corre en CPU, ~2x tiempo real con 8 hilos (60 s en 27 s). |
| `zapada-studio analyze <obra>` | Espectrograma CQT en teselas para el piano roll. |
| `zapada-studio import-score <archivo> <carpeta>` | Partitura a MusicXML, MIDI, notes.json y PDF: PDF e imágenes con Audiveris 5.11 (JRE propio en `engines/omr/vendor`); MusicXML, mxl, MuseScore, MEI, ABC y Humdrum sin reconocimiento. |
| `zapada-studio score <obra> [fuente]` | Notas transcriptas a MusicXML y PDF borrador (pulso, cuantización, manos). |

## Dónde vive cada cosa

- Obras con proyecto: `<proyectos>/<Nombre>/` (`Video/`, `Transcripcion/`, opcional `Partitura/`). Obras rápidas: `<rápidas>/<id>/`.
- Proxies regenerables: la carpeta de proxies (docs/formats.md, "Ubicaciones y configuración").
- Runtimes aislados: `.venv` (app y pipeline liviano), `engines/transkun/.venv` (torch CUDA, 5,7 GB; sin GPU NVIDIA, `zapada-studio build-transkun-cpu` arma uno de torch CPU de 1,2 GB, ver docs/app.md), `engines/omr/.venv` (music21, beat tracking). Pesos en la carpeta de modelos (ver docs/formats.md, "Ubicaciones y configuración").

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
