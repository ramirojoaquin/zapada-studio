"""Multipista de punta a punta con clics reales sobre la ventana entera (MTK-01 a MTK-09): la obra sintética de banda abre en
la multipista con el reproductor real (mpv con ao=null), cada control de las cabeceras cambia la misma mezcla que el
panel Pistas (Ctrl+Z incluido), la regla lleva el cabezal y arma el loop, zoom, alto y seguir cabezal; abrir una parte
(Abrir, doble clic, franja), la ruta, el menú Visor, Dividir, Escape y la parte abierta guardada en view.json; los 4
estados del carril sin notas siguen a la cola con un motor simulado; y una obra de 1 instrumento abre en su visor."""
from __future__ import annotations

import stat
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile
from mix_work import make_mix_work
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_curation_palette_e2e import run_from_palette
from test_mix_ui_e2e import click, drag_slider, make_piano_solo_work, press_shortcut, right_click

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer.lane_transcription import LaneNotes
from zapada.app.mixer.multitrack_canvas import DEFAULT_LANE_HEIGHT, RULER_BARS_HEIGHT, STRIP_LANE_HEIGHT
from zapada.app.mixer.multitrack_lanes import lane_state_text, mine_badge_text
from zapada.app.settings import AppSettings
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.app.work import work_loader
from zapada.app.work import work_view as work_view_module
from zapada.audio.mix_state import PartMode
from zapada.score.harmony import find_key
from zapada.transcription.notes_io import write_notes_file
from zapada.works.multitrack import ChordSpan
from zapada.works.pipeline import TRACKS_TRANSCRIPTION_STAGE
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

SECONDS = 20.0
TONES = {name: 110.0 + 40.0 * index for index, name in enumerate(
    ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash", "bass",
     "guitar", "piano", "other"))}
PIANO_NOTES = [{"pitch": 60 + index % 12, "start": 0.5 * index, "end": 0.5 * index + 0.4, "velocity": 80,
                "hand": "R" if index % 2 else "L"} for index in range(30)]
BASS_NOTES = [{"pitch": 40, "start": 1.0, "end": 1.5, "velocity": 90, "hand": None}]
LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
CONTROL = Qt.KeyboardModifier.ControlModifier
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
# motor simulado: anuncia el paso, avanza a la mitad y espera `release`; la guitarra falla, el resto deja sus notas.
FAKE_ENGINE = '''#!{python}
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.transcription.notes_io import write_notes_file
from zapada.progress import PlannedStep, ProgressReporter

arguments = sys.argv[1:]
root, track = Path(arguments[1]), arguments[arguments.index("--track") + 1]
reporter = ProgressReporter(sys.stdout)
reporter.plan([PlannedStep("transcribe-track")])
reporter.start("transcribe-track")
reporter.update("transcribe-track", 1, 2, "seconds")
sys.stdout.flush()
release = Path({release!r})
while not release.exists():
    time.sleep(0.05)
if track == "guitar":
    sys.exit(1)
write_notes_file(root / "Transcripcion" / "midi" / f"track-{{track}}.notes.json", f"track-{{track}}", {notes!r}, [])
reporter.done("transcribe-track")
'''


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def band_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "banda", seconds=SECONDS, tones=TONES, work_id="banda")
    notes_file = paths.notes_file("piano-stem")
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    write_notes_file(notes_file, "track-piano", PIANO_NOTES, [])
    return paths.root


@pytest.fixture
def engine(tmp_path, monkeypatch) -> Path:
    """Instala el motor simulado y devuelve el archivo que lo deja terminar."""
    release = tmp_path / "release"
    script = tmp_path / "fake_engine.py"
    script.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), release=str(release),
                                         notes=BASS_NOTES), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(script)])
    return release


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def open_band_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    qtbot.waitUntil(lambda: "piano" in view.multitrack.view.headers, timeout=15000)
    QApplication.processEvents()


def multitrack(window):
    return window.work_view.multitrack.view


