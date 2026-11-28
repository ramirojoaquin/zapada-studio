#!/usr/bin/env bash
# Instala eng.traineddata de tesseract-ocr/tessdata (Apache 2.0) en engines/omr/vendor/tessdata. Idempotente.
# Es el modelo completo (motor legacy incluido): el paquete del sistema solo trae el motor LSTM y Audiveris pide el legacy.
# Se baja en 4 rangos en paralelo y se verifica el sha256 antes de dejarlo en su lugar.
set -euo pipefail
ENGINE_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TARGET_DIR="$ENGINE_DIR/vendor/tessdata"
TARGET="$TARGET_DIR/eng.traineddata"
COMMIT="ced78752cc61322fb554c280d13360b35b8684e4"
URL="https://raw.githubusercontent.com/tesseract-ocr/tessdata/$COMMIT/eng.traineddata"
SIZE=23466654
SHA256="daa0c97d651c19fba3b25e81317cd697e9908c8208090c94c3905381c23fc047"
PARTS=4

if [ -f "$TARGET" ] && [ "$(sha256sum "$TARGET" | cut -d' ' -f1)" = "$SHA256" ]; then
  echo "tessdata ya instalado: $TARGET"
  exit 0
fi
mkdir -p "$TARGET_DIR"
WORK="$(mktemp -d "$TARGET_DIR/.download.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
CHUNK=$(( (SIZE + PARTS - 1) / PARTS ))
for index in $(seq 0 $((PARTS - 1))); do
  first=$((index * CHUNK))
  last=$(( first + CHUNK - 1 )); [ "$last" -ge "$SIZE" ] && last=$((SIZE - 1))
  curl --fail --silent --show-error --location --range "$first-$last" --output "$WORK/part$index" "$URL" &
done
wait
cat "$WORK"/part? > "$WORK/eng.traineddata"
ACTUAL="$(sha256sum "$WORK/eng.traineddata" | cut -d' ' -f1)"
[ "$ACTUAL" = "$SHA256" ] || { echo "sha256 distinto del esperado ($ACTUAL)" >&2; exit 1; }
mv "$WORK/eng.traineddata" "$TARGET"
echo "tessdata instalado: $TARGET"
