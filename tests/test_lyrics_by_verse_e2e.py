"""El paso de letra en el panel de trabajos dice cuando la letra salió por versos (idioma sin modelo libre de
alineación por palabra) y lo explica al pasar el mouse; una letra por palabra no lleva la nota."""
import json

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.tasks.jobs import JobQueue
from zapada.app.tasks.jobs_panel import JobsPanel
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.settings import AppSettings
from zapada.lyrics.document import (LyricsHeader, build_lyrics_document, build_verse_lyrics_document,
                                    write_lyrics_document)
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.work import WorkPaths


def make_band_work_with_lyrics(tmp_path, language: str) -> WorkPaths:
    paths = WorkPaths(tmp_path / "obra")
    paths.work_file.parent.mkdir(parents=True)
    mode = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps({"title": "Canción", "mode": mode}), encoding="utf-8")
    paths.audio_file.write_bytes(b"audio")
    paths.stems_dir.mkdir(parents=True)
    write_manifest(paths.stems_manifest_file, StemsManifest(
        44100, [StemEntry("lead_vocals", "lead_vocals.flac", "karaoke.ckpt", -20.0)], is_refined_marked=True))
    paths.stem_file("lead_vocals").write_bytes(b"voz")
    header = LyricsHeader(language, "detected", 0.9, "large-v3", "int8_float16", 10.0)
    if language == "hr":
        document = build_verse_lyrics_document([{"text": "Dobar dan.", "start": 1.0, "end": 2.0}], header)
    else:
        word = {"text": "Hola", "start": 1.0, "end": 1.4, "score": 0.9, "chars": []}
        document = build_lyrics_document([word], header, "jonatasgrosman/wav2vec2-large-xlsr-53-spanish")
    write_lyrics_document(paths.lyrics_file, document)
    return paths


@pytest.fixture
def panel(qtbot, tmp_path, monkeypatch):
    queue = JobQueue()
    monkeypatch.setattr(queue, "_schedule", lambda: None)
    settings = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    view = JobsPanel(queue, PipelineRunner(queue, settings))
    qtbot.addWidget(view)
    view.resize(900, 700)
    view.show()
    return view


def test_lyrics_by_verse_says_so_and_explains_why(panel, tmp_path):
    paths = make_band_work_with_lyrics(tmp_path, "hr")
    panel.set_work(paths.root, "Canción")
    row = panel.pipeline_view.rows["lyrics"]
    assert row.status.text().startswith("Done ") and row.status.text().endswith("  ·  by verse")
    assert "free license" in row.status.toolTip()
    QTest.mouseClick(row.header_area, Qt.MouseButton.LeftButton, pos=row.header_area.rect().center())
    assert row.is_expanded and row.status.text().endswith("  ·  by verse")


def test_lyrics_by_word_has_no_note(panel, tmp_path):
    paths = make_band_work_with_lyrics(tmp_path, "es")
    panel.set_work(paths.root, "Canción")
    row = panel.pipeline_view.rows["lyrics"]
    assert row.status.text().startswith("Done ") and "by verse" not in row.status.text()
    assert row.status.toolTip() == ""