def header(window, track: str):
    return multitrack(window).headers[track]


def state(window):
    return window.work_view.controller.mix_state()


def paint(window) -> None:
    """Arma el cuadro como lo haría la GPU (en offscreen no hay QRhi): quedan los botones dibujados para el clic."""
    multitrack(window).canvas.paint_scene(QuadBatch(), OffscreenImages())


def lane_point(window, track: str, time: float) -> QPoint:
    canvas = multitrack(window).canvas
    position = [lane.track for lane in canvas.lanes].index(track)
    return QPoint(round(canvas.x_of(time)), int(canvas.lane_top(position) + canvas.row_height() / 2))


def ruler_point(window, time: float) -> QPoint:
    return QPoint(round(multitrack(window).canvas.x_of(time)), RULER_BARS_HEIGHT // 2)


def bar(window, index: int = 0):
    view = window.work_view
    return view.stage.panes[view.stage.slots[index].viewer].bar


def saved_open_part(root: Path) -> str:
    return read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).open_part_track


def is_muted(window, track: str) -> bool:
    settings = state(window).tracks.get(track)
    return settings is not None and settings.is_muted


def is_soloed(window, track: str) -> bool:
    settings = state(window).tracks.get(track)
    return settings is not None and settings.is_soloed


def wheel(widget, point: QPoint, delta: int, modifiers: Qt.KeyboardModifier) -> None:
    global_point = widget.mapToGlobal(point)
    QApplication.sendEvent(widget, QWheelEvent(QPointF(point), QPointF(global_point), QPoint(), QPoint(0, delta),
                                               Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase,
                                               False))


