"""Adapter of the practice history: measures the time the work plays and saves it in spans in practice.json."""
from datetime import date, timedelta

from PySide6.QtCore import QObject, Signal

from zapada.app.work.practice_journal import PracticeJournal
from zapada.works.markers import MarkersData, SavedLoop, build_markers_document, parse_markers_document
from zapada.works.practice_log import PracticeEntry, read_practice_file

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


def test_the_tolerance_of_a_loop_round_trips_in_markers_json():
    journal_data = MarkersData(loops=[SavedLoop("l-1", 1.0, 2.0, "a", tolerance_ms=45),
                                      SavedLoop("l-2", 3.0, 4.0, "b")])
    document = build_markers_document(journal_data)
    assert document["loops"][0]["tolerance_ms"] == 45
    assert "tolerance_ms" not in document["loops"][1]
    read_back = parse_markers_document(document)
    assert [loop.tolerance_ms for loop in read_back.loops] == [45, None]


def test_the_history_adds_only_the_playing_time_and_saves_it(tmp_path):
    controller = FakeController()
    work_clock = FakeClock()
    journal = PracticeJournal(controller, FakeWaitSession(), today=lambda: HOY, clock=work_clock)
    path = tmp_path / "Transcripcion" / "practice.json"
    journal.open(path)
    controller.clock.is_playing = True
    journal.tick()
    work_clock.now = 10.0
    journal.tick()
    controller.clock.is_playing = False
    work_clock.now = 25.0
    journal.tick()
    assert journal.total_seconds() == 10.0
    journal.close()
    assert read_practice_file(path).entries == [PracticeEntry(HOY, 10.0, controller.speed_percent, None, 0, 0, 0, 0)]


def test_the_streak_and_the_week_come_from_the_saved_history(tmp_path):
    controller = FakeController()
    journal = PracticeJournal(controller, FakeWaitSession(), today=lambda: HOY, clock=FakeClock())
    journal.data.entries = [PracticeEntry(HOY - timedelta(days=days), 60.0, 100, None) for days in (0, 1, 2, 9)]
    assert journal.day_streak() == 3 and journal.week_seconds() == 180.0 and journal.total_seconds() == 240.0
    journal.clear_history()
    assert journal.total_seconds() == 0.0
