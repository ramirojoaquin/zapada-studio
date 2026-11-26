#!/usr/bin/env bash
# Punto de entrada único de piano-lab. Uso: ./run.sh <comando> [args]
set -euo pipefail
TOOL_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
PY="$TOOL_DIR/.venv/bin/python"

usage() {
  cat <<'USAGE'
piano-lab: sacar piezas de piano desde videos

  fetch <url|archivo> <carpeta-obra> [--title T]  Baja el video, arma proxy all-intra y audio.wav
  app                                              Abre la app de escritorio (biblioteca, reproductor, piano roll)
  transcribe-audio <carpeta-obra>                  Audio a MIDI (Transkun, GPU)
  transcribe-video <carpeta-obra>                  Video de notas que caen a MIDI (OpenCV)
  fuse <carpeta-obra>                              Une video y audio en midi/fused.*
  analyze <carpeta-obra>                           Espectrograma CQT para la app
  pdf2midi <archivo.pdf> <carpeta-salida>          Partitura PDF a MusicXML y MIDI (OMR)
  score <carpeta-obra> [fuente]                    MIDI a MusicXML y PDF (borrador)
USAGE
}

cmd="${1:-}"; [ -n "$cmd" ] && shift || { usage; exit 1; }
case "$cmd" in
  fetch)            exec "$PY" -m piano_lab.fetch "$@" ;;
  app)              exec "$PY" -m piano_lab.app "$@" ;;
  transcribe-audio) exec "$TOOL_DIR/engines/transkun/run.sh" "$@" ;;
  transcribe-video) exec "$PY" -m piano_lab.video_notes "$@" ;;
  fuse)             exec "$PY" -m piano_lab.fuse "$@" ;;
  analyze)          exec "$PY" -m piano_lab.analyze "$@" ;;
  pdf2midi)         exec "$TOOL_DIR/engines/omr/run.sh" "$@" ;;
  score)            exec "$TOOL_DIR/engines/omr/score.sh" "$@" ;;
  -h|--help|help)   usage ;;
  *) echo "Comando desconocido: $cmd" >&2; usage; exit 1 ;;
esac