def test_a_band_opens_in_the_multitrack_and_every_lane_control_works_with_clicks(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    assert lanes.isVisible() and not view.stage.isVisible()
    assert {"drums", "bass", "guitar", "piano"} <= set(lanes.headers)
    assert view.mix.panel.lane_tracks == frozenset(lanes.headers)
    assert lanes.canvas.time_view.duration > SECONDS - 1

    # M, S y volumen: la misma mezcla del reproductor, con clic derecho para volver al valor por defecto.
    click(header(window, "bass").mute_button)
    assert is_muted(window, "bass")
    assert view.mix.panel.source_label.text() == ("The mix of the tracks plays. M, S and volume of each track are "
                                                  "in its lane.")
    right_click(header(window, "bass").mute_button)
    assert not is_muted(window, "bass")
    click(header(window, "drums").solo_button)
    assert is_soloed(window, "drums")
    qtbot.waitUntil(lambda: "bass" not in lanes.canvas.audible_tracks, timeout=3000)
    right_click(header(window, "drums").solo_button)
    assert not is_soloed(window, "drums") and "bass" in lanes.canvas.audible_tracks
    drag_slider(header(window, "guitar").volume.slider, 40)
    assert abs(state(window).tracks["guitar"].volume_percent - 40) <= 2
    right_click(header(window, "guitar").volume.slider)
    assert header(window, "guitar").volume.slider.value() == 100

    # Ctrl+Z deshace lo que se tocó en el carril, igual que en el panel Pistas.
    click(header(window, "piano").mute_button)
    assert is_muted(window, "piano")
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Mixer change undone"
    assert not is_muted(window, "piano") and not header(window, "piano").mute_button.isChecked()

    # Yo toco: el switch del carril y el de la barra son el mismo, y el carril se tiñe.
    click(header(window, "guitar").mine_switch)
    assert state(window).is_your_part_enabled and state(window).your_part.track == "guitar"
    assert view.mix.control.switch.isChecked() and lanes.canvas.mine_track == "guitar"
    click(header(window, "bass").mine_switch)
    assert state(window).your_part.track == "bass" and not header(window, "guitar").mine_switch.isChecked()
    click(view.mix.control.switch)
    assert not state(window).is_your_part_enabled and not header(window, "bass").mine_switch.isChecked()
    assert lanes.canvas.mine_track == ""

    # Clic en un carril lleva el cabezal; arrastrar en la regla arma el loop A-B del reproductor.
    QTest.mouseClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 12.0))
    assert abs(view.controller.clock.now() - 12.0) < 0.3
    assert lanes.canvas.selected_track == "bass"
    QTest.mousePress(lanes.canvas, LEFT, NO_MODIFIER, ruler_point(window, 4.0))
    QTest.mouseMove(lanes.canvas, ruler_point(window, 7.0))
    QTest.mouseRelease(lanes.canvas, LEFT, NO_MODIFIER, ruler_point(window, 10.0))
    qtbot.waitUntil(lambda: view.controller.loop_end is not None, timeout=5000)
    assert abs(view.controller.loop_start - 4.0) < 0.3 and abs(view.controller.loop_end - 10.0) < 0.3
    qtbot.waitUntil(lambda: lanes.canvas.loop is not None, timeout=3000)

    # Zoom: + del teclado, las lupas, Ctrl+rueda y clic derecho para ver la obra entera.
    whole = lanes.canvas.time_view.shown_seconds()
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    assert lanes.canvas.time_view.shown_seconds() < whole
    click(lanes.zoom_out_button)
    assert abs(lanes.canvas.time_view.shown_seconds() - whole) < 1e-6
    wheel(lanes.canvas, lane_point(window, "bass", 10.0), 120, CONTROL)
    assert lanes.canvas.time_view.shown_seconds() < whole
    right_click(lanes.zoom_in_button)
    assert lanes.canvas.time_view.shown_seconds() == whole

    # Alto de los carriles y seguir el cabezal, con su clic derecho y su comando de la paleta.
    slider = lanes.height_slider
    QTest.mouseClick(slider, LEFT, NO_MODIFIER, QPoint(slider.width() - 2, slider.height() // 2))
    assert lanes.lane_height() > DEFAULT_LANE_HEIGHT
    right_click(slider)
    assert lanes.lane_height() == DEFAULT_LANE_HEIGHT
    click(lanes.follow_chip)
    assert not lanes.is_following() and not window.actions_by_id["toggle_follow_playhead"].isChecked()
    run_from_palette(window, "follow the playhead", "Multitrack: follow the playhead")
    assert lanes.is_following()


def test_open_a_part_with_the_strip_breadcrumb_viewer_menu_split_and_escape(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    lanes = multitrack(window)

    # Doble clic en el carril: la multipista pasa a franja y el escenario muestra la parte en su visor.
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    assert view.requested_part_track == "piano" and view.stage.isVisible() and lanes.canvas.is_strip
    assert lanes.height() == lanes.strip_height() and header(window, "piano").property("open") is True
    assert bar(window).all_parts_button.isVisible() and bar(window).part_button.text() == "Piano"
    assert view.stage.shown_viewers() == ("piano",)
    qtbot.waitUntil(lambda: saved_open_part(root) == "piano", timeout=3000)

    # Clic en otra fila de la franja cambia de parte.
    QTest.mouseClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    assert view.requested_part_track == "bass" and bar(window).part_button.text() == "Bass"
    assert header(window, "bass").property("open") is True and header(window, "piano").property("open") is False

    # El menú Visor de la ruta cambia el visor de la parte abierta.
    click(bar(window).viewer_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(menu.action_for("roll")).center())
    assert view.stage.shown_viewers() == ("roll",) and bar(window).all_parts_button.isVisible()
    assert view.requested_part_track == "bass"

    # Dividir suma un visor abajo con la misma parte; la ruta queda solo arriba.
    click(bar(window).split_button)
    assert len(view.stage.slots) == 2 and view.stage.slots[1].part == view.stage.slots[0].part
    assert not bar(window, 1).all_parts_button.isVisible()
    click(bar(window, 1).close_button)
    assert len(view.stage.slots) == 1 and view.is_part_open()

    # La parte abierta vuelve al reabrir la obra.
    qtbot.waitUntil(lambda: saved_open_part(root) == "bass", timeout=3000)
    window.show_library()
    open_band_work(qtbot, window, root)
    assert view.requested_part_track == "bass" and view.stage.isVisible() and lanes.canvas.is_strip

    # "All parts" de la ruta vuelve a la multipista entera.
    click(bar(window).all_parts_button)
    assert not view.is_part_open() and not view.stage.isVisible() and not lanes.canvas.is_strip
    qtbot.waitUntil(lambda: saved_open_part(root) == "", timeout=3000)

    # Abrir en la cabecera; la X de la ruta vuelve.
    click(header(window, "guitar").open_button)
    assert view.requested_part_track == "guitar" and view.stage.isVisible()
    assert bar(window).close_button.toolTip() == "Close the part and go back to all of them (Escape)"
    click(bar(window).close_button)
    assert not view.is_part_open() and lanes.top_bar.isVisible()

    # Doble clic en la cabecera y Escape.
    QTest.mouseDClick(header(window, "drums"), LEFT, NO_MODIFIER, QPoint(60, 10))
    assert view.requested_part_track == "drums" and view.stage.shown_viewers() == ("drum-kit",)
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open() and not view.stage.isVisible()

    # El botón de notas de la fila del panel Pistas también abre la parte (el piano, que ya tiene notas).
    if view.sidebar.current_page() != "tracks" or view.sidebar.is_collapsed():
        click(view.sidebar._buttons["tracks"])
    click(view.mix.panel.rows["piano"].notes_button)
    assert view.requested_part_track == "piano" and view.stage.isVisible() and lanes.canvas.is_strip
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open()

    # Y desde la paleta.
    click(header(window, "piano").open_button)
    assert view.is_part_open()
    run_from_palette(window, "back to all", "Multitrack: back to all the parts")
    assert not view.is_part_open()


def test_the_4_lane_states_without_notes_follow_the_queue(qtbot, window, band_work, engine):
    root = band_work
    open_band_work(qtbot, window, root)
    section = window.work_view.multitrack
    canvas = multitrack(window).canvas
    qtbot.waitUntil(lambda: section.contents["guitar"].peaks is not None, timeout=15000)

    def lane_text(track: str) -> str:
        return lane_state_text(section.contents[track].transcription)

    def buttons() -> dict[str, QPoint]:
        paint(window)
        return {track: rect.center().toPoint() for rect, track in canvas.button_rects()}

    assert section.contents["piano"].transcription.state == LaneNotes.HAS_NOTES
    assert lane_text("bass") == "No notes yet" and "bass" in buttons()

    # Transcribir en el carril: corre con su avance; el segundo espera en la cola con su onda.
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["bass"])
    bass_job = window.queue.active_track_job(root, "bass")
    assert bass_job is not None
    qtbot.waitUntil(lambda: lane_text("bass") == "Transcribing... 50 %", timeout=10000)
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["guitar"])
    guitar_job = window.queue.active_track_job(root, "guitar")
    assert guitar_job is not None and guitar_job.status == JobStatus.QUEUED
    assert lane_text("guitar") == "Queued for transcription"
    assert "bass" not in buttons() and "guitar" not in buttons()

    # Al terminar, el bajo tiene notas y la guitarra falla con Reintentar.
    engine.write_text("", encoding="utf-8")
    qtbot.waitUntil(lambda: bass_job.status == JobStatus.DONE and guitar_job.status == JobStatus.FAILED,
                    timeout=20000)
    qtbot.waitUntil(lambda: lane_text("guitar") == "Could not transcribe", timeout=5000)
    qtbot.waitUntil(lambda: section.contents["bass"].transcription.state == LaneNotes.HAS_NOTES, timeout=10000)
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["guitar"])
    retry_job = window.queue.last_track_job(root, "guitar")
    assert retry_job is not guitar_job
    # El motor simulado vuelve a fallar con la guitarra: el carril vuelve a ofrecer Reintentar.
    qtbot.waitUntil(lambda: retry_job.status == JobStatus.FAILED, timeout=10000)
    qtbot.waitUntil(lambda: lane_text("guitar") == "Could not transcribe" and "guitar" in buttons(), timeout=5000)


