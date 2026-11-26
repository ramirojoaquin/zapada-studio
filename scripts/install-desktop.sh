#!/usr/bin/env bash
# Instala el lanzador de piano-lab en el menú de aplicaciones (solo archivos en ~/.local/share).
set -euo pipefail
TOOL_DIR="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"

mkdir -p "$APPLICATIONS_DIR" "$ICONS_DIR"
install -m 644 "$TOOL_DIR/assets/piano-lab.svg" "$ICONS_DIR/piano-lab.svg"
cat > "$APPLICATIONS_DIR/piano-lab.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=piano-lab
Comment=Reproductor y transcripción de piano con piano roll
Exec=$TOOL_DIR/run.sh app
Icon=piano-lab
Terminal=false
Categories=AudioVideo;Audio;Music;
StartupWMClass=piano-lab
DESKTOP
command -v update-desktop-database >/dev/null && update-desktop-database "$APPLICATIONS_DIR" || true
echo "Instalado: $APPLICATIONS_DIR/piano-lab.desktop"
