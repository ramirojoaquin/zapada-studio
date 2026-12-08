"""Miniatura de una obra de partitura: la parte de arriba de la primera página (título y primeros sistemas).

Según el original: un PDF se rasteriza con pdftoppm, una imagen se lee tal cual y la notación digital se graba con
Verovio a partir de su MusicXML. Corre en un hilo de fondo de la app o en el CLI de importación: usa solo QImage,
QPainter y QSvgRenderer (sin widgets ni QPixmap). Dibujar texto pide una QGuiApplication; el CLI no tiene una y
crea una fuera de pantalla.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer

from zapada.errors import CodedError
from zapada.works import library
from zapada.works.media import SCORE_OPTICAL_SUFFIXES
from zapada.works.work import WorkPaths

PDF_SUFFIX = ".pdf"
IMAGE_SUFFIXES = tuple(suffix for suffix in SCORE_OPTICAL_SUFFIXES if suffix != PDF_SUFFIX)
DIGITAL_MUSICXML_SUFFIXES = (".musicxml", ".xml", ".mxl")
NOTATION_SOURCES = ("notation", "omr")
SUPERSAMPLING = 2  # se rasteriza al doble de ancho y se achica con filtro suave: los pentagramas finos no se pierden
JPEG_QUALITY = 88
PAPER = QColor("white")
INK = "#000000"
PDFTOPPM = "pdftoppm"
_headless_application: QGuiApplication | None = None


class ScoreThumbnailError(CodedError):
    """No se pudo armar la miniatura de la partitura."""


class ScoreSource(Enum):
    PDF = "pdf"
    IMAGE = "image"
    DIGITAL = "digital"


def choose_source(paths: WorkPaths, original: Path | None) -> tuple[ScoreSource, Path]:
    """De dónde sale la primera página: el PDF o la imagen original, o el MusicXML de la obra (el que dejó la
    conversión de la notación digital, o el propio original si ya es MusicXML)."""
    if original is not None and original.suffix.lower() == PDF_SUFFIX and original.is_file():
        return ScoreSource.PDF, original
    if original is not None and original.suffix.lower() in IMAGE_SUFFIXES and original.is_file():
        return ScoreSource.IMAGE, original
    suffix = original.suffix.lower() if original is not None else ""
    if suffix and suffix not in SCORE_OPTICAL_SUFFIXES:
        converted = next((file for source in NOTATION_SOURCES if (file := paths.score_dir / f"{source}.musicxml").is_file()),
                         None)
        if converted is not None:
            return ScoreSource.DIGITAL, converted
        if suffix in DIGITAL_MUSICXML_SUFFIXES and original.is_file():
            return ScoreSource.DIGITAL, original
    raise ScoreThumbnailError("score-thumbnail-failed", "no hay una primera página que dibujar",
                              name=original.name if original else paths.root.name)


def fit_to_card(page: QImage) -> QImage:
    """La página a THUMBNAIL_WIDTH de ancho, recortada arriba a la proporción de la tarjeta; si la imagen es más
    baja que eso, el resto queda en blanco. Fondo blanco siempre (un PNG con transparencia no sale negro en JPEG)."""
    scaled = page.scaledToWidth(library.THUMBNAIL_WIDTH, Qt.TransformationMode.SmoothTransformation)
    card = QImage(library.THUMBNAIL_WIDTH, library.THUMBNAIL_HEIGHT, QImage.Format.Format_RGB32)
    card.fill(PAPER)
    painter = QPainter(card)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return card


def rasterize_pdf(pdf: Path) -> QImage:
    """Página 1 con pdftoppm al doble del ancho de la miniatura."""
    with tempfile.TemporaryDirectory(prefix="zapada-thumb-") as folder:
        prefix = Path(folder) / "page"
        command = [PDFTOPPM, "-png", "-singlefile", "-f", "1", "-l", "1", "-scale-to-x",
                   str(library.THUMBNAIL_WIDTH * SUPERSAMPLING), "-scale-to-y", "-1", str(pdf), str(prefix)]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError as error:
            raise ScoreThumbnailError("command-not-run", str(error), tool=PDFTOPPM) from error
        if completed.returncode != 0:
            raise ScoreThumbnailError("command-failed", completed.stderr.strip()[-300:], operation="thumbnail",
                                      exit_code=completed.returncode)
        return read_image(prefix.with_suffix(".png"), pdf.name)


def read_image(path: Path, name: str) -> QImage:
    """El primer cuadro de una imagen (la primera página de un TIFF de varias)."""
    reader = QImageReader(str(path))
    image = reader.read()
    if image.isNull():
        raise ScoreThumbnailError("score-thumbnail-failed", reader.errorString(), name=name)
    return image


def ensure_gui_application() -> None:
    """QtSvg consulta la base de fuentes al dibujar texto: sin QGuiApplication (el CLI de importación) aborta."""
    global _headless_application
    if QGuiApplication.instance() is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _headless_application = QGuiApplication(["zapada"])


def rasterize_notation(musicxml: Path) -> QImage:
    """Página 1 grabada con Verovio (con título) y dibujada con QtSvg sobre papel blanco."""
    ensure_gui_application()
    from zapada.app.viewers.score.score_engraving import engrave_cover
    page = engrave_cover(musicxml, INK)
    width = library.THUMBNAIL_WIDTH * SUPERSAMPLING
    image = QImage(width, round(width * page.height / page.width), QImage.Format.Format_RGB32)
    image.fill(PAPER)
    renderer = QSvgRenderer(page.svg)
    if not renderer.isValid():
        raise ScoreThumbnailError("score-thumbnail-failed", "SVG inválido", name=musicxml.name)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, image.width(), image.height()))
    painter.end()
    return image


def render_first_page(source: ScoreSource, path: Path) -> QImage:
    if source is ScoreSource.PDF:
        return rasterize_pdf(path)
    if source is ScoreSource.IMAGE:
        return read_image(path, path.name)
    return rasterize_notation(path)


def make_score_thumbnail(paths: WorkPaths, original: Path | None, target: Path) -> None:
    """Escribe la miniatura de la partitura en `target` (JPEG), a un parcial que se renombra al terminar."""
    source, path = choose_source(paths, original)
    card = fit_to_card(render_first_page(source, path))
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = library.partial_thumbnail(target)
    try:
        if not card.save(str(partial), "JPG", JPEG_QUALITY):
            raise ScoreThumbnailError("score-thumbnail-failed", f"no se pudo escribir {partial}", name=path.name)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
