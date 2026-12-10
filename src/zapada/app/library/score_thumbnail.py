"""Thumbnail of a score work: the top of the first page (title and first systems).

By original: a PDF is rasterized with pdftoppm, an image is read as is and the digital notation is engraved with
Verovio from its MusicXML. The library builds it in a background thread for each score work that does not have it
yet: it uses only QImage, QPainter and QSvgRenderer (no widgets or QPixmap).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer

from zapada.errors import CodedError
from zapada.works import library
from zapada.works.media import SCORE_OPTICAL_SUFFIXES
from zapada.works.work import WorkPaths

PDF_SUFFIX = ".pdf"
IMAGE_SUFFIXES = tuple(suffix for suffix in SCORE_OPTICAL_SUFFIXES if suffix != PDF_SUFFIX)
DIGITAL_MUSICXML_SUFFIXES = (".musicxml", ".xml", ".mxl")
NOTATION_SOURCES = ("notation", "omr")
SUPERSAMPLING = 2  # it is rasterized at twice the width and shrunk with a smooth filter: the thin staves are not lost
JPEG_QUALITY = 88
PAPER = QColor("white")
INK = "#000000"
PDFTOPPM = "pdftoppm"


class ScoreThumbnailError(CodedError):
    """The score thumbnail could not be built."""


class ScoreSource(Enum):
    PDF = "pdf"
    IMAGE = "image"
    DIGITAL = "digital"


def choose_source(paths: WorkPaths, original: Path | None) -> tuple[ScoreSource, Path]:
    """Where the first page comes from: the original PDF or image, or the work's MusicXML (the one the digital notation
    conversion left, or the original itself if it is already MusicXML)."""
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
    raise ScoreThumbnailError("score-thumbnail-failed", "there is no first page to draw",
                              name=original.name if original else paths.root.name)


def fit_to_card(page: QImage) -> QImage:
    """The page at THUMBNAIL_WIDTH wide, cropped at the top to the card's ratio; if the image is shorter than that, the
    rest stays white. Always a white background (a PNG with transparency does not come out black in JPEG)."""
    scaled = page.scaledToWidth(library.THUMBNAIL_WIDTH, Qt.TransformationMode.SmoothTransformation)
    card = QImage(library.THUMBNAIL_WIDTH, library.THUMBNAIL_HEIGHT, QImage.Format.Format_RGB32)
    card.fill(PAPER)
    painter = QPainter(card)
    painter.drawImage(0, 0, scaled)
    painter.end()
    return card


def rasterize_pdf(pdf: Path) -> QImage:
    """Page 1 with pdftoppm at twice the thumbnail width."""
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
    """The first frame of an image (the first page of a multipage TIFF)."""
    reader = QImageReader(str(path))
    image = reader.read()
    if image.isNull():
        raise ScoreThumbnailError("score-thumbnail-failed", reader.errorString(), name=name)
    return image


def rasterize_notation(musicxml: Path) -> QImage:
    """Page 1 engraved with Verovio (with title) and drawn with QtSvg on white paper."""
    from zapada.app.viewers.score.score_engraving import engrave_cover
    page = engrave_cover(musicxml, INK)
    width = library.THUMBNAIL_WIDTH * SUPERSAMPLING
    image = QImage(width, round(width * page.height / page.width), QImage.Format.Format_RGB32)
    image.fill(PAPER)
    renderer = QSvgRenderer(page.svg)
    if not renderer.isValid():
        raise ScoreThumbnailError("score-thumbnail-failed", "invalid SVG", name=musicxml.name)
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
    """Writes the score thumbnail to `target` (JPEG), through a partial file renamed when done."""
    source, path = choose_source(paths, original)
    card = fit_to_card(render_first_page(source, path))
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = library.partial_thumbnail(target)
    try:
        if not card.save(str(partial), "JPG", JPEG_QUALITY):
            raise ScoreThumbnailError("score-thumbnail-failed", f"could not write {partial}", name=path.name)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
