"""Video de notas que caen a MIDI (OpenCV + ffmpeg). Contrato en docs/formats.md.

Cada barra es un rectangulo claro que cae a velocidad constante hacia el borde
superior del teclado. De cada cuadro se extraen los bordes horizontales de las
barras (borde inferior = la nota empieza al llegar a la linea, borde superior =
la nota termina). Cada borde observado a la altura y en el cuadro t da una
estimacion t + (linea - y) / velocidad del instante en que cruza la linea; con
decenas de cuadros por barra la mediana da precision de menos de un cuadro.
La tecla se decide por el ancho y el centro del borde, no por columnas fijas,
porque las barras blancas (41 px) tapan el centro de las teclas negras vecinas.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import subprocess
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from piano_lab.notes_io import apply_saved_hands, write_midi_file, write_notes_file, write_text_atomically
from piano_lab.progress import PlannedStep, ProgressReporter
from piano_lab.work import load_work

MIN_PITCH = 21
MAX_PITCH = 108
BLACK_PITCH_CLASSES = (1, 3, 6, 8, 10)

KEYBOARD_LINE_Y = 490
EDGE_MIN_Y = 6
EDGE_MAX_Y = 484
EDGE_STEP_THRESHOLD = 40
EDGE_MIN_CONTRAST = 60.0
EDGE_MIN_RUN_WIDTH = 10
EDGE_MAX_ROW_GAP = 1
EDGE_GROUP_TOLERANCE = 5
RUN_CLOSING_WIDTH = 5
SUPPORT_DEPTH = 5
SUPPORT_INSET = 2
SUPPORT_MIN_BRIGHTNESS = 100.0
SUPPORT_MIN_PIXEL = 60.0
SUPPORT_CONTRAST_RATIO = 0.6

BOTTOM_EDGE = 0
TOP_EDGE = 1

# Las barras tienen esquinas redondeadas: el borde horizontal recto es mas corto que la barra.
CORNER_INSET = 5.5
WHITE_EDGE_WIDTH = 41.0 - 2 * CORNER_INSET
BLACK_EDGE_WIDTH = 27.0 - 2 * CORNER_INSET
RUN_MATCH_TOLERANCE = 4.0
PARTIAL_MIN_WIDTH = 8
PARTIAL_AMBIGUITY_RATIO = 0.5

# Posicion de la tecla negra respecto al limite entre sus dos blancas, en anchos de tecla blanca.
BLACK_OFFSET_FRACTIONS = {1: -0.083, 3: 0.096, 6: -0.141, 8: -0.006, 10: 0.134}
DEFAULT_FIRST_WHITE_CENTER = 2.9
DEFAULT_WHITE_PITCH = 37.4

INITIAL_FALL_SPEED = 9.5
SPEED_MIN_OBSERVATIONS = 12
SPEED_MIN_SPAN_PIXELS = 150.0
CLUSTER_GAP_SECONDS = 0.04
MIN_CLUSTER_OBSERVATIONS = 4
MIN_NOTE_SECONDS = 0.02
FALLBACK_NOTE_SECONDS = 0.1
MAX_NOTE_SECONDS = 30.0
CHUNK_FRAMES = 450
FRAME_REPORT_INTERVAL = 25
PROGRESS_POLL_SECONDS = 0.25
GROUP = "transcribe-video"
PLAN = (PlannedStep("scan-frames", 20, GROUP), PlannedStep("build-notes", 2, GROUP),
        PlannedStep("write-notes", 1, GROUP))


@dataclass(frozen=True)
class KeyboardLayout:
    """Posicion horizontal de cada tecla en pixeles del cuadro."""

    first_white_center: float = DEFAULT_FIRST_WHITE_CENTER
    white_pitch: float = DEFAULT_WHITE_PITCH

    def key_extents(self) -> dict[int, tuple[float, float]]:
        extents: dict[int, tuple[float, float]] = {}
        white_index = -1
        for pitch in range(MIN_PITCH, MAX_PITCH + 1):
            pitch_class = pitch % 12
            if pitch_class in BLACK_PITCH_CLASSES:
                boundary = self.first_white_center + (white_index + 0.5) * self.white_pitch
                center = boundary + BLACK_OFFSET_FRACTIONS[pitch_class] * self.white_pitch
                half_width = BLACK_EDGE_WIDTH / 2
            else:
                white_index += 1
                center = self.first_white_center + white_index * self.white_pitch
                half_width = WHITE_EDGE_WIDTH / 2
            extents[pitch] = (center - half_width, center + half_width)
        return extents


@dataclass(frozen=True)
class EdgeObservations:
    """Bordes horizontales de barras observados en los cuadros (una fila por borde)."""

    frame: np.ndarray
    y: np.ndarray
    left: np.ndarray
    right: np.ndarray
    kind: np.ndarray

    @staticmethod
    def empty() -> "EdgeObservations":
        return EdgeObservations(*(np.zeros(0, dtype=np.float32) for _ in range(5)))

    @staticmethod
    def concatenate(parts: list["EdgeObservations"]) -> "EdgeObservations":
        if not parts:
            return EdgeObservations.empty()
        return EdgeObservations(*(np.concatenate([getattr(part, name) for part in parts])
                                  for name in ("frame", "y", "left", "right", "kind")))

    def __len__(self) -> int:
        return len(self.frame)


def find_run_bounds(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fila, inicio y fin (inclusive) de cada tramo de verdaderos por fila."""
    padded = np.zeros((mask.shape[0], mask.shape[1] + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    changes = np.diff(padded, axis=1)
    start_rows, start_cols = np.nonzero(changes == 1)
    _, end_cols = np.nonzero(changes == -1)
    return start_rows, start_cols, end_cols - 1


def group_edge_rows(rows: np.ndarray, lefts: np.ndarray, rights: np.ndarray,
                    weights: np.ndarray) -> list[tuple[float, float, float]]:
    """Une tramos de filas contiguas con el mismo ancho: devuelve (y subpixel, izquierda, derecha)."""
    groups: list[dict] = []
    order = np.argsort(rows, kind="stable")
    for index in order:
        row, left, right, weight = int(rows[index]), lefts[index], rights[index], weights[index]
        for group in groups:
            if row - group["last_row"] <= EDGE_MAX_ROW_GAP \
                    and abs(left - group["left"]) <= EDGE_GROUP_TOLERANCE \
                    and abs(right - group["right"]) <= EDGE_GROUP_TOLERANCE:
                group["rows"].append(row)
                group["weights"].append(weight)
                group["left"] = min(group["left"], left)
                group["right"] = max(group["right"], right)
                group["last_row"] = row
                break
        else:
            groups.append({"rows": [row], "weights": [weight], "left": left, "right": right, "last_row": row})
    edges = []
    for group in groups:
        total_weight = float(sum(group["weights"]))
        if total_weight < EDGE_MIN_CONTRAST:
            continue
        center = sum((row + 1.0) * weight for row, weight in zip(group["rows"], group["weights"])) / total_weight
        edges.append((center, float(group["left"]), float(group["right"])))
    return edges


def is_supported_by_bar(frame: np.ndarray, y: float, left: float, right: float, kind: int) -> bool:
    """Un borde real tiene una barra pareja y clara de un lado y oscuridad del otro; las chispas no."""
    boundary = int(round(y))
    column_slice = slice(int(left) + SUPPORT_INSET, int(right) + 1 - SUPPORT_INSET)
    above = frame[boundary - SUPPORT_DEPTH:boundary, column_slice]
    below = frame[boundary + 1:boundary + 1 + SUPPORT_DEPTH, column_slice]
    bar_side, dark_side = (above, below) if kind == BOTTOM_EDGE else (below, above)
    if bar_side.size == 0 or dark_side.size == 0:
        return False
    bar_level = float(bar_side.mean())
    return (bar_level >= SUPPORT_MIN_BRIGHTNESS and float(bar_side.min()) >= SUPPORT_MIN_PIXEL
            and float(dark_side.mean()) <= SUPPORT_CONTRAST_RATIO * bar_level)


def extract_edge_runs(frame: np.ndarray, closing_kernel: np.ndarray | None = None) -> list[tuple[float, float, float, int]]:
    """Bordes horizontales de barras en un cuadro gris: (y, izquierda, derecha, tipo)."""
    if closing_kernel is None:
        closing_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (RUN_CLOSING_WIDTH, 1))
    steps = frame[1:].astype(np.int16) - frame[:-1].astype(np.int16)
    found: list[tuple[float, float, float, int]] = []
    for kind, strength in ((BOTTOM_EDGE, -steps), (TOP_EDGE, steps)):
        strength = np.clip(strength, 0, None)
        mask = strength >= EDGE_STEP_THRESHOLD
        mask[:EDGE_MIN_Y] = False
        mask[EDGE_MAX_Y:] = False
        mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, closing_kernel).astype(bool)
        rows, lefts, rights = find_run_bounds(mask)
        wide = (rights - lefts + 1) >= EDGE_MIN_RUN_WIDTH
        rows, lefts, rights = rows[wide], lefts[wide], rights[wide]
        if len(rows) == 0:
            continue
        weights = np.array([strength[row, left:right + 1].mean() for row, left, right in zip(rows, lefts, rights)])
        for y, left, right in group_edge_rows(rows, lefts, rights, weights):
            if is_supported_by_bar(frame, y, left, right, kind):
                found.append((y, left, right, kind))
    return found


