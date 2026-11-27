#!/usr/bin/env bash
# Extrae los textos de la interfaz (inglés) a la traducción al español y la compila a .qm.
# Uso: scripts/update-translations.sh  (después de editar textos, completar las traducciones nuevas en el .ts)
# keyboard.py y falling_roll.py usan su propia tr(): sus textos se extraen de i18n/visualization_strings.py.
set -euo pipefail
cd "$(dirname "$0")/.."
app="src/piano_lab/app"
ts="$app/i18n/piano_lab_es.ts"
sources=$(ls "$app"/*.py | grep -v -e '/keyboard.py$' -e '/falling_roll.py$')
uv run pyside6-lupdate -no-obsolete -target-language es_ES $sources "$app/i18n/visualization_strings.py" -ts "$ts"
uv run pyside6-lrelease "$ts" -qm "${ts%.ts}.qm"
