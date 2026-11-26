#!/usr/bin/env bash
# score: notes.json a borrador MusicXML y PDF. Uso: score.sh <carpeta-obra> [fuente]
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
source "$ENGINE_DIR/env.sh"
[ $# -ge 1 ] || { echo "Uso: score.sh <carpeta-obra> [fuente]" >&2; exit 1; }
exec "$ENGINE_DIR/.venv/bin/python" -m omr_tools.score_cli "$@"
