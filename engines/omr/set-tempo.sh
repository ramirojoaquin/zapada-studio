#!/usr/bin/env bash
# set-tempo: reescribe el MIDI y notes.json de una obra de partitura a otro tempo. Uso: set-tempo.sh <carpeta-obra> <negras-por-minuto>
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
source "$ENGINE_DIR/env.sh"
[ $# -eq 2 ] || { echo "Uso: set-tempo.sh <carpeta-obra> <negras-por-minuto>" >&2; exit 1; }
exec "$ENGINE_DIR/.venv/bin/python" -m omr_tools.set_tempo "$@"
