#!/usr/bin/env bash
# pdf2midi: partitura PDF a MusicXML y MIDI con Audiveris. Uso: run.sh <archivo.pdf> <carpeta-salida>
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
source "$ENGINE_DIR/env.sh"
[ $# -eq 2 ] || { echo "Uso: run.sh <archivo.pdf> <carpeta-salida>" >&2; exit 1; }
exec "$ENGINE_DIR/.venv/bin/python" -m omr_tools.pdf2midi "$@"