def test_a_work_with_1_instrument_opens_in_its_viewer(qtbot, window, tmp_path):
    window.open_work(make_piano_solo_work(tmp_path / "piano"))
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    QApplication.processEvents()
    assert not multitrack(window).isVisible() and view.stage.isVisible()
    assert not view.is_part_open()


def test_los_nombres_de_los_carriles_y_de_la_parte_cambian_al_idioma(qtbot, window, band_work):
    """Una obra abierta en inglés: al cambiar a español, la cabecera de cada carril y las filas del menú Parte se
    vuelven a armar (título e instrumento), como el panel Pistas."""
    open_band_work(qtbot, window, band_work)
    lane_names = ("lead_vocals", "backing_vocals", "drums", "bass", "guitar")
    assert header(window, "drums").name_label.text() == "Drums"
    install_language("es")
    QApplication.processEvents()
    expected = {
        "lead_vocals": ("Voz principal", "Tenor"),
        "backing_vocals": ("Coros", "Coros"),
        "drums": ("Batería", "Batería"),
        "bass": ("Bajo", "Bajo de 4"),
        "guitar": ("Guitarra", "Guitarra"),
    }
    lanes = {track: (header(window, track).name_label.text(), header(window, track).instrument_label.text())
             for track in lane_names}
    assert lanes == expected
    stage_slots = window.work_view.stage_slots
    stage_slots.part_menu.set_rows(stage_slots.part_rows(None))
    rows = {track: (row.name_label.text(), row.instrument_label.text())
            for track, row in stage_slots.part_menu.rows.items() if track in expected}
    assert rows == expected


