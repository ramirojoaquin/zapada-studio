#!/usr/bin/env bash
# Audio a MIDI con Transkun. Uso: run.sh <carpeta-obra> [audio|piano-stem]
# audio transcribe la mezcla (audio.wav); piano-stem, la pista de piano que dejó la separación (stems/piano.flac).
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TOOL_DIR="$(cd "$ENGINE_DIR/../.." && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONWARNINGS=ignore
export HF_HOME="${HF_HOME:-<ruta local>"
export TORCH_HOME="${TORCH_HOME:-<ruta local>"

[ $# -ge 1 ] && [ $# -le 2 ] || { echo "Uso: transcribe-audio <carpeta-obra> [audio|piano-stem]" >&2; exit 1; }
WORK_DIR="$(readlink -f "$1")"
SOURCE="${2:-audio}"
MIDI_DIR="$WORK_DIR/Transcripcion/midi"
case "$SOURCE" in
  audio)      AUDIO="$WORK_DIR/Transcripcion/audio.wav"; HINT="corré primero ./run.sh fetch" ;;
  piano-stem) AUDIO="$WORK_DIR/Transcripcion/stems/piano.flac"; HINT="corré primero ./run.sh separate-stems" ;;
  *) echo "Fuente desconocida: $SOURCE" >&2; exit 1 ;;
esac
[ -f "$AUDIO" ] || { echo "No existe $AUDIO: $HINT" >&2; exit 1; }
mkdir -p "$MIDI_DIR"

ROOT_PY="$TOOL_DIR/.venv/bin/python"
"$ENGINE_DIR/.venv/bin/python" "$ENGINE_DIR/transcribe_audio.py" "$AUDIO" "$MIDI_DIR/$SOURCE.notes.json.tmp" --source "$SOURCE"
mv "$MIDI_DIR/$SOURCE.notes.json.tmp" "$MIDI_DIR/$SOURCE.notes.json"
# El plan lo anunció transcribe_audio.py; este último paso lo informa bash con el emisor del protocolo.
"$ROOT_PY" -m piano_lab.progress start write-midi
if ! "$ROOT_PY" -m piano_lab.notes_io notes-to-midi "$MIDI_DIR/$SOURCE.notes.json" "$MIDI_DIR/$SOURCE.mid"; then
  "$ROOT_PY" -m piano_lab.progress fail write-midi write-midi-failed
  exit 1
fi
"$ROOT_PY" -m piano_lab.progress done write-midi
echo "Listo: $MIDI_DIR/$SOURCE.mid y $SOURCE.notes.json"
