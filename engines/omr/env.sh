# Entorno común de run.sh y score.sh: todo lo que escriben Audiveris, la JVM, Qt y MuseScore queda dentro del motor.
ENGINE_DIR="${ENGINE_DIR:?definir ENGINE_DIR antes de cargar env.sh}"
STATE_DIR="$ENGINE_DIR/state"
mkdir -p "$STATE_DIR"/{config,data,cache,prefs,javacpp}
PIANO_LAB_SRC_DIR="$(cd "$ENGINE_DIR/../.." && pwd)/src"  # paquete piano_lab (hands.py) del repo principal
export PYTHONPATH="$ENGINE_DIR:$PIANO_LAB_SRC_DIR${PYTHONPATH:+:$PYTHONPATH}"
export XDG_CONFIG_HOME="$STATE_DIR/config"
export XDG_DATA_HOME="$STATE_DIR/data"
export XDG_CACHE_HOME="$STATE_DIR/cache"
export JAVA_TOOL_OPTIONS="-Djava.util.prefs.userRoot=$STATE_DIR/prefs -Dorg.bytedeco.javacpp.cachedir=$STATE_DIR/javacpp"
# Audiveris pide el motor legacy de Tesseract: el eng.traineddata completo va en vendor/tessdata (install-tessdata.sh);
# si falta se usa el del sistema, que solo trae LSTM y deja a Audiveris sin leer texto
if [ -f "$ENGINE_DIR/vendor/tessdata/eng.traineddata" ]; then
  export TESSDATA_PREFIX="${TESSDATA_PREFIX:-$ENGINE_DIR/vendor/tessdata}"
else
  export TESSDATA_PREFIX="${TESSDATA_PREFIX:-/usr/share/tesseract-ocr/5/tessdata}"
fi
export QT_QPA_PLATFORM=offscreen
export TORCH_HOME=<ruta local>
# Qt (MuseScore) crea ~/Documents si no encuentra user-dirs.dirs: se lo damos apuntando adentro del motor
mkdir -p "$STATE_DIR/documents" "$STATE_DIR/config"
cat > "$XDG_CONFIG_HOME/user-dirs.dirs" <<DIRS
XDG_DOCUMENTS_DIR="$STATE_DIR/documents"
XDG_DOWNLOAD_DIR="$STATE_DIR/documents"
XDG_DESKTOP_DIR="$STATE_DIR/documents"
DIRS