def scan_frames(frames, first_frame_index: int) -> EdgeObservations:
    closing_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (RUN_CLOSING_WIDTH, 1))
    columns: list[list[float]] = [[], [], [], [], []]
    for offset, frame in enumerate(frames):
        for y, left, right, kind in extract_edge_runs(frame, closing_kernel):
            for column, value in zip(columns, (first_frame_index + offset, y, left, right, kind)):
                column.append(value)
    return EdgeObservations(*(np.array(column, dtype=np.float32) for column in columns))


def read_strip_frames(video_path: Path, first_frame: int, frame_count: int, fps: float, width: int):
    """Genera cuadros grises de la franja superior (de y=0 a la linea del teclado) por tuberia de ffmpeg."""
    command = [
        "ffmpeg", "-v", "error", "-an", "-threads", "2",
        "-ss", f"{first_frame / fps:.6f}", "-i", str(video_path), "-frames:v", str(frame_count),
        "-vf", f"crop={width}:{KEYBOARD_LINE_Y}:0:0,format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    frame_bytes = width * KEYBOARD_LINE_Y
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=frame_bytes * 4) as process:
        while True:
            raw = process.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            yield np.frombuffer(raw, dtype=np.uint8).reshape(KEYBOARD_LINE_Y, width)
    if process.returncode not in (0, None):
        raise RuntimeError(f"ffmpeg fallo (codigo {process.returncode}) leyendo {video_path}")


