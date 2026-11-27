#!/usr/bin/env bash
# Audio a MIDI con Transkun. Uso: run.sh <carpeta-obra>
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TOOL_DIR="$(cd "$ENGINE_DIR/../.." && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONWARNINGS=ignore
export HF_HOME="${HF_HOME:-<ruta local>"
export TORCH_HOME="${TORCH_HOME:-<ruta local>"

[ $# -eq 1 ] || { echo "Uso: transcribe-audio <carpeta-obra>" >&2; exit 1; }
WORK_DIR="$(readlink -f "$1")"
AUDIO="$WORK_DIR/Transcripcion/audio.wav"
MIDI_DIR="$WORK_DIR/Transcripcion/midi"
[ -f "$AUDIO" ] || { echo "No existe $AUDIO: corré primero ./run.sh fetch" >&2; exit 1; }
mkdir -p "$MIDI_DIR"

ROOT_PY="$TOOL_DIR/.venv/bin/python"
"$ENGINE_DIR/.venv/bin/python" "$ENGINE_DIR/transcribe_audio.py" "$AUDIO" "$MIDI_DIR/audio.notes.json.tmp"
mv "$MIDI_DIR/audio.notes.json.tmp" "$MIDI_DIR/audio.notes.json"
# El plan lo anunció transcribe_audio.py; este último paso lo informa bash con el emisor del protocolo.
"$ROOT_PY" -m piano_lab.progress start write-midi
if ! "$ROOT_PY" -m piano_lab.notes_io notes-to-midi "$MIDI_DIR/audio.notes.json" "$MIDI_DIR/audio.mid"; then
  "$ROOT_PY" -m piano_lab.progress fail write-midi "notes_io no pudo escribir audio.mid"
  exit 1
fi
"$ROOT_PY" -m piano_lab.progress done write-midi
echo "Listo: $MIDI_DIR/audio.mid y audio.notes.json"
