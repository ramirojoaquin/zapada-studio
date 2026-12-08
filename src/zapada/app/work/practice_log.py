"""Historial de práctica de una obra sin Qt: tiempo tocado por día, por loop y a qué velocidad, precisión del modo
espera, racha de días y ajustes del clic. Vive en `practice.json` de la carpeta de obra (docs/formats.md) y solo se
guarda en la máquina."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from zapada.audio.click import DEFAULT_CLICK_VOLUME_PERCENT, MAX_COUNT_IN_BARS, ClickSettings
from zapada.errors import CodedError

FORMAT_VERSION = 1
WEEK_DAYS = 7
MAX_CLICK_VOLUME_PERCENT = 100
LOOP_MATCH_SECONDS = 0.001


class PracticeLogError(CodedError):
    """practice.json no se pudo leer o escribir."""


@dataclass
class PracticeSettings:
    click: ClickSettings = field(default_factory=ClickSettings)
    tolerance_ms: int | None = None  # tolerancia del modo espera fuera de un loop guardado; None, la de por omisión


@dataclass
class PracticeEntry:
    """Un tramo de práctica: cuánto sonó, a qué velocidad, en qué loop y cómo salió el modo espera."""

    day: date
    seconds: float
    speed_percent: int
    loop: tuple[float, float] | None = None
    hits: int = 0
    wrong: int = 0
    chords_ok: int = 0
    chords_total: int = 0


@dataclass
class LoopSummary:
    loop: tuple[float, float] | None
    seconds: float
    best_speed_percent: int
    chord_accuracy: float | None


@dataclass
class PracticeData:
    settings: PracticeSettings = field(default_factory=PracticeSettings)
    entries: list[PracticeEntry] = field(default_factory=list)


def total_seconds(entries: list[PracticeEntry]) -> float:
    return sum(entry.seconds for entry in entries)


def week_seconds(entries: list[PracticeEntry], today: date) -> float:
    """Tiempo de los últimos 7 días, hoy incluido."""
    first_day = today - timedelta(days=WEEK_DAYS - 1)
    return sum(entry.seconds for entry in entries if first_day <= entry.day <= today)


def day_streak(entries: list[PracticeEntry], today: date) -> int:
    """Días seguidos con práctica hasta hoy; si hoy todavía no se practicó, cuenta desde ayer."""
    days = {entry.day for entry in entries if entry.seconds > 0}
    current = today if today in days else today - timedelta(days=1)
    streak = 0
    while current in days:
        streak += 1
        current -= timedelta(days=1)
    return streak


def summarize_loops(entries: list[PracticeEntry]) -> list[LoopSummary]:
    """Una fila por loop (los tramos sin loop van juntos al final): tiempo, la velocidad más alta y la precisión de
    acordes del modo espera."""
    groups: list[tuple[tuple[float, float] | None, list[PracticeEntry]]] = []
    for entry in entries:
        for loop, members in groups:
            if _is_same_loop(loop, entry.loop):
                members.append(entry)
                break
        else:
            groups.append((entry.loop, [entry]))
    summaries = []
    for loop, members in groups:
        chords_total = sum(member.chords_total for member in members)
        chords_ok = sum(member.chords_ok for member in members)
        summaries.append(LoopSummary(
            loop, total_seconds(members), max(member.speed_percent for member in members),
            None if chords_total == 0 else 100.0 * chords_ok / chords_total))
    summaries.sort(key=lambda summary: (summary.loop is None, summary.loop or (0.0, 0.0)))
    return summaries


def _is_same_loop(first: tuple[float, float] | None, second: tuple[float, float] | None) -> bool:
    if first is None or second is None:
        return first is second
    return abs(first[0] - second[0]) <= LOOP_MATCH_SECONDS and abs(first[1] - second[1]) <= LOOP_MATCH_SECONDS


def parse_practice_document(document: dict) -> PracticeData:
    if document.get("version") != FORMAT_VERSION:
        raise PracticeLogError("practice-version-unsupported", version=str(document.get("version")))
    raw_settings = document.get("settings", {})
    raw_click = raw_settings.get("click", {})
    click = ClickSettings(
        is_enabled=bool(raw_click.get("is_enabled", False)),
        volume_percent=min(MAX_CLICK_VOLUME_PERCENT,
                           max(0, int(raw_click.get("volume_percent", DEFAULT_CLICK_VOLUME_PERCENT)))),
        is_muted=bool(raw_click.get("is_muted", False)),
        count_in_bars=min(MAX_COUNT_IN_BARS, max(0, int(raw_click.get("count_in_bars", 0)))),
        bpm=float(raw_click["bpm"]) if raw_click.get("bpm") else None)
    tolerance = raw_settings.get("tolerance_ms")
    settings = PracticeSettings(click, int(tolerance) if tolerance is not None else None)
    entries = []
    for raw in document.get("entries", []):
        loop = raw.get("loop")
        entries.append(PracticeEntry(
            day=date.fromisoformat(str(raw["day"])), seconds=float(raw["seconds"]),
            speed_percent=int(raw["speed_percent"]),
            loop=(float(loop["start"]), float(loop["end"])) if loop else None,
            hits=int(raw.get("hits", 0)), wrong=int(raw.get("wrong", 0)),
            chords_ok=int(raw.get("chords_ok", 0)), chords_total=int(raw.get("chords_total", 0))))
    return PracticeData(settings, entries)


def build_practice_document(data: PracticeData) -> dict:
    click = data.settings.click
    return {
        "version": FORMAT_VERSION,
        "settings": {
            "click": {"is_enabled": click.is_enabled, "volume_percent": click.volume_percent,
                      "is_muted": click.is_muted, "count_in_bars": click.count_in_bars, "bpm": click.bpm},
            "tolerance_ms": data.settings.tolerance_ms,
        },
        "entries": [
            {"day": entry.day.isoformat(), "seconds": round(entry.seconds, 1), "speed_percent": entry.speed_percent,
             "loop": {"start": round(entry.loop[0], 3), "end": round(entry.loop[1], 3)} if entry.loop else None,
             "hits": entry.hits, "wrong": entry.wrong, "chords_ok": entry.chords_ok,
             "chords_total": entry.chords_total}
            for entry in data.entries
        ],
    }


def read_practice_file(path: Path) -> PracticeData:
    """Lee practice.json; un archivo que no existe es un historial vacío con los ajustes por omisión."""
    if not path.is_file():
        return PracticeData()
    try:
        return parse_practice_document(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise PracticeLogError("practice-unreadable", str(error), path=str(path)) from error


def write_practice_file(path: Path, data: PracticeData) -> None:
    """Escritura atómica: archivo temporal en la misma carpeta y rename."""
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(build_practice_document(data), ensure_ascii=False, indent=2),
                             encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise PracticeLogError("practice-unsaveable", str(error), path=str(path)) from error
