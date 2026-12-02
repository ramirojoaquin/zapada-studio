"""Estado del mezclador de una obra (clave `mix` de obra.json): volúmenes, M, S, familias expandidas, Yo toco y su
modo y nivel de guía. Contrato en docs/formats.md. Sin Qt.

Un valor fuera de rango o un modo desconocido es un error explícito: no se corrige en silencio."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum

from zapada.errors import CodedError
from zapada.work import WorkPaths

MIX_VERSION = 1
MODE_SILENCED = "silenced"
MODE_GUIDE = "guide"
MODES = (MODE_SILENCED, MODE_GUIDE)
DEFAULT_GUIDE_PERCENT = 20
MIN_GUIDE_PERCENT = 5
MAX_GUIDE_PERCENT = 50


class MixPreset(StrEnum):
    """Atajos del mezclador (decisión 1 del plan): Todo vuelve al original y apaga Yo toco, Sin mi parte prende Yo
    toco con la parte Silenciada, Solo mi parte deja sonar solo la parte sin prender el switch."""

    ALL = "all"
    WITHOUT_MY_PART = "without_my_part"
    ONLY_MY_PART = "only_my_part"


class PartMode(StrEnum):
    """Cómo suena la parte del músico con Yo toco prendido: Silenciada o Guía (a `guide_percent`)."""

    MUTED = MODE_SILENCED
    GUIDE = MODE_GUIDE


@dataclass
class TrackSettings:
    volume_percent: int = 100
    is_muted: bool = False
    is_soloed: bool = False


@dataclass
class YourPart:
    """Yo toco: la pista del músico, cómo suena (Silenciada o Guía) y el nivel de la guía. `instrument` es el
    instrumento del catálogo que eligió si no tiene pista propia (un saxo suena dentro de `other`); None si eligió
    la pista misma."""

    track: str | None = None
    mode: str = MODE_SILENCED
    guide_percent: int = DEFAULT_GUIDE_PERCENT
    instrument: str | None = None


@dataclass
class MixState:
    tracks: dict[str, TrackSettings] = field(default_factory=dict)
    expanded: list[str] = field(default_factory=list)
    your_part: YourPart = field(default_factory=YourPart)
    is_your_part_enabled: bool = False

    def to_payload(self) -> dict:
        return {
            "version": MIX_VERSION,
            "tracks": {name: {"volume": settings.volume_percent, "muted": settings.is_muted, "soloed": settings.is_soloed}
                       for name, settings in self.tracks.items()},
            "expanded": list(self.expanded),
            "your_part": {"enabled": self.is_your_part_enabled, "track": self.your_part.track,
                          "mode": self.your_part.mode, "guide_percent": self.your_part.guide_percent,
                          "instrument": self.your_part.instrument},
        }


def _checked_percent(value: object, low: int, high: int, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} fuera de {low} a {high}")
    return value


def read_mix_state(document: dict) -> MixState:
    """El estado guardado en obra.json; sin la clave `mix` (obras anteriores) vale el estado por omisión."""
    raw = document.get("mix")
    if raw is None:
        return MixState()
    if not isinstance(raw, dict) or raw.get("version") != MIX_VERSION:
        raise CodedError("mix-state-invalid", "versión o forma del bloque mix")
    tracks = {}
    for name, value in dict(raw.get("tracks", {})).items():
        tracks[str(name)] = TrackSettings(
            volume_percent=_checked_percent(value.get("volume", 100), 0, 100, f"tracks.{name}.volume"),
            is_muted=bool(value.get("muted", False)), is_soloed=bool(value.get("soloed", False)))
    part = raw.get("your_part", {})
    mode = part.get("mode", MODE_SILENCED)
    if mode not in MODES:
        raise CodedError("mix-state-invalid", f"modo de Yo toco desconocido: {mode!r}")
    instrument = part.get("instrument")
    if instrument is not None and not isinstance(instrument, str):
        raise CodedError("mix-state-invalid", f"instrumento de Yo toco: {instrument!r}")
    your_part = YourPart(track=part.get("track"), mode=mode,
                         guide_percent=_checked_percent(part.get("guide_percent", DEFAULT_GUIDE_PERCENT),
                                                        MIN_GUIDE_PERCENT, MAX_GUIDE_PERCENT, "your_part.guide_percent"),
                         instrument=instrument)
    return MixState(tracks=tracks, expanded=[str(name) for name in raw.get("expanded", [])], your_part=your_part,
                    is_your_part_enabled=bool(part.get("enabled", False)))


def save_mix_state(paths: WorkPaths, state: MixState) -> None:
    """Escribe la clave `mix` en obra.json (a un temporal que se renombra); conserva el resto del documento."""
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mix"] = state.to_payload()
    temporary = paths.work_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(paths.work_file)


def load_mix_state(paths: WorkPaths) -> MixState:
    if not paths.work_file.is_file():
        return MixState()
    return read_mix_state(json.loads(paths.work_file.read_text(encoding="utf-8")))
