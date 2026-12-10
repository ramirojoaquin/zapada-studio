"""Miniatura de una partitura: elección del origen, recorte a la proporción de la tarjeta y generación real."""
import json
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter

from zapada.app.library.score_thumbnail import (
    ScoreSource,
    ScoreThumbnailError,
    choose_source,
    fit_to_card,
    make_score_thumbnail,
)
from zapada.works import library
from zapada.works.work import WorkPaths

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"


@pytest.fixture(autouse=True)
def gui_application(qapp):
    return qapp


def make_work(base: Path, original_name: str, converted: str | None = None) -> WorkPaths:
    root = base / "obra"
    (root / "Video").mkdir(parents=True)
    (root / "Transcripcion" / "score").mkdir(parents=True)
    (root / "Video" / original_name).write_bytes(b"x")
    if converted:
        shutil.copyfile(FIXTURE, root / "Transcripcion" / "score" / converted)
    (root / "Transcripcion" / "obra.json").write_text(json.dumps({"kind": "score", "original": f"Video/{original_name}"}))
    return WorkPaths(root)


def write_pdf(path: Path) -> None:
    """PDF A4 de una página con una franja negra arriba y otra gris abajo, armado con QPdfWriter."""
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    writer.setResolution(72)
    painter = QPainter(writer)
    painter.fillRect(0, 0, writer.width(), 60, QColor("black"))
    painter.fillRect(0, writer.height() - 60, writer.width(), 60, QColor("#888888"))
    painter.end()


def test_la_geometria_del_recorte_sigue_la_tarjeta():
    assert library.THUMBNAIL_WIDTH == 480
    assert library.THUMBNAIL_HEIGHT == 273


def test_una_pagina_alta_se_recorta_arriba():
    page = QImage(1000, 1400, QImage.Format.Format_RGB32)
    page.fill(QColor("white"))
    painter = QPainter(page)
    painter.fillRect(0, 0, 1000, 100, QColor("black"))
    painter.fillRect(0, 1300, 1000, 100, QColor("red"))
    painter.end()
    card = fit_to_card(page)
    assert (card.width(), card.height()) == (480, 273)
    assert card.pixelColor(240, 5) == QColor("black")
    assert card.pixelColor(240, 272) == QColor("white")


def test_una_imagen_baja_se_completa_con_blanco():
    page = QImage(960, 100, QImage.Format.Format_ARGB32)
    page.fill(QColor("black"))
    card = fit_to_card(page)
    assert (card.width(), card.height()) == (480, 273)
    assert card.pixelColor(10, 10) == QColor("black")
    assert card.pixelColor(10, 200) == QColor("white")


def test_el_origen_depende_del_original(tmp_path):
    pdf = make_work(tmp_path / "a", "original.pdf")
    assert choose_source(pdf, pdf.video_dir / "original.pdf") == (ScoreSource.PDF, pdf.video_dir / "original.pdf")
    image = make_work(tmp_path / "b", "original.TIF")
    assert choose_source(image, image.video_dir / "original.TIF")[0] is ScoreSource.IMAGE
    converted = make_work(tmp_path / "c", "original.mscz", "notation.musicxml")
    assert choose_source(converted, converted.video_dir / "original.mscz") == (
        ScoreSource.DIGITAL, converted.score_dir / "notation.musicxml")
    direct = make_work(tmp_path / "d", "original.musicxml")
    assert choose_source(direct, direct.video_dir / "original.musicxml")[0] is ScoreSource.DIGITAL
    omr_pdf = make_work(tmp_path / "e", "original.pdf", "omr.musicxml")
    assert choose_source(omr_pdf, omr_pdf.video_dir / "original.pdf")[0] is ScoreSource.PDF


def test_sin_origen_legible_falla_con_codigo(tmp_path):
    paths = make_work(tmp_path, "original.mscz")
    with pytest.raises(ScoreThumbnailError) as error:
        choose_source(paths, paths.video_dir / "original.mscz")
    assert error.value.info.code == "score-thumbnail-failed"


def test_miniatura_desde_un_pdf(tmp_path):
    paths = make_work(tmp_path, "original.pdf")
    write_pdf(paths.video_dir / "original.pdf")
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.pdf", target)
    thumbnail = QImage(str(target))
    assert (thumbnail.width(), thumbnail.height()) == (480, 273)
    assert thumbnail.pixelColor(240, 3).lightness() < 40
    assert thumbnail.pixelColor(240, 150).lightness() > 240
    assert not library.partial_thumbnail(target).exists()


def test_miniatura_desde_una_imagen_con_transparencia(tmp_path):
    paths = make_work(tmp_path, "original.png")
    page = QImage(600, 800, QImage.Format.Format_ARGB32)
    page.fill(QColor(0, 0, 0, 0))
    page.save(str(paths.video_dir / "original.png"))
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.png", target)
    assert QImage(str(target)).pixelColor(100, 100).lightness() > 240


def test_miniatura_desde_un_musicxml_trae_tinta_sobre_blanco(tmp_path):
    paths = make_work(tmp_path, "original.musicxml")
    shutil.copyfile(FIXTURE, paths.video_dir / "original.musicxml")
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.musicxml", target)
    thumbnail = QImage(str(target))
    assert (thumbnail.width(), thumbnail.height()) == (480, 273)
    darkest = min(thumbnail.pixelColor(x, y).lightness() for x in range(0, 480, 3) for y in range(0, 273, 3))
    assert darkest < 80
    assert thumbnail.pixelColor(2, 2).lightness() > 240


def test_la_biblioteca_genera_la_miniatura_de_una_obra_de_partitura_existente(qtbot, tmp_path):
    from zapada.app.library.library_view import LibraryView
    paths = make_work(tmp_path / "quick", "original.pdf")
    write_pdf(paths.video_dir / "original.pdf")
    (paths.root / "Transcripcion" / "obra.json").write_text(json.dumps(
        {"version": 1, "title": "Partitura", "duration": 10.0, "kind": "score", "original": "Video/original.pdf"}))
    vista = LibraryView()
    qtbot.addWidget(vista)
    vista.resize(900, 500)
    vista.show()
    vista._on_works_found(library.find_works(tmp_path / "projects", tmp_path / "quick"))
    qtbot.waitUntil(lambda: paths.root in vista.model.thumbnails, timeout=10000)
    assert library.thumbnail_file(paths).is_file()
    assert vista.model.thumbnails[paths.root].size().height() == library.THUMBNAIL_HEIGHT