_scanned_frames = None  # contador compartido con el proceso principal (multiprocessing.Value)


def init_scan_worker(counter) -> None:
    global _scanned_frames
    _scanned_frames = counter


def count_scanned_frames(frames):
    """Pasa los cuadros tal cual y suma al contador compartido cada FRAME_REPORT_INTERVAL ya procesados."""
    pending = 0
    for frame in frames:
        yield frame
        pending += 1
        if pending == FRAME_REPORT_INTERVAL:
            with _scanned_frames.get_lock():
                _scanned_frames.value += pending
            pending = 0
    with _scanned_frames.get_lock():
        _scanned_frames.value += pending


def scan_chunk(arguments: tuple[str, int, int, float, int]) -> EdgeObservations:
    video_path, first_frame, frame_count, fps, width = arguments
    cv2.setNumThreads(1)
    frames = read_strip_frames(Path(video_path), first_frame, frame_count, fps, width)
    return scan_frames(count_scanned_frames(frames), first_frame)


def scan_video(video_path: Path, first_frame: int, frame_count: int, fps: float, width: int,
               worker_count: int, on_frames=None) -> EdgeObservations:
    """Lee el video en tramos de CHUNK_FRAMES en paralelo; on_frames(cuadros hechos) unas cuatro veces por segundo.

    Cada proceso suma a un contador compartido mientras escanea, así el avance es por cuadro y no por tramo (con
    12 procesos y videos cortos todos los tramos terminan casi juntos al final)."""
    chunks = [
        (str(video_path), start, min(CHUNK_FRAMES, first_frame + frame_count - start), fps, width)
        for start in range(first_frame, first_frame + frame_count, CHUNK_FRAMES)
    ]
    results: list[EdgeObservations | None] = [None] * len(chunks)
    counter = multiprocessing.Value("q", 0)
    with ProcessPoolExecutor(max_workers=worker_count, initializer=init_scan_worker,
                             initargs=(counter,)) as executor:
        futures = {executor.submit(scan_chunk, chunk): index for index, chunk in enumerate(chunks)}
        pending = set(futures)
        while pending:
            finished, pending = wait(pending, timeout=PROGRESS_POLL_SECONDS, return_when=FIRST_COMPLETED)
            for future in finished:
                results[futures[future]] = future.result()
            if on_frames is not None:
                on_frames(min(counter.value, frame_count))
    return EdgeObservations.concatenate(results)


