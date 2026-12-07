#!/usr/bin/env bash
# Instala el lanzador de Zapada Studio en el menú de aplicaciones (solo archivos en ~/.local/share).
set -euo pipefail
TOOL_DIR="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"

mkdir -p "$APPLICATIONS_DIR" "$ICONS_DIR"
install -m 644 "$TOOL_DIR/assets/zapada.svg" "$ICONS_DIR/zapada.svg"
rm -f "$APPLICATIONS_DIR/zapada.desktop"
cat > "$APPLICATIONS_DIR/zapada-studio.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Zapada Studio
Comment=Reproductor y transcripción de piano con piano roll
Exec=$TOOL_DIR/run.sh app
Icon=zapada
Terminal=false
Categories=AudioVideo;Audio;Music;
StartupWMClass=zapada
DESKTOP
command -v update-desktop-database >/dev/null && update-desktop-database "$APPLICATIONS_DIR" || true
echo "Instalado: $APPLICATIONS_DIR/zapada-studio.desktop"
