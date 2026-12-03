"""Rutas y lectura de una carpeta de obra. Contrato en docs/formats.md."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError

PROXY_ROOT = Path("<carpeta de proxies>")
WORK_FILE_NAME = "obra.json"


def mix_proxy_path(work_id: str, key: str) -> Path:
    """Proxy de Optimizar de una obra para una configuración del mezclador (clave de zapada.mix_proxy.proxy_key)."""
    return PROXY_ROOT / f"{work_id}-mix-{key}.flac"


def mix_proxies(work_id: str) -> list[Path]:
    """Los proxies de Optimizar de una obra, de cualquier configuración."""
    return sorted(PROXY_ROOT.glob(f"{work_id}-mix-*.flac")) if PROXY_ROOT.is_dir() else []


@dataclass(frozen=True)
class WorkPaths:
    root: Path

    @property
    def video_dir(self) -> Path:
        return self.root / "Video"

    @property
    def transcription_dir(self) -> Path:
        return self.root / "Transcripcion"

    @property
    def work_file(self) -> Path:
        return self.transcription_dir / WORK_FILE_NAME

    def find_original(self) -> Path | None:
        """El archivo original de la obra (Video/original.<ext>: mkv de un video, la extensión del audio o .mid)."""
        return next((path for path in sorted(self.video_dir.glob("original.*")) if path.is_file()), None)

    @property
    def markers_file(self) -> Path:
        return self.transcription_dir / "markers.json"

    @property
    def audio_file(self) -> Path:
        return self.transcription_dir / "audio.wav"

    @property
    def lyrics_file(self) -> Path:
        """Letra de la voz principal: versos, palabras y sílabas con tiempos (docs/formats.md)."""
        return self.transcription_dir / "lyrics" / "lyrics.json"

    @property
    def midi_dir(self) -> Path:
        return self.transcription_dir / "midi"

    @property
    def score_dir(self) -> Path:
        return self.transcription_dir / "score"

    @property
    def analysis_dir(self) -> Path:
        return self.transcription_dir / "analysis"

    @property
    def stems_dir(self) -> Path:
        return self.transcription_dir / "stems"

    @property
    def stems_manifest_file(self) -> Path:
        """Manifiesto de la separación de instrumentos: modelos, archivos, niveles y tiempos (docs/formats.md)."""
        return self.stems_dir / "stems.json"

    def stem_file(self, stem: str) -> Path:
        return self.stems_dir / f"{stem}.flac"

    @property
    def curation_file(self) -> Path:
        """Curación de "otros" (manifiesto v2, docs/formats.md); su presencia dice que separate-others terminó."""
        return self.stems_dir / "curation.json"

    def notes_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.notes.json"

    def midi_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.mid"

    def hands_file(self, source: str) -> Path:
        return self.midi_dir / f"{source}.hands.json"

    def score_report_file(self, source: str) -> Path:
        """Informe de la importación de una partitura (tempo y calidad de la lectura): docs/formats.md."""
        return self.score_dir / f"{source}.report.json"


def load_work(root: str | Path) -> tuple[WorkPaths, dict]:
    """Devuelve las rutas y el contenido de obra.json; falla si la obra no existe."""
    paths = WorkPaths(Path(root).expanduser().resolve())
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    with paths.work_file.open(encoding="utf-8") as work_file:
        return paths, json.load(work_file)