def calibrate_layout(observations: EdgeObservations) -> KeyboardLayout:
    """Ajusta posicion y paso de las teclas con los centros de bordes de una sola tecla."""
    widths = observations.right - observations.left + 1
    centers = (observations.left + observations.right) / 2
    is_white = np.abs(widths - WHITE_EDGE_WIDTH) <= 3
    is_black = np.abs(widths - BLACK_EDGE_WIDTH) <= 3

    white_centers = np.sort(centers[is_white])
    black_centers = np.sort(centers[is_black])

    def count_near(sorted_centers: np.ndarray, targets: np.ndarray) -> int:
        lower = np.searchsorted(sorted_centers, targets - 1.5, side="left")
        upper = np.searchsorted(sorted_centers, targets + 1.5, side="right")
        return int((upper - lower).sum())

    best_layout, best_score = KeyboardLayout(), -1
    for white_pitch in np.arange(DEFAULT_WHITE_PITCH - 0.8, DEFAULT_WHITE_PITCH + 0.81, 0.05):
        for first_center in np.arange(DEFAULT_FIRST_WHITE_CENTER - 8, DEFAULT_FIRST_WHITE_CENTER + 8.01, 0.5):
            layout = KeyboardLayout(float(first_center), float(white_pitch))
            extents = layout.key_extents()
            white_targets = np.array([(l + r) / 2 for pitch, (l, r) in extents.items() if pitch % 12 not in BLACK_PITCH_CLASSES])
            black_targets = np.array([(l + r) / 2 for pitch, (l, r) in extents.items() if pitch % 12 in BLACK_PITCH_CLASSES])
            score = count_near(white_centers, white_targets) + count_near(black_centers, black_targets)
            if score > best_score:
                best_layout, best_score = layout, score
    return best_layout


def locate_keys(layout: KeyboardLayout, left: float, right: float,
                resolve_ambiguity: bool = False) -> tuple[int, ...]:
    """Teclas cuyo conjunto de barras cubre exactamente el tramo [left, right]; vacio si no encaja.

    resolve_ambiguity elige la mejor tecla cuando un tramo angosto encaja con varias (ver
    _locate_partially_hidden_key); solo se usa en bordes superiores, donde un error no crea notas.
    """
    return _locate_keys_cached(layout, int(round(left)), int(round(right)), resolve_ambiguity)


@lru_cache(maxsize=65536)
def _locate_keys_cached(layout: KeyboardLayout, left: int, right: int, resolve_ambiguity: bool) -> tuple[int, ...]:
    candidates = [
        (pitch, key_left, key_right)
        for pitch, (key_left, key_right) in layout.key_extents().items()
        if key_left >= left - RUN_MATCH_TOLERANCE and key_right <= right + RUN_MATCH_TOLERANCE
    ]
    best: tuple[int, ...] = ()

    def extend(cursor: float, chosen: tuple[int, ...]) -> None:
        nonlocal best
        if best and len(chosen) >= len(best):
            return
        if cursor >= right - RUN_MATCH_TOLERANCE:
            best = chosen
            return
        for pitch, key_left, key_right in candidates:
            if key_left <= cursor + RUN_MATCH_TOLERANCE and key_right > cursor + 1 and pitch not in chosen:
                extend(key_right, chosen + (pitch,))

    starting = [c for c in candidates if abs(c[1] - left) <= RUN_MATCH_TOLERANCE]
    for pitch, _, key_right in starting:
        extend(key_right, (pitch,))
    if best or right - left + 1 < PARTIAL_MIN_WIDTH:
        return best
    return _locate_partially_hidden_key(layout, left, right, resolve_ambiguity)


def _locate_partially_hidden_key(layout: KeyboardLayout, left: int, right: int,
                                 resolve_ambiguity: bool) -> tuple[int, ...]:
    """Borde de una barra tapada por otra de color igual: coincide con un solo lado de la tecla.

    Si varias teclas encajan, gana la que deja menos ancho sin cubrir cuando es claramente
    la mejor (una barra negra de 13 px cerca de una blanca de 30 px es la negra); si no, se descarta.
    """
    options: list[tuple[float, float, int]] = []
    for pitch, (key_left, key_right) in layout.key_extents().items():
        if abs(right - key_right) <= RUN_MATCH_TOLERANCE and key_left < left - RUN_MATCH_TOLERANCE:
            options.append((abs(right - key_right), left - key_left, pitch))
        elif abs(left - key_left) <= RUN_MATCH_TOLERANCE and key_right > right + RUN_MATCH_TOLERANCE:
            options.append((abs(left - key_left), key_right - right, pitch))
    if len(options) == 1:
        return (options[0][2],)
    uncovered = sorted((missing, pitch) for _, missing, pitch in options)
    if resolve_ambiguity and len(uncovered) > 1 and uncovered[0][0] <= PARTIAL_AMBIGUITY_RATIO * uncovered[1][0]:
        return (uncovered[0][1],)
    return ()


