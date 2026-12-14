"""Viewer sweep with real clicks: each part of the work with each viewer of the Viewer menu, drawing the frame of
all the visible viewers at different moments, with no errors in the log and no viewers in an error state."""
from __future__ import annotations

import logging

import pytest
from test_stage_e2e import click_in_popup, english, open_part_menu, open_work_in_part, window  # noqa: F401 (window fixtures)
from test_string_viewers_e2e import choose_viewer, make_strings_work

from zapada.app.ui.gpu import QuadBatch, RhiCanvas
from zapada.works.view_state import STRING_VIEWERS, VIEWERS

pytestmark = pytest.mark.usefixtures("process_pool")

SAMPLE_TIMES = (0.0, 0.6, 1.2, 2.0, 4.0, 9.0)


def pick_part(qtbot, window, track: str) -> None:
    current = window.work_view.stage.shown_viewers()[0]
    click_in_popup(open_part_menu(qtbot, window, current).rows[track])
    qtbot.wait(30)


def paint_shown_canvases(window, moments: tuple[float, ...]) -> list[str]:
    """Draws the frame of each visible viewer at each moment; returns those that ended up in error."""
    failed: list[str] = []
    for canvas in window.work_view.stage.findChildren(RhiCanvas):
        if not canvas.isVisible():
            continue
        for moment in moments:
            clock = getattr(canvas, "clock", None)
            if clock is not None:
                clock.jump(moment)
            canvas.paint_guarded(QuadBatch())
        if canvas._render_error:
            failed.append(f"{type(canvas).__name__}: {canvas._render_error}")
    return failed


def sweep(qtbot, window, caplog, viewers: tuple[str, ...]) -> int:
    view = window.work_view
    swept = 0
    for part in view.stage_slots.parts:
        for viewer in viewers:
            pick_part(qtbot, window, part.track)
            current = view.stage.shown_viewers()[0]
            if current != viewer and view.stage_slots.viewer_menu.action_for(viewer) is not None:
                choose_viewer(qtbot, window, viewer, current)
                qtbot.wait(30)
            assert paint_shown_canvases(window, SAMPLE_TIMES) == [], (part.track, viewer)
            swept += 1
    drawing_errors = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR
                      and not record.getMessage().startswith("No proxy")]
    assert not drawing_errors
    return swept


def test_each_string_viewer_on_each_part_draws_without_errors(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    assert sweep(qtbot, window, caplog, STRING_VIEWERS) > 0


def test_every_viewer_on_each_part_draws_without_errors(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    assert sweep(qtbot, window, caplog, VIEWERS) > 0


def guitar_viewer_over_part(qtbot, window, track: str):
    """Chooses the part and then the guitar viewer, with clicks; returns its canvas."""
    pick_part(qtbot, window, track)
    view = window.work_view
    choose_viewer(qtbot, window, "guitar", view.stage.shown_viewers()[0])
    canvas = view.stage.strings.canvases["guitar"]
    assert canvas.isVisible()
    return canvas


def painted_without_error(canvas, caplog, allowed: str = "No proxy") -> None:
    batch = QuadBatch()
    for _ in range(5):
        assert canvas.paint_guarded(batch)
    assert canvas._render_error == ""
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR
                and not record.getMessage().startswith(("No proxy", allowed))]


def test_the_guitar_says_loading_while_the_notes_of_its_part_are_read(qtbot, window, tmp_path, monkeypatch, caplog):
    import threading

    from zapada.app.work import work_sources

    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    release = threading.Event()
    real_loader = work_sources.load_work_sources

    def slow_loader(requests):
        assert release.wait(20)
        return real_loader(requests)

    monkeypatch.setattr(work_sources, "load_work_sources", slow_loader)
    canvas = guitar_viewer_over_part(qtbot, window, "guitar")
    assert window.work_view.sources_task.is_running
    assert canvas.scene.tuning
    assert canvas.status == "loading"
    assert [text for text, _style in canvas._status_lines()] == ["Loading notes..."]
    painted_without_error(canvas, caplog)
    release.set()
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    assert canvas.status == "" and len(canvas.scene.notes) > 0
    painted_without_error(canvas, caplog)


def test_the_guitar_says_it_could_not_load_if_the_reading_fails(qtbot, window, tmp_path, monkeypatch, caplog):
    from zapada.app.work import work_sources

    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")

    def failing_loader(requests):
        raise OSError("disk missing")

    monkeypatch.setattr(work_sources, "load_work_sources", failing_loader)
    canvas = guitar_viewer_over_part(qtbot, window, "guitar")
    qtbot.waitUntil(lambda: canvas.status == "failed", timeout=15000)
    assert [text for text, _style in canvas._status_lines()] == ["Could not load the notes."]
    painted_without_error(canvas, caplog, allowed="Failed in the background")


def test_the_guitar_says_the_part_has_no_notes_only_when_it_really_has_none(qtbot, window, tmp_path, caplog):
    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    canvas = guitar_viewer_over_part(qtbot, window, "other")
    assert canvas.status == "no-notes"
    assert canvas._status_lines()[0][0] == "This part has no guitar notes."
    painted_without_error(canvas, caplog)
