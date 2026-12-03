#!/usr/bin/env bash
# Separación de instrumentos y señales para detectar el modo. Los modelos viven en los entornos de
# <ruta local> (BS-Roformer-SW, karaoke, DrumSep) y <ruta local> (CLAP).
# Uso: run.sh separate-stems <carpeta-obra>
#      run.sh separate-vocals <carpeta-obra>
#      run.sh separate-drums <carpeta-obra>
#      run.sh separate-others <carpeta-obra>
#      run.sh clap <audio> <salida.json>
#      run.sh excerpt <audio> <inicio> <segundos> <salida.json>
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TOOL_DIR="$(cd "$ENGINE_DIR/../.." && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONWARNINGS=ignore
export HF_HOME="${HF_HOME:-<ruta local>"
export TORCH_HOME="${TORCH_HOME:-<ruta local>"
SEPARATION_PY="${ZAPADA_SEPARATION_PYTHON:-<ruta local>"
TAGGING_PY="${ZAPADA_TAGGING_PYTHON:-<ruta local>"

cmd="${1:-}"; [ -n "$cmd" ] && shift || { echo "Uso: run.sh <separate-stems|separate-vocals|separate-drums|separate-others|clap|excerpt> ..." >&2; exit 1; }
case "$cmd" in
  separate-stems)
    [ $# -eq 1 ] || { echo "Uso: separate-stems <carpeta-obra>" >&2; exit 1; }
    WORK_DIR="$(readlink -f "$1")"
    AUDIO="$WORK_DIR/Transcripcion/audio.wav"
    [ -f "$AUDIO" ] || { echo "No existe $AUDIO: corré primero ./run.sh fetch" >&2; exit 1; }
    exec "$SEPARATION_PY" "$ENGINE_DIR/separate.py" mix "$AUDIO" "$WORK_DIR/Transcripcion/stems" ;;
  separate-vocals|separate-drums)
    [ $# -eq 1 ] || { echo "Uso: $cmd <carpeta-obra>" >&2; exit 1; }
    WORK_DIR="$(readlink -f "$1")"
    STEMS="$WORK_DIR/Transcripcion/stems"
    [ -f "$STEMS/stems.json" ] || { echo "No existe $STEMS/stems.json: corré primero ./run.sh separate-stems" >&2; exit 1; }
    exec "$SEPARATION_PY" "$ENGINE_DIR/separate.py" "${cmd#separate-}" "$STEMS" ;;
  separate-others)
    [ $# -eq 1 ] || { echo "Uso: separate-others <carpeta-obra>" >&2; exit 1; }
    WORK_DIR="$(readlink -f "$1")"
    STEMS="$WORK_DIR/Transcripcion/stems"
    [ -f "$STEMS/stems.json" ] || { echo "No existe $STEMS/stems.json: corré primero ./run.sh separate-stems" >&2; exit 1; }
    exec "$SEPARATION_PY" "$ENGINE_DIR/separate.py" others "$STEMS" ;;
  clap)
    exec "$TAGGING_PY" "$ENGINE_DIR/clap_scores.py" "$@" ;;
  excerpt)
    exec "$SEPARATION_PY" "$ENGINE_DIR/separate.py" excerpt "$@" ;;
  *) echo "Comando desconocido: $cmd" >&2; exit 1 ;;
esac