def test_a_part_finished_by_transcribe_tracks_shows_its_notes_while_the_job_still_runs(qtbot, window, band_work):
    """transcribe-tracks termina parte por parte: el carril del bajo pasa a tener notas en cuanto sus pasos terminan
    y su archivo aparece, sin esperar a que acabe el trabajo; el de la guitarra muestra su avance y no ofrece
    transcribir (no se encola un duplicado)."""
    root = band_work
    open_band_work(qtbot, window, root)
    section = window.work_view.multitrack
    canvas = multitrack(window).canvas
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None, timeout=15000)
    job = jobs_module.Job(900, "Transcribe the notes", [], root, TRACKS_TRANSCRIPTION_STAGE,
                          status=JobStatus.RUNNING)
    job.steps = [jobs_module.StepProgress("bass:transcribe", 1.0, "track:bass", jobs_module.StepStatus.DONE),
                 jobs_module.StepProgress("guitar:transcribe", 1.0, "track:guitar", jobs_module.StepStatus.RUNNING,
                                          done=1, total=4)]
    window.queue.jobs.append(job)
    window.queue.job_changed.emit(job)
    assert section.contents["bass"].transcription.state == LaneNotes.MISSING
    write_notes_file(root / "Transcripcion" / "midi" / "track-bass.notes.json", "track-bass", BASS_NOTES, [])
    window.queue.job_changed.emit(job)
    assert section.contents["bass"].transcription.state == LaneNotes.HAS_NOTES
    qtbot.waitUntil(lambda: section.contents["bass"].notes is not None, timeout=10000)
    assert section.contents["guitar"].transcription.state == LaneNotes.RUNNING
    assert lane_state_text(section.contents["guitar"].transcription) == "Transcribing... 25 %"
    paint(window)
    assert "guitar" not in [track for _rect, track in canvas.button_rects()]
    jobs_before = len(window.queue.jobs)
    window.work_view.stage_slots.transcribe("guitar")
    assert len(window.queue.jobs) == jobs_before
    window.queue.jobs.remove(job)


