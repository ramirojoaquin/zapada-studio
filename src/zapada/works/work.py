"""Rutas y lectura de una carpeta de obra. Contrato en docs/formats.md."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import locations

WORK_FILE_NAME = "obra.json"
# Caracteres hexadecimales del hash de la ruta de la obra en el nombre de sus proxies de Optimizar.
WORK_PATH_HASH_LENGTH = 10
# La clave de configuración de zapada.audio.mix_proxy.proxy_key: 12 caracteres hexadecimales.
MIX_PROXY_KEY_PATTERN = "[0-9a-f]{12}"


def mix_proxy_owner(root: Path, work_id: str) -> str:
    """Prefijo de los proxies de Optimizar de una obra: su id y un hash estable de la ruta absoluta de su carpeta. Dos
    obras con el mismo id (el mismo nombre de archivo importado en carpetas distintas) no comparten proxies."""
    digest = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:WORK_PATH_HASH_LENGTH]
    return f"{work_id}-{digest}"


def mix_proxy_path(root: Path, work_id: str, key: str) -> Path:
    """Proxy de Optimizar de una obra para una configuración del mezclador (clave de zapada.audio.mix_proxy.proxy_key)."""
    return locations.proxies_dir() / f"{mix_proxy_owner(root, work_id)}-mix-{key}.flac"


def mix_proxies(root: Path, work_id: str) -> list[Path]:
    """Los proxies de Optimizar de una obra, de cualquier configuración."""
    pattern = re.compile(rf"{re.escape(mix_proxy_owner(root, work_id))}-mix-{MIX_PROXY_KEY_PATTERN}\.flac")
    return _proxies_matching(pattern)


def legacy_mix_proxies(work_id: str) -> list[Path]:
    """Proxies de Optimizar con el nombre anterior, solo con el id (`<id>-mix-<clave>.flac`). La app ya no los lee: son
    archivos muertos de cualquier obra con ese id, que se borran junto con los proxies nuevos."""
    return _proxies_matching(re.compile(rf"{re.escape(work_id)}-mix-{MIX_PROXY_KEY_PATTERN}\.flac"))


def _proxies_matching(pattern: re.Pattern) -> list[Path]:
    proxies = locations.proxies_dir()
    if not proxies.is_dir():
        return []
    return sorted(path for path in proxies.iterdir() if pattern.fullmatch(path.name))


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

    @property
    def pending_mode_file(self) -> Path:
        """El modo detectado mientras obra.json todavía no existe (la detección corre con el audio listo y el fetch sigue
        con el video): el fetch lo pasa a obra.json al escribirlo (docs/formats.md, "Modo de la obra")."""
        return self.transcription_dir / "mode.pending.json"

    def find_original(self) -> Path | None:
        """El archivo original de la obra (Video/original.<ext>: mkv de un video, la extensión del audio o .mid)."""
        return next((path for path in sorted(self.video_dir.glob("original.*")) if path.is_file()), None)

    @property
    def markers_file(self) -> Path:
        return self.transcription_dir / "markers.json"

    @property
    def practice_file(self) -> Path:
        """Historial de práctica y ajustes del clic de la obra (docs/formats.md, "practice.json")."""
        return self.transcription_dir / "practice.json"

    @property
    def takes_file(self) -> Path:
        """Manifiesto de las tomas grabadas sobre la obra (docs/formats.md, "takes.json")."""
        return self.transcription_dir / "takes.json"

    @property
    def takes_dir(self) -> Path:
        return self.transcription_dir / "takes"

    @property
    def annotations_file(self) -> Path:
        """Anotaciones de texto ancladas a un instante o un tramo (docs/formats.md, "annotations.json")."""
        return self.transcription_dir / "annotations.json"

    @property
    def audio_file(self) -> Path:
        return self.transcription_dir / "audio.wav"

    @property
    def clean_audio_file(self) -> Path:
        """Audio limpio (zumbido, ruido y clics) que escribe `clean-audio`, aparte del original (docs/formats.md)."""
        return self.transcription_dir / "audio-clean.flac"

    @property
    def clean_audio_report_file(self) -> Path:
        """Qué se limpió y las mediciones de antes y después de `clean-audio` (docs/formats.md)."""
        return self.transcription_dir / "audio-clean.json"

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
    def chords_file(self) -> Path:
        """Acordes leídos del audio con Chordino (docs/formats.md)."""
        return self.analysis_dir / "chords.json"

    @property
    def structure_file(self) -> Path:
        """Secciones de la canción (intro, estrofa, estribillo...), con las ediciones de la persona (docs/formats.md)."""
        return self.analysis_dir / "structure.json"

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
