"""Tabla única de atajos de teclado: la usan los menús, el diálogo de ayuda y la prueba contra docs/app.md."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ShortcutSpec:
    action_id: str
    menu: str
    label: str
    keys: tuple[str, ...]


SHORTCUTS: tuple[ShortcutSpec, ...] = (
    ShortcutSpec("play_pause", "Reproducción", "Reproducir / pausar", ("Space",)),
    ShortcutSpec("seek_back_5", "Reproducción", "Retroceder 5 s", ("Left",)),
    ShortcutSpec("seek_forward_5", "Reproducción", "Adelantar 5 s", ("Right",)),
    ShortcutSpec("seek_back_1", "Reproducción", "Retroceder 1 s", ("Shift+Left",)),
    ShortcutSpec("seek_forward_1", "Reproducción", "Adelantar 1 s", ("Shift+Right",)),
    ShortcutSpec("seek_back_30", "Reproducción", "Retroceder 30 s", ("Ctrl+Left",)),
    ShortcutSpec("seek_forward_30", "Reproducción", "Adelantar 30 s", ("Ctrl+Right",)),
    ShortcutSpec("frame_back", "Reproducción", "Cuadro anterior", (",",)),
    ShortcutSpec("frame_forward", "Reproducción", "Cuadro siguiente", (".",)),
    ShortcutSpec("speed_down", "Reproducción", "Velocidad menos 5 %", ("[",)),
    ShortcutSpec("speed_up", "Reproducción", "Velocidad más 5 %", ("]",)),
    ShortcutSpec("speed_reset", "Reproducción", "Velocidad 100 %", ("\\",)),
    ShortcutSpec("transpose_up", "Reproducción", "Transponer un semitono arriba", ("Up",)),
    ShortcutSpec("transpose_down", "Reproducción", "Transponer un semitono abajo", ("Down",)),
    ShortcutSpec("transpose_reset", "Reproducción", "Quitar la transposición", ("Ctrl+0",)),
    ShortcutSpec("go_start", "Reproducción", "Ir al inicio", ("Home",)),
    ShortcutSpec("go_end", "Reproducción", "Ir al final", ("End",)),
    ShortcutSpec("add_marker", "Marcadores y loops", "Agregar marcador aquí", ("M",)),
    ShortcutSpec("add_marker_named", "Marcadores y loops", "Agregar marcador con nombre", ("Shift+M",)),
    ShortcutSpec("previous_marker", "Marcadores y loops", "Marcador anterior", ("PgUp",)),
    ShortcutSpec("next_marker", "Marcadores y loops", "Marcador siguiente", ("PgDown",)),
    ShortcutSpec("cycle_loop", "Marcadores y loops", "Loop: marcar A, marcar B, borrar", ("L",)),
    ShortcutSpec("save_loop", "Marcadores y loops", "Guardar el loop actual con nombre", ("Shift+L",)),
    ShortcutSpec("clear_loop", "Marcadores y loops", "Borrar el loop actual", ("Ctrl+L",)),
    ShortcutSpec("add_downbeat", "Marcadores y loops", "Marcar el primer tiempo de un compás", ("B",)),
    ShortcutSpec("undo_downbeat", "Marcadores y loops", "Deshacer el último compás marcado", ("Shift+B",)),
    ShortcutSpec("clear_downbeats", "Marcadores y loops", "Borrar todos los compases marcados", ("Ctrl+Shift+B",)),
    ShortcutSpec("toggle_practice", "Marcadores y loops", "Iniciar o detener la práctica progresiva", ("P",)),
    ShortcutSpec("cycle_listening", "Vista", "Escuchar: original, transcripción, ambos", ("A",)),
    ShortcutSpec("cycle_source", "Vista", "Siguiente fuente de notas", ("F",)),
    ShortcutSpec("toggle_compare", "Vista", "Modo comparar dos fuentes", ("C",)),
    ShortcutSpec("toggle_spectrogram", "Vista", "Mostrar u ocultar el espectrograma", ("S",)),
    ShortcutSpec("zoom_in", "Vista", "Acercar el piano roll", ("+", "=")),
    ShortcutSpec("zoom_out", "Vista", "Alejar el piano roll", ("-",)),
    ShortcutSpec("toggle_jobs", "Vista", "Mostrar u ocultar los trabajos", ("Ctrl+J",)),
    ShortcutSpec("reload_sources", "Obra", "Recargar fuentes de notas", ("F5",)),
    ShortcutSpec("show_library", "Obra", "Volver a la biblioteca", ("Ctrl+B",)),
    ShortcutSpec("show_help", "Ayuda", "Atajos de teclado", ("F1",)),
    ShortcutSpec("quit", "Ayuda", "Salir", ("Ctrl+Q",)),
)


def display_keys(spec: ShortcutSpec) -> str:
    return " o ".join(spec.keys)
