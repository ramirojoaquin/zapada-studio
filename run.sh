#!/usr/bin/env bash
# Punto de entrada único de zapada. Uso: ./run.sh <comando> [args]
set -euo pipefail
TOOL_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
export PYTHONPATH="$TOOL_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
PY="$TOOL_DIR/.venv/bin/python"
# Todo motor de PyTorch en la GPU reserva memoria en segmentos expandibles: menos fragmentación y menos fallos por falta
# de memoria al compartir la placa (lo que sugiere el propio error de torch). Un valor del entorno gana.
export PYTORCH_CUDA_ALLOC_CONF="${PYTORCH_CUDA_ALLOC_CONF:-expandable_segments:True}"

usage() {
  cat <<'USAGE'
zapada: sacar piezas de piano desde videos

  fetch <url|archivo> <carpeta-obra> [--title T]  Baja el video, arma proxy all-intra y audio.wav
  app                                              Abre la app de escritorio (biblioteca, reproductor, piano roll)
  transcribe-audio <carpeta-obra>                  Audio a MIDI (Transkun, GPU)
  transcribe-piano-stem <carpeta-obra>             Transkun sobre la pista de piano separada (GPU)
  detect-mode <carpeta-obra>                       Detecta el modo (piano solo, banda u orquesta) y lo guarda en obra.json
  separate-stems <carpeta-obra>                    Separa los instrumentos en Transcripcion/stems (GPU)
  separate-vocals <carpeta-obra>                   Separa la voz en voz principal y coros (GPU)
  separate-drums <carpeta-obra>                    Separa la batería en sus 6 piezas (GPU)
  lyrics <carpeta-obra>                            Letra de la voz principal con Whisper (GPU): versos, palabras y sílabas
  separate-others <carpeta-obra>                   Mega de 53 cabezas sobre "otros" y curación (GPU)
  analyze <carpeta-obra>                           Espectrograma CQT para la app
  import-score <archivo> <carpeta-salida>           Partitura (PDF, imagen o notación digital) a MusicXML y MIDI
  set-tempo <carpeta-obra> <negras-por-minuto>     Cambia el tempo de una obra de partitura y vuelve a renderizar su audio
  score <carpeta-obra> [fuente]                    MIDI a MusicXML y PDF (borrador)
  mix-proxy <carpeta-obra> --output <archivo> ...  Renderiza la mezcla de pistas actual a un proxy (Optimizar)
  transcribe-track <carpeta-obra> --track <pista> --instrument <id> [--engine <motor>]  Notas de una pista separada según su instrumento
  transcribe-tracks <carpeta-obra> [--redo]        Notas de todas las pistas separadas, después de toda la separación
  export-video <carpeta-obra> --output <archivo.mp4> ...  Video MP4 de los visores con la mezcla actual (docs/formats.md)
  render-parts <carpeta-obra> [--part <pista>]     Audio MIDI de cada parte con el sonido de su instrumento (caché en midi/renders)
USAGE
}

cmd="${1:-}"; [ -n "$cmd" ] && shift || { usage; exit 1; }
case "$cmd" in
  fetch)            exec "$PY" -m zapada.fetch "$@" ;;
  app)              exec "$PY" -m zapada.app "$@" ;;
  transcribe-audio) exec "$TOOL_DIR/engines/transkun/run.sh" "$@" ;;
  transcribe-piano-stem) exec "$TOOL_DIR/engines/transkun/run.sh" "$1" piano-stem ;;
  detect-mode)      exec "$PY" -m zapada.detect_mode "$@" ;;
  separate-stems)   exec "$TOOL_DIR/engines/separation/run.sh" separate-stems "$@" ;;
  separate-vocals)  exec "$TOOL_DIR/engines/separation/run.sh" separate-vocals "$@" ;;
  separate-drums)   exec "$TOOL_DIR/engines/separation/run.sh" separate-drums "$@" ;;
  lyrics)           exec "$TOOL_DIR/engines/lyrics/run.sh" "$@" ;;
  separate-others)  exec "$TOOL_DIR/engines/separation/run.sh" separate-others "$@" ;;
  analyze)          exec "$PY" -m zapada.analyze "$@" ;;
  import-score)     exec "$TOOL_DIR/engines/omr/run.sh" "$@" ;;
  set-tempo)        exec "$PY" -m zapada.set_tempo "$@" ;;
  score)            exec "$TOOL_DIR/engines/omr/score.sh" "$@" ;;
  mix-proxy)        exec "$PY" -m zapada.mix_proxy "$@" ;;
  transcribe-track) exec "$PY" -m zapada.track_transcription "$@" ;;
  transcribe-tracks) exec "$PY" -m zapada.tracks_transcription "$@" ;;
  export-video)     exec "$PY" -m zapada.video_export "$@" ;;
  render-parts)     exec "$PY" -m zapada.part_audio "$@" ;;
  -h|--help|help)   usage ;;
  *) echo "Comando desconocido: $cmd" >&2; usage; exit 1 ;;
esac
