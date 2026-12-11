"""Score thumbnail: choice of the source, crop to the card ratio and real generation."""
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
from zapada.files import is_partial_file
from zapada.works import library
from zapada.works.work import WorkPaths

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"


@pytest.fixture(autouse=True)
def gui_application(qapp):
    return qapp


def make_work(base: Path, original_name: str, converted: str | None = None) -> WorkPaths:
    root = base / "obra"
    (root / "Video").mkdir(parents=True)
    (root / "Transcription" / "score").mkdir(parents=True)
    (root / "Video" / original_name).write_bytes(b"x")
    if converted:
        shutil.copyfile(FIXTURE, root / "Transcription" / "score" / converted)
    (root / "Transcription" / "work.json").write_text(json.dumps({"kind": "score",
                                                                  "original": f"Video/{original_name}"}))
    return WorkPaths(root)


def write_pdf(path: Path) -> None:
    """One page A4 PDF with a black band at the top and a gray one at the bottom, built with QPdfWriter."""
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    writer.setResolution(72)
    painter = QPainter(writer)
    painter.fillRect(0, 0, writer.width(), 60, QColor("black"))
    painter.fillRect(0, writer.height() - 60, writer.width(), 60, QColor("#888888"))
    painter.end()


def test_the_crop_geometry_follows_the_card():
    assert library.THUMBNAIL_WIDTH == 480
    assert library.THUMBNAIL_HEIGHT == 273


def test_a_tall_page_is_cropped_at_the_top():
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


def test_a_short_image_is_filled_with_white():
    page = QImage(960, 100, QImage.Format.Format_ARGB32)
    page.fill(QColor("black"))
    card = fit_to_card(page)
    assert (card.width(), card.height()) == (480, 273)
    assert card.pixelColor(10, 10) == QColor("black")
    assert card.pixelColor(10, 200) == QColor("white")


def test_the_source_depends_on_the_original(tmp_path):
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


def test_without_a_readable_source_it_fails_with_a_code(tmp_path):
    paths = make_work(tmp_path, "original.mscz")
    with pytest.raises(ScoreThumbnailError) as error:
        choose_source(paths, paths.video_dir / "original.mscz")
    assert error.value.info.code == "score-thumbnail-failed"


def test_thumbnail_from_a_pdf(tmp_path):
    paths = make_work(tmp_path, "original.pdf")
    write_pdf(paths.video_dir / "original.pdf")
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.pdf", target)
    thumbnail = QImage(str(target))
    assert (thumbnail.width(), thumbnail.height()) == (480, 273)
    assert thumbnail.pixelColor(240, 3).lightness() < 40
    assert thumbnail.pixelColor(240, 150).lightness() > 240
    assert not any(is_partial_file(path.name) for path in target.parent.iterdir())


def test_a_damaged_pdf_fails_with_the_thumbnail_code(tmp_path):
    paths = make_work(tmp_path, "original.pdf")
    (paths.video_dir / "original.pdf").write_bytes(b"%PDF-1.7 not really")
    with pytest.raises(ScoreThumbnailError) as caught:
        make_score_thumbnail(paths, paths.video_dir / "original.pdf", library.thumbnail_file(paths))
    assert caught.value.info.code == "score-thumbnail-failed"


def test_thumbnail_from_an_image_with_transparency(tmp_path):
    paths = make_work(tmp_path, "original.png")
    page = QImage(600, 800, QImage.Format.Format_ARGB32)
    page.fill(QColor(0, 0, 0, 0))
    page.save(str(paths.video_dir / "original.png"))
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.png", target)
    assert QImage(str(target)).pixelColor(100, 100).lightness() > 240


def test_thumbnail_from_musicxml_has_ink_on_white(tmp_path):
    paths = make_work(tmp_path, "original.musicxml")
    shutil.copyfile(FIXTURE, paths.video_dir / "original.musicxml")
    target = library.thumbnail_file(paths)
    make_score_thumbnail(paths, paths.video_dir / "original.musicxml", target)
    thumbnail = QImage(str(target))
    assert (thumbnail.width(), thumbnail.height()) == (480, 273)
    darkest = min(thumbnail.pixelColor(x, y).lightness() for x in range(0, 480, 3) for y in range(0, 273, 3))
    assert darkest < 80
    assert thumbnail.pixelColor(2, 2).lightness() > 240


def test_the_library_builds_the_thumbnail_of_an_existing_score_work(qtbot, tmp_path):
    from zapada.app.library.library_view import LibraryView
    paths = make_work(tmp_path / "quick", "original.pdf")
    write_pdf(paths.video_dir / "original.pdf")
    (paths.root / "Transcription" / "work.json").write_text(json.dumps(
        {"version": 1, "title": "Partitura", "duration": 10.0, "kind": "score", "original": "Video/original.pdf"}))
    view = LibraryView()
    qtbot.addWidget(view)
    view.resize(900, 500)
    view.show()
    view._on_works_found(library.find_works(tmp_path / "projects", tmp_path / "quick"))
    qtbot.waitUntil(lambda: paths.root in view.model.thumbnails, timeout=10000)
    assert library.thumbnail_file(paths).is_file()
    assert view.model.thumbnails[paths.root].size().height() == library.THUMBNAIL_HEIGHT
