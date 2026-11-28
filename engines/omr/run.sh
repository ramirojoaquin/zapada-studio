#!/usr/bin/env bash
# import-score: partitura (PDF, imagen o notación digital) a MusicXML, MIDI, notes.json y PDF. Uso: run.sh <archivo> <carpeta-salida>
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
source "$ENGINE_DIR/env.sh"
[ $# -ge 2 ] || { echo "Uso: run.sh <archivo> <carpeta-salida> [--work-folder]" >&2; exit 1; }
exec "$ENGINE_DIR/.venv/bin/python" -m omr_tools.import_score "$@"