def test_an_open_part_keeps_its_track_when_play_along_changes(qtbot, window, band_work):
    """Abrir la parte que es "mi parte" la guarda con su pista: cambiar Yo toco después no mueve ni el visor, ni la
    franja, ni lo guardado en view.json."""
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    click(header(window, "bass").mine_switch)
    assert state(window).your_part.track == "bass"
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass" and view.stage.slots[0].part == "bass"
    view.multitrack.set_mine("guitar", True)
    assert state(window).your_part.track == "guitar"
    QApplication.processEvents()
    assert view.requested_part_track == "bass" and view.stage.slots[0].part == "bass"
    assert bar(window).part_button.text() == "Bass"
    assert view.stage_slots.part_of(view.stage.slots[0].viewer).track == "bass"
    qtbot.waitUntil(lambda: saved_open_part(root) == "bass", timeout=3000)


def test_the_waveform_is_recalculated_when_the_separation_is_redone(qtbot, window, band_work):
    """La onda en memoria se identifica por ruta, tamaño y fecha: al rehacer la separación se vuelve a leer."""
    open_band_work(qtbot, window, band_work)
    section = window.work_view.multitrack
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None, timeout=15000)
    before = section.contents["bass"].peaks
    stem = next(lane.audio_file for lane in section.lanes if lane.track == "bass")
    soundfile.write(str(stem), np.zeros((4000, 2), dtype=np.float32) + 0.25, 8000)
    section.refresh_work()
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None and section.contents["bass"].peaks is not before,
                    timeout=15000)
    assert section.contents["bass"].peaks.duration < before.duration


