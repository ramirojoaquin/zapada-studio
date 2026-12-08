"""Adaptador del historial de práctica: mide el tiempo que suena la obra y lo guarda por tramos en practice.json."""
from datetime import date, timedelta

from PySide6.QtCore import QObject, Signal

from zapada.app.work.markers_store import MarkersData, SavedLoop, build_markers_document, parse_markers_document
from zapada.app.work.practice_journal import PracticeJournal
from zapada.app.work.practice_log import PracticeEntry, read_practice_file

HOY = date(2026, 12, 8)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeClockState:
    is_playing = False


class FakeController(QObject):
    pause_changed = Signal(bool)
    loop_changed = Signal(object, object)
    speed_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.clock = FakeClockState()
        self.speed_percent = 100
        self.loop_start = None
        self.loop_end = None

    def is_counting_in(self) -> bool:
        return False


class FakeWaitSession(QObject):
    changed = Signal()

    def stats(self):
        from zapada.app.work.wait_mode import Stats

        return Stats()


def test_la_tolerancia_de_un_loop_hace_ida_y_vuelta_en_markers_json():
    datos = MarkersData(loops=[SavedLoop("l-1", 1.0, 2.0, "a", tolerance_ms=45), SavedLoop("l-2", 3.0, 4.0, "b")])
    documento = build_markers_document(datos)
    assert documento["loops"][0]["tolerance_ms"] == 45
    assert "tolerance_ms" not in documento["loops"][1]
    leido = parse_markers_document(documento)
    assert [loop.tolerance_ms for loop in leido.loops] == [45, None]


def test_el_historial_suma_solo_el_tiempo_que_suena_y_lo_guarda(tmp_path):
    controller = FakeController()
    reloj = FakeClock()
    diario = PracticeJournal(controller, FakeWaitSession(), today=lambda: HOY, clock=reloj)
    ruta = tmp_path / "Transcripcion" / "practice.json"
    diario.open(ruta)
    controller.clock.is_playing = True
    diario.tick()
    reloj.now = 10.0
    diario.tick()
    controller.clock.is_playing = False
    reloj.now = 25.0
    diario.tick()
    assert diario.total_seconds() == 10.0
    diario.close()
    assert read_practice_file(ruta).entries == [PracticeEntry(HOY, 10.0, controller.speed_percent, None, 0, 0, 0, 0)]


def test_la_racha_y_la_semana_salen_del_historial_guardado(tmp_path):
    controller = FakeController()
    diario = PracticeJournal(controller, FakeWaitSession(), today=lambda: HOY, clock=FakeClock())
    diario.data.entries = [PracticeEntry(HOY - timedelta(days=dias), 60.0, 100, None) for dias in (0, 1, 2, 9)]
    assert diario.day_streak() == 3 and diario.week_seconds() == 180.0 and diario.total_seconds() == 240.0
    diario.clear_history()
    assert diario.total_seconds() == 0.0
