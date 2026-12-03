"""Pistas separadas de una obra (Transcripcion/stems/) y su manifiesto. Contrato en docs/formats.md.

Solo usa la biblioteca estándar para que lo importen todos los entornos (la raíz y los motores de separación).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from zapada.errors import CodedError

MANIFEST_VERSION = 1
STEM_FORMAT = "flac"
# Pistas que salen de BS-Roformer-SW sobre la mezcla completa.
STEMS_FROM_MIX = ("vocals", "drums", "bass", "guitar", "piano", "other")
# Pista de la que sale la curación de instrumentos (separate-others, Mega de 53 cabezas).
OTHERS_STEM = "other"
# Voz principal y coros, que salen de la pista de voz.
STEMS_FROM_VOCALS = ("lead_vocals", "backing_vocals")
# Voz principal: la letra (etapa lyrics) se transcribe de esta pista.
LEAD_VOCALS_STEM = "lead_vocals"
# Partes de la batería, que salen de la pista de batería.
STEMS_FROM_DRUMS = ("kick", "snare", "toms", "hi_hat", "ride", "crash")
ALL_STEMS = ("vocals", *STEMS_FROM_VOCALS, "drums", *STEMS_FROM_DRUMS, "bass", "guitar", "piano", "other")
# Pistas madre y sus hijas: el mezclador suena la madre mientras ninguna hija cambia, y las hijas cuando alguna sí.
STEM_CHILDREN = {"vocals": STEMS_FROM_VOCALS, "drums": STEMS_FROM_DRUMS}
PIANO_STEM = "piano"
# Nivel RMS (dBFS) por debajo del cual la pista de piano se considera vacía y no se transcribe. Medido en una canción de prueba
# (banda con piano, docs/app.md): el piano separado queda en -28 dBFS y la pista más baja con música continua en -43
# (coros de fondo); solo los platillos sueltos (ride, crash) bajan de -57 por tocar apenas unos golpes. -50 queda
# entre ambos: no descarta un piano tímido y sí lo que es solo residuo de la separación.
PIANO_STEM_SILENT_DBFS = -50.0
# Motivos por los que refine-stems salta un modelo (clave `skipped_models` del manifiesto).
SKIP_SILENT_VOCALS = "silent-vocals"
SKIP_SILENT_DRUMS = "silent-drums"
# Lo que se mide de una pista silenciosa del todo (la RMS de ceros).
SILENCE_DBFS = -120.0


@dataclass
class StemEntry:
    """Una pista del manifiesto: su archivo (relativo a la carpeta de pistas), el modelo que la separó y su nivel RMS."""

    name: str
    file: str
    model: str
    rms_dbfs: float


@dataclass
class StemsManifest:
    """Lo que dejó la separación: modelos usados, pistas con su nivel, frecuencia de muestreo, tiempos y versiones."""

    sample_rate: int
    stems: list[StemEntry] = field(default_factory=list)
    models: dict[str, str] = field(default_factory=dict)
    timings_seconds: dict[str, float] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)
    peak_vram_mb: float = 0.0
    # Marca de que la etapa refine-stems terminó (aunque no haya separado nada) y qué modelos saltó y por qué.
    is_refined_marked: bool = False
    skipped_models: dict[str, str] = field(default_factory=dict)

    def entry(self, name: str) -> StemEntry | None:
        return next((stem for stem in self.stems if stem.name == name), None)

    def is_refined(self) -> bool:
        """refine-stems ya corrió: lo dice la marca, o (obras anteriores a la etapa, cuya cadena única dejaba todo en el
        manifiesto) porque ya están las pistas de voces o de batería."""
        return self.is_refined_marked or any(self.entry(name) is not None
                                             for name in (*STEMS_FROM_VOCALS, *STEMS_FROM_DRUMS))

    def to_payload(self) -> dict:
        return {
            "version": MANIFEST_VERSION, "sample_rate": self.sample_rate, "format": STEM_FORMAT,
            "models": self.models, "timings_seconds": self.timings_seconds, "versions": self.versions,
            "peak_vram_mb": self.peak_vram_mb, "refined": self.is_refined_marked,
            "skipped_models": self.skipped_models,
            "stems": [{"name": stem.name, "file": stem.file, "model": stem.model, "rms_dbfs": stem.rms_dbfs}
                      for stem in self.stems],
        }


def write_manifest(path: Path, manifest: StemsManifest) -> None:
    """Escribe el manifiesto a un temporal y lo renombra: la presencia del archivo dice que la separación terminó."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest.to_payload(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_manifest(path: Path) -> StemsManifest:
    """Lee el manifiesto; lanza CodedError("stems-unreadable") si falta, no es JSON o tiene otra versión."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["version"] != MANIFEST_VERSION:
            raise CodedError("stems-unreadable", f"versión {payload['version']}", path=str(path))
        return StemsManifest(
            int(payload["sample_rate"]),
            [StemEntry(str(stem["name"]), str(stem["file"]), str(stem["model"]), float(stem["rms_dbfs"]))
             for stem in payload["stems"]],
            dict(payload.get("models", {})), {key: float(value) for key, value in payload.get("timings_seconds", {}).items()},
            dict(payload.get("versions", {})), float(payload.get("peak_vram_mb", 0.0)),
            bool(payload.get("refined", False)), dict(payload.get("skipped_models", {})))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CodedError("stems-unreadable", str(error), path=str(path)) from error


def read_manifest_or_none(path: Path) -> StemsManifest | None:
    """El manifiesto si existe y se puede leer; None si no hay separación (o el archivo está roto)."""
    if not path.is_file():
        return None
    try:
        return read_manifest(path)
    except CodedError:
        return None


def present_children(stem_names) -> dict[str, list[str]]:
    """Madres presentes y sus hijas presentes, en el orden de STEM_CHILDREN."""
    names = set(stem_names)
    return {parent: [child for child in children if child in names]
            for parent, children in STEM_CHILDREN.items() if parent in names}


def is_stem_audible(manifest: StemsManifest, name: str = PIANO_STEM, threshold_dbfs: float = PIANO_STEM_SILENT_DBFS) -> bool:
    """La pista existe en el manifiesto y su nivel RMS supera el umbral de silencio."""
    entry = manifest.entry(name)
    return entry is not None and entry.rms_dbfs > threshold_dbfs
