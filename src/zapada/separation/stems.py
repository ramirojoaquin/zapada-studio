"""Pistas separadas de una obra (Transcripcion/stems/) y su manifiesto. Contrato en docs/formats.md.

Solo usa la biblioteca estándar para que lo importen todos los entornos (la raíz y los motores de separación).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from zapada.errors import CodedError
from zapada.files import write_json_atomically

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
# RMS level (dBFS) below which a child track (lead vocals, a drum piece) counts as silent. The 6 SW tracks are not
# judged by a fixed level: the curation (curate-stems) keeps them or sends them to Discarded relative to the mix; only
# a work separated before that stage uses this level for them until it runs (stem_curation.is_stem_kept). The
# children are not curated; measured on a band song (docs/app.md) the quietest track with continuous music is at -43
# (backing vocals) and only loose cymbals (ride, crash) go below -57: -50 sits between them.
SILENT_STEM_DBFS = -50.0
# Pistas madre que se separan en sus hijas, cada una en su etapa (separate-vocals y separate-drums), y el modelo que
# las separa.
SPLIT_SOURCES = ("vocals", "drums")
SPLIT_MODEL_FILES = {"vocals": "bs_roformer_karaoke_frazer_becruily.ckpt", "drums": "MDX23C-DrumSep-aufr33-jarredou.ckpt"}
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
    # Marca vieja de que la etapa única refine-stems terminó (voz y batería); qué modelos se saltaron y por qué; y
    # qué pistas madre ya pasaron por su etapa de separación (separate-vocals: "vocals", separate-drums: "drums").
    is_refined_marked: bool = False
    skipped_models: dict[str, str] = field(default_factory=dict)
    split_sources: list[str] = field(default_factory=list)

    def entry(self, name: str) -> StemEntry | None:
        return next((stem for stem in self.stems if stem.name == name), None)

    def is_split(self, source: str) -> bool:
        """La pista madre `source` ("vocals" o "drums") ya pasó por su etapa, aunque no haya separado nada (estaba en
        silencio). Lo dice `split`, o en obras anteriores la marca de refine-stems (que hacía las dos juntas) o que ya
        están sus hijas (la cadena única de antes de esa etapa las dejaba en el manifiesto)."""
        return (self.is_refined_marked or source in self.split_sources
                or any(self.entry(child) is not None for child in STEM_CHILDREN[source]))

    def mark_split(self, source: str) -> None:
        if source not in self.split_sources:
            self.split_sources.append(source)

    def to_payload(self) -> dict:
        return {
            "version": MANIFEST_VERSION, "sample_rate": self.sample_rate, "format": STEM_FORMAT,
            "models": self.models, "timings_seconds": self.timings_seconds, "versions": self.versions,
            "peak_vram_mb": self.peak_vram_mb, "refined": self.is_refined_marked,
            "skipped_models": self.skipped_models, "split": self.split_sources,
            "stems": [{"name": stem.name, "file": stem.file, "model": stem.model, "rms_dbfs": stem.rms_dbfs}
                      for stem in self.stems],
        }


def write_manifest(path: Path, manifest: StemsManifest) -> None:
    """Escribe el manifiesto a un temporal y lo renombra: la presencia del archivo dice que la separación terminó."""
    write_json_atomically(path, manifest.to_payload())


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
            bool(payload.get("refined", False)), dict(payload.get("skipped_models", {})),
            [str(source) for source in payload.get("split", [])])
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


def is_child_stem_audible(manifest: StemsManifest, name: str) -> bool:
    """The child track (lead vocals, backing vocals or a drum piece) is in the manifest and its RMS level is above
    SILENT_STEM_DBFS."""
    entry = manifest.entry(name)
    return entry is not None and entry.rms_dbfs > SILENT_STEM_DBFS