def cluster_sorted_times(times: np.ndarray, gap_seconds: float) -> list[np.ndarray]:
    """Parte tiempos ordenados en grupos separados por mas de gap_seconds."""
    if len(times) == 0:
        return []
    breaks = np.nonzero(np.diff(times) > gap_seconds)[0] + 1
    return np.split(times, breaks)


@dataclass(frozen=True)
class KeyEdges:
    pitch: np.ndarray
    frame: np.ndarray
    y: np.ndarray
    kind: np.ndarray


def assign_keys(observations: EdgeObservations, layout: KeyboardLayout) -> KeyEdges:
    pitches, frames, ys, kinds = [], [], [], []
    for index in range(len(observations)):
        for pitch in locate_keys(layout, observations.left[index], observations.right[index],
                                 resolve_ambiguity=observations.kind[index] == TOP_EDGE):
            pitches.append(pitch)
            frames.append(observations.frame[index])
            ys.append(observations.y[index])
            kinds.append(observations.kind[index])
    return KeyEdges(np.array(pitches, dtype=np.int16), np.array(frames, dtype=np.float64),
                    np.array(ys, dtype=np.float64), np.array(kinds, dtype=np.int8))


def crossing_times(edges: KeyEdges, fps: float, fall_speed: float) -> np.ndarray:
    """Segundo en que cada borde observado cruza la linea del teclado."""
    return edges.frame / fps + (KEYBOARD_LINE_Y - edges.y) / (fall_speed * fps)


def estimate_fall_speed(edges: KeyEdges, fps: float) -> float:
    """Pixeles por cuadro: pendiente mediana de y contra cuadro en cada borde seguido varios cuadros."""
    slopes: list[float] = []
    crossings = crossing_times(edges, fps, INITIAL_FALL_SPEED)
    for pitch in np.unique(edges.pitch):
        for kind in (BOTTOM_EDGE, TOP_EDGE):
            selected = np.nonzero((edges.pitch == pitch) & (edges.kind == kind))[0]
            if len(selected) < SPEED_MIN_OBSERVATIONS:
                continue
            order = selected[np.argsort(crossings[selected])]
            breaks = np.nonzero(np.diff(crossings[order]) > 0.1)[0] + 1
            for group in np.split(order, breaks):
                if len(group) < SPEED_MIN_OBSERVATIONS or np.ptp(edges.y[group]) < SPEED_MIN_SPAN_PIXELS:
                    continue
                slope = np.polyfit(edges.frame[group], edges.y[group], 1)[0]
                slopes.append(float(slope))
    if not slopes:
        return INITIAL_FALL_SPEED
    return float(np.median(slopes))


def build_cluster_table(edges: KeyEdges, fps: float, fall_speed: float, kind: int) -> dict[int, list[float]]:
    """Por tecla, el instante mediano de cruce de cada barra (un valor por borde agrupado)."""
    times = crossing_times(edges, fps, fall_speed)
    table: dict[int, list[float]] = {}
    for pitch in np.unique(edges.pitch):
        selected = (edges.pitch == pitch) & (edges.kind == kind)
        values = np.sort(times[selected])
        medians = [
            float(np.median(group))
            for group in cluster_sorted_times(values, CLUSTER_GAP_SECONDS)
            if len(group) >= MIN_CLUSTER_OBSERVATIONS
        ]
        if medians:
            table[int(pitch)] = medians
    return table


