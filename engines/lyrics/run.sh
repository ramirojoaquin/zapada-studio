#!/usr/bin/env bash
# Letra de la voz principal con WhisperX large-v3. Uso: run.sh <carpeta-obra>
# Usa el entorno de whisper-ffmpeg (CUDA 12, WhisperX ya instalado y probado) sin modificarlo; ZAPADA_LYRICS_PYTHON
# lo cambia. Sin red: HF_HUB_OFFLINE solo usa modelos ya descargados en la caché. El modelo de alineación de cada idioma
# se baja una sola vez de su origen oficial, verificado por sha256, a ZAPADA_ALIGN_MODELS (zapada.lyrics.align_models).
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TOOL_DIR="$(cd "$ENGINE_DIR/../.." && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONWARNINGS=ignore
export HF_HOME="${HF_HOME:-<ruta local>"
export TORCH_HOME="${TORCH_HOME:-<ruta local>"
export HF_HUB_OFFLINE=1
LYRICS_PY="${ZAPADA_LYRICS_PYTHON:-<ruta local>"

[ $# -eq 1 ] || { echo "Uso: lyrics <carpeta-obra>" >&2; exit 1; }
WORK_DIR="$(readlink -f "$1")"
STEM="$WORK_DIR/Transcripcion/stems/lead_vocals.flac"
[ -f "$STEM" ] || { echo "No existe $STEM: corré primero ./run.sh separate-vocals" >&2; exit 1; }
exec "$LYRICS_PY" "$ENGINE_DIR/transcribe_lyrics.py" "$WORK_DIR"