def test_the_badge_of_my_part_says_silenced_only_when_muted_and_the_guide_level_when_guide(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    window.work_view.multitrack.set_mine("guitar", True)
    qtbot.waitUntil(lambda: lanes.canvas.mine_track == "guitar", timeout=3000)
    assert lanes.canvas.mine_guide_percent is None
    assert mine_badge_text(lanes.canvas.mine_guide_percent) == "Muted: you play it"
    window.work_view.controller.set_part_mode(PartMode.GUIDE)
    window.work_view.controller.set_guide_level(0.3)
    qtbot.waitUntil(lambda: lanes.canvas.mine_guide_percent == 30, timeout=3000)
    assert mine_badge_text(30) == "Guide, 30 %"
    paint(window)
    window.work_view.controller.set_part_mode(PartMode.MUTED)
    qtbot.waitUntil(lambda: lanes.canvas.mine_guide_percent is None, timeout=3000)


def test_refreshing_the_work_keeps_the_lane_height_and_the_headers(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    section = window.work_view.multitrack
    lanes = multitrack(window)
    lanes.set_lane_height(97)
    before = dict(lanes.headers)
    section.refresh_work()
    QApplication.processEvents()
    assert lanes.lane_height() == 97 and lanes.height_slider.value() == 97
    assert lanes.headers == before and all(lanes.headers[track] is before[track] for track in before)
    assert all(lanes.headers[lane.track].lane is lane for lane in lanes.canvas.lanes)


def test_opening_another_work_resets_the_time_view_the_height_and_follow(qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    lanes.set_following(False)
    lanes.set_lane_height(120)
    lanes.canvas.zoom(4.0)
    assert lanes.canvas.time_view.shown_seconds() < SECONDS - 1
    window.work_view.multitrack.open_work(window.work_view.paths)
    QApplication.processEvents()
    assert lanes.is_following()
    assert lanes.canvas.time_view.seconds == 0.0 and lanes.canvas.time_view.start == 0.0
    assert lanes.lane_height() != 120


def test_choosing_a_part_that_is_not_a_lane_closes_the_open_part(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass"
    view.stage_slots.set_slots([StageSlot("roll", "mix")])
    qtbot.waitUntil(lambda: not view.is_part_open(), timeout=3000)
    assert view.requested_part_track == "" and not view.stage.isVisible()


def test_the_notes_button_of_a_part_without_lane_opens_it_as_a_part(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    del view.multitrack.contents["other"]
    view.show_track_notes("other")
    assert view.requested_part_track == "other" and view.stage.isVisible() and view.stage_slots.slots[0].part == "other"
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open()


def test_open_the_selected_part_and_go_back_to_all_from_shortcuts_and_the_palette(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    QTest.mouseClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 12.0))
    assert multitrack(window).canvas.selected_track == "bass"
    press_shortcut(window, Qt.Key.Key_9, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert view.requested_part_track == "bass" and view.stage.isVisible()
    press_shortcut(window, Qt.Key.Key_8, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert not view.is_part_open()
    run_from_palette(window, "open the selected", "Multitrack: open the selected part")
    assert view.requested_part_track == "bass"


def test_the_source_combos_show_the_open_part_in_the_piano_viewer_and_recover_the_choice(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    click(header(window, "piano").open_button)
    assert view.stage.shown_viewers() == ("piano",)
    chosen = view.source_combo.currentData()
    assert chosen and view.source_combo.isEnabled()
    view.stage_slots.set_slots([StageSlot("piano", "guitar")])
    qtbot.waitUntil(lambda: view.source_combo.currentText() == "Guitar", timeout=3000)
    assert view.compare_combo.currentText() == "Guitar"
    assert not view.source_combo.isEnabled() and not view.compare_check.isEnabled()
    assert view.chosen_source() == chosen
    view.stage_slots.set_slots([StageSlot("piano", "piano")])
    qtbot.waitUntil(lambda: view.source_combo.currentData() == chosen, timeout=3000)
    assert view.source_combo.isEnabled() and view.source_combo.count() == len(view.available_sources)


def test_loop_handles_chords_row_drag_scroll_scrollbar_strip_header_and_the_part_chip_with_real_clicks(
        qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    canvas = lanes.canvas
    lanes.set_following(False)

    # Loop nuevo en la regla; la manija A se arrastra hacia atrás, la B hacia adelante y el cuerpo mueve el loop.
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, ruler_point(window, 8.0))
    QTest.mouseMove(canvas, ruler_point(window, 12.0))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, ruler_point(window, 16.0))
    qtbot.waitUntil(lambda: canvas.loop is not None, timeout=3000)
    start, end = canvas.loop
    y = RULER_BARS_HEIGHT // 2
    x_start = round(canvas.x_of(start)) + 2
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(x_start, y))
    QTest.mouseMove(canvas, QPoint(x_start - 60, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(x_start - 60, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[0] < start - 0.5, timeout=3000)
    assert abs(canvas.loop[1] - end) < 0.3
    start, end = canvas.loop
    x_end = round(canvas.x_of(end)) - 2
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(x_end, y))
    QTest.mouseMove(canvas, QPoint(x_end + 60, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(x_end + 60, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[1] > end + 0.5, timeout=3000)
    assert abs(canvas.loop[0] - start) < 0.3
    start, end = canvas.loop
    middle = round(canvas.x_of((start + end) / 2))
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(middle, y))
    QTest.mouseMove(canvas, QPoint(middle + 80, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(middle + 80, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[0] > start + 0.5, timeout=3000)
    assert abs((canvas.loop[1] - canvas.loop[0]) - (end - start)) < 0.3

    view.controller.clear_loop()
    qtbot.waitUntil(lambda: canvas.loop is None, timeout=3000)

    # Clic en la fila de acordes lleva el cabezal al inicio del acorde.
    lanes.set_chords([ChordSpan(8.0, 12.0, "Am7"), ChordSpan(12.0, 16.0, "C")], find_key("A minor"))
    QApplication.processEvents()
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, QPoint(round(canvas.x_of(14.0)), RULER_BARS_HEIGHT + 4))
    assert abs(view.controller.clock.now() - 12.0) < 0.3

    # Arrastrar el canvas corre la ventana de tiempo.
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    canvas.time_view.start = 6.0
    before = canvas.time_view.start
    point = lane_point(window, "bass", 10.0)
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, point)
    QTest.mouseMove(canvas, point + QPoint(120, 0))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, point + QPoint(120, 0))
    assert canvas.time_view.start < before - 0.1

    # La barra vertical mueve los carriles cuando no entran.
    lanes.set_lane_height(140)
    QApplication.processEvents()
    assert lanes.scroll_bar.maximum() > 0 and canvas.scroll_y == 0
    bar_rect = lanes.scroll_bar.rect()
    QTest.mouseClick(lanes.scroll_bar, LEFT, NO_MODIFIER, QPoint(bar_rect.center().x(), bar_rect.bottom() - 3))
    assert lanes.scroll_bar.value() > 0 and canvas.scroll_y == lanes.scroll_bar.value()
    lanes.set_lane_height(DEFAULT_LANE_HEIGHT)

    # Con una parte abierta, un clic en la cabecera de la franja abre esa parte.
    click(header(window, "piano").open_button)
    assert view.requested_part_track == "piano" and canvas.is_strip
    QTest.mouseClick(header(window, "bass"), LEFT, NO_MODIFIER, QPoint(20, 4))
    assert view.requested_part_track == "bass" and bar(window).part_button.text() == "Bass"

    # El chip Parte de la ruta cambia la parte con un clic en su fila del menú.
    click(bar(window).part_button)
    menu = view.stage_slots.part_menu
    assert menu.isVisible()
    row = menu.rows["guitar"]
    QTest.mouseClick(row, LEFT, NO_MODIFIER, row.rect().center())
    qtbot.waitUntil(lambda: view.requested_part_track == "guitar", timeout=3000)
    assert bar(window).part_button.text() == "Guitar"


def test_the_strip_keeps_mute_solo_and_volume_on_every_lane_with_the_same_mix_as_the_full_lanes(
        qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    assert view.requested_part_track == "piano" and lanes.canvas.is_strip
    bass = header(window, "bass")

    # Cada carril de la franja muestra M, S y un volumen chico dentro de la fila fina, sin vúmetro.
    for track in ("drums", "bass", "guitar", "piano"):
        strip_header = header(window, track)
        assert strip_header.mute_button.isVisible() and strip_header.solo_button.isVisible()
        assert strip_header.volume.isVisible() and not strip_header.volume.meter.isVisible()
        assert strip_header.height() == STRIP_LANE_HEIGHT
        assert strip_header.mute_button.height() < STRIP_LANE_HEIGHT
        assert strip_header.volume.slider.height() < STRIP_LANE_HEIGHT
    assert bass.mute_button.toolTip().startswith("Mute this track")

    # Los clics y el arrastre en la franja cambian la mezcla sin cambiar de parte.
    click(bass.mute_button)
    assert is_muted(window, "bass") and view.requested_part_track == "piano"
    click(header(window, "drums").solo_button)
    assert is_soloed(window, "drums") and view.requested_part_track == "piano"
    drag_slider(header(window, "guitar").volume.slider, 40)
    assert abs(state(window).tracks["guitar"].volume_percent - 40) <= 2 and view.requested_part_track == "piano"

    # Al cerrar la parte, los carriles completos muestran esa misma mezcla.
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not lanes.canvas.is_strip
    assert header(window, "bass").mute_button.isChecked() and header(window, "drums").solo_button.isChecked()
    assert abs(header(window, "guitar").volume.slider.value() - 40) <= 2
    assert header(window, "guitar").volume.meter.isVisible()

    # Y el clic derecho de cada control los reinicia también en la franja.
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    right_click(header(window, "bass").mute_button)
    right_click(header(window, "drums").solo_button)
    right_click(header(window, "guitar").volume.slider)
    assert not is_muted(window, "bass") and not is_soloed(window, "drums")
    assert "guitar" not in state(window).tracks or state(window).tracks["guitar"].volume_percent == 100
    assert header(window, "guitar").volume.slider.value() == 100