def pair_onsets_and_offsets(starts: dict[int, list[float]], ends: dict[int, list[float]],
                            duration: float) -> list[dict]:
    """Une cada inicio con el primer fin posterior antes del siguiente inicio."""
    notes: list[dict] = []
    for pitch, pitch_starts in starts.items():
        pitch_ends = ends.get(pitch, [])
        for index, start in enumerate(pitch_starts):
            next_start = pitch_starts[index + 1] if index + 1 < len(pitch_starts) else float("inf")
            end = next((value for value in pitch_ends if start + MIN_NOTE_SECONDS <= value < min(next_start, start + MAX_NOTE_SECONDS)), None)
            if end is None:
                end = min(start + FALLBACK_NOTE_SECONDS, next_start - 0.005, duration)
            if end <= start:
                continue
            notes.append({"pitch": pitch, "start": start, "end": end, "velocity": None, "hand": None})
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def build_notes(observations: EdgeObservations, fps: float, duration: float,
                layout: KeyboardLayout | None = None) -> tuple[list[dict], dict]:
    """De los bordes observados a notas; devuelve tambien los parametros calibrados."""
    layout = layout or calibrate_layout(observations)
    edges = assign_keys(observations, layout)
    fall_speed = estimate_fall_speed(edges, fps)
    starts = build_cluster_table(edges, fps, fall_speed, BOTTOM_EDGE)
    ends = build_cluster_table(edges, fps, fall_speed, TOP_EDGE)
    notes = pair_onsets_and_offsets(starts, ends, duration)
    return notes, {"layout": layout, "fall_speed": fall_speed}


def build_keyboard_calibration(layout: KeyboardLayout, frame_width: int, frame_height: int) -> dict:
    """Objeto `keyboard` de video.notes.json: el teclado calibrado, todo en pixeles del video fuente."""
    return {
        "frame_width": frame_width,
        "frame_height": frame_height,
        "line_y": KEYBOARD_LINE_Y,
        "first_white_pitch": MIN_PITCH,
        "first_white_center_x": round(layout.first_white_center, 3),
        "white_key_step": round(layout.white_pitch, 4),
    }


def attach_keyboard_calibration(notes_path: Path, keyboard: dict) -> None:
    """Agrega `keyboard` al notes.json ya escrito, entre `source` y `notes`, sin tocar las notas."""
    payload = json.loads(notes_path.read_text(encoding="utf-8"))
    ordered = {key: value for key, value in payload.items() if key in ("version", "source")}
    ordered["keyboard"] = keyboard
    ordered.update({key: value for key, value in payload.items() if key not in ordered})
    write_text_atomically(notes_path, json.dumps(ordered, ensure_ascii=False, indent=1))


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Video de notas que caen a midi/video.mid y video.notes.json")
    parser.add_argument("work_dir", type=Path, help="carpeta de la obra")
    parser.add_argument("--start", type=float, default=0.0, help="segundo inicial (para pruebas)")
    parser.add_argument("--seconds", type=float, default=0.0, help="segundos a leer, 0 = todo el video")
    parser.add_argument("--workers", type=int, default=12, help="procesos paralelos de lectura y deteccion")
    parser.add_argument("--output-dir", type=Path, help="carpeta de salida distinta de midi/ (para pruebas)")
    options = parser.parse_args(arguments)

    paths, work = load_work(options.work_dir)
    video_path = paths.root / work["original"]
    fps, width, duration = float(work["fps"]), int(work["width"]), float(work["duration"])
    first_frame = int(round(options.start * fps))
    last_frame = int(duration * fps) if options.seconds <= 0 else first_frame + int(options.seconds * fps)
    frame_count = last_frame - first_frame

    reporter = ProgressReporter()
    reporter.plan(PLAN)
    started = time.perf_counter()
    with reporter.step("scan-frames"):
        reporter.update("scan-frames", 0, frame_count, "frames")
        observations = scan_video(video_path, first_frame, frame_count, fps, width, options.workers,
                                  lambda scanned: reporter.update("scan-frames", scanned, frame_count, "frames"))
    scan_seconds = time.perf_counter() - started

    started = time.perf_counter()
    with reporter.step("build-notes"):
        notes, calibration = build_notes(observations, fps, duration)
    build_seconds = time.perf_counter() - started

    output_dir = options.output_dir or paths.midi_dir
    layout = calibration["layout"]
    with reporter.step("write-notes"):
        write_notes_file(output_dir / "video.notes.json", "video", notes, [])
        write_midi_file(output_dir / "video.mid", apply_saved_hands(output_dir / "video.notes.json", notes), [])
        attach_keyboard_calibration(
            output_dir / "video.notes.json", build_keyboard_calibration(layout, width, int(work["height"]))
        )
    print(
        f"Video: {frame_count} cuadros en {scan_seconds:.1f} s ({frame_count / scan_seconds:.0f} cuadros/s, "
        f"{options.workers} procesos), {len(observations)} bordes, calibracion y notas {build_seconds:.1f} s; "
        f"teclado: primera blanca {layout.first_white_center:.1f} px, paso {layout.white_pitch:.2f} px; "
        f"velocidad de caida {calibration['fall_speed']:.3f} px/cuadro; {len(notes)} notas",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
