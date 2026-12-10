"""Carga en segundo plano de la interfaz: obras, teselas del espectrograma y biblioteca."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF, QSettings
from PySide6.QtGui import QColor, QImage

from zapada.app.settings import AppSettings
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.app.work import work_loader
from zapada.works import library
from zapada.works.work import WorkPaths


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


def make_work(root: Path, note_count: int, broken_source: str = "") -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 30.0}), encoding="utf-8")
    notes = [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 40 + index % 40, "velocity": 64,
              "hand": "L" if index % 2 else "R"} for index in range(note_count)]
    (transcription / "midi" / "audio.notes.json").write_text(
        json.dumps({"version": 1, "notes": notes, "pedal": []}), encoding="utf-8")
    if broken_source:
        (transcription / "midi" / f"{broken_source}.notes.json").write_text("{roto", encoding="utf-8")
    return root


@pytest.fixture
def view(qtbot, tmp_path):
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    widget = WorkView(JobQueue(), settings)
    qtbot.addWidget(widget)
    yield widget
    widget.shutdown()


def wait_for_notes(qtbot, view) -> None:
    qtbot.waitUntil(lambda: not view.sources_task.is_running and bool(view.roll.layers), timeout=15000)


def test_abrir_otra_obra_rapido_aplica_solo_la_ultima(qtbot, view, tmp_path):
    first = make_work(tmp_path / "primera", note_count=12)
    second = make_work(tmp_path / "segunda", note_count=5)
    view.open_work(first)
    assert view.statistics_bar.message_label.text() == "Loading notes..."
    view.open_work(second)
    wait_for_notes(qtbot, view)
    qtbot.wait(100)
    assert [len(layer.index) for layer in view.roll.layers] == [5]
    assert len(view.keyboard._index) == 5


def test_una_fuente_rota_se_avisa_al_usuario(qtbot, view, tmp_path):
    work = make_work(tmp_path / "rota", note_count=3, broken_source="omr")
    view.open_work(work)
    wait_for_notes(qtbot, view)
    messages: list[str] = []
    view.message_posted.connect(messages.append)
    with qtbot.waitSignal(view.message_posted, timeout=15000,
                          check_params_cb=lambda text: "Could not read the notes of Score (OMR)" in text):
        view.compare_check.setChecked(True)
        view.compare_combo.setCurrentIndex(view.compare_combo.findData("omr"))
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    assert [layer.name for layer in view.roll.layers] == ["Audio"]
    view.compare_check.setChecked(False)
    view.compare_check.setChecked(True)
    qtbot.wait(100)
    assert sum("Could not read the notes of Score (OMR)" in text for text in messages) == 1


def write_tiles(directory: Path, tile_names: list[str]) -> None:
    directory.mkdir(parents=True)
    (directory / "cqt.json").write_text(json.dumps(
        {"version": 1, "duration": 20.0, "pixelsPerSecond": 10.0, "tileSeconds": 10.0, "tiles": tile_names}),
        encoding="utf-8")


def test_las_teselas_se_cargan_en_segundo_plano(qtbot, tmp_path):
    directory = tmp_path / "analysis"
    write_tiles(directory, ["t0.png", "t1.png", "falta.png"])
    gray = QImage(100, 88, QImage.Format.Format_Grayscale8)
    gray.fill(QColor(255, 255, 255))
    for name in ("t0.png", "t1.png"):
        assert gray.save(str(directory / name))
    tiles = SpectrogramTiles.load(directory)
    assert tiles.tile_image(0) is None
    with qtbot.waitSignal(tiles.tile_loaded, timeout=5000, check_params_cb=lambda index: index == 0):
        pass
    image = tiles.tile_image(0)
    assert image.size().width() == 100
    assert image.pixelColor(0, 0) == QColor(255, 245, 170)
    placed = tiles.placements(QRectF(0, 0, 200, 88), 0.0, 5.0)
    assert [placement.index for placement in placed] == [0]
    assert placed[0].uv == (0.0, 0.0, 0.5, 1.0)
    assert tiles.tasks.is_pending(1) or tiles.tile_image(1) is not None
    with qtbot.waitSignal(tiles.tasks.failed, timeout=5000):
        tiles.request_tile(2)
    assert tiles.tile_image(2) is None
    assert not tiles.tasks.is_pending(2)


def test_la_biblioteca_busca_y_lee_miniaturas_en_segundo_plano(qtbot, tmp_path, monkeypatch):
    from zapada.app.library.library_view import LibraryView

    root = make_work(tmp_path / "obra", note_count=1)
    thumbnail = library.thumbnail_file(WorkPaths(root))
    thumbnail.parent.mkdir(parents=True)
    picture = QImage(64, 36, QImage.Format.Format_RGB32)
    picture.fill(QColor(10, 20, 30))
    assert picture.save(str(thumbnail))
    entry = library.WorkEntry(root=root, title="Obra", is_quick=False, duration=30.0, created="")
    monkeypatch.setattr(library, "find_works", lambda: [entry])
    view = LibraryView()
    qtbot.addWidget(view)
    view.refresh()
    assert view.count_label.text() == "Loading works..."
    qtbot.waitUntil(lambda: root in view.model.thumbnails, timeout=5000)
    assert view.model.entries == [entry]
    assert view.count_label.text() == "1 work"
    assert not view.model.thumbnails[root].isNull()


def test_una_biblioteca_ilegible_se_avisa(qtbot, monkeypatch):
    from zapada.app.library.library_view import LibraryView

    def broken() -> list:
        raise PermissionError("sin permiso para leer ~/projects")

    monkeypatch.setattr(library, "find_works", broken)
    view = LibraryView()
    qtbot.addWidget(view)
    with qtbot.waitSignal(view.message_posted, timeout=5000) as blocker:
        view.refresh()
    assert "sin permiso" in blocker.args[0]
    assert blocker.args[1] == "error"


def test_las_notas_de_video_y_fusionadas_de_obras_viejas_se_ignoran(qtbot, view, tmp_path):
    work = make_work(tmp_path / "vieja", note_count=4)
    midi = work / "Transcripcion" / "midi"
    for old_source in ("video", "fused"):
        (midi / f"{old_source}.notes.json").write_text(
            json.dumps({"version": 1, "notes": [{"start": 0.0, "end": 1.0, "pitch": 60, "velocity": 64}],
                        "pedal": []}), encoding="utf-8")
        (midi / f"{old_source}.mid").write_bytes(b"MThd")
    view.settings.store.setValue("view/default_source", "fused")
    view.open_work(work)
    wait_for_notes(qtbot, view)
    assert library.list_available_sources(WorkPaths(work)) == ("audio",)
    assert [view.source_combo.itemData(index) for index in range(view.source_combo.count())] == ["audio"]
    assert [layer.name for layer in view.roll.layers] == ["Audio"]
    assert [len(layer.index) for layer in view.roll.layers] == [4]
    assert (midi / "video.notes.json").is_file() and (midi / "fused.notes.json").is_file()
