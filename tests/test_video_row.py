"""The top row of the work area: where the video goes beside the multitrack, how wide it is by default, what a saved
share does and when it stacks above the multitrack."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QWidget

from zapada.app.work.video_row import MAX_DEFAULT_VIDEO_SHARE, MIN_LEAD_WIDTH, MIN_VIDEO_WIDTH, STACK_WIDTH, VideoRow


@pytest.fixture
def row(qtbot) -> VideoRow:
    video = QWidget()
    lead = QWidget()
    row = VideoRow(video)
    row.set_lead(lead)
    qtbot.addWidget(row)
    row.resize(1400, 400)
    row.show()
    qtbot.waitExposed(row)
    return row


def test_the_video_takes_the_width_of_its_ratio_at_the_height_of_the_row(row):
    row.resize(1800, 400)
    row.set_aspect_ratio(16, 9)
    lead, video = row.sizes()
    assert row.is_beside() and row.widget(1) is row.video
    assert video == round(400 * 16 / 9) and lead > video


def test_the_video_never_takes_more_than_half_of_the_row_by_default(row):
    row.resize(1600, 800)
    video = row.sizes()[1]
    assert video == pytest.approx((1600 - row.handleWidth()) * MAX_DEFAULT_VIDEO_SHARE, abs=1)


def test_a_share_wins_and_leaves_the_multitrack_its_minimum(row):
    row.set_width_share(0.3)
    assert row.sizes()[1] == pytest.approx((1400 - row.handleWidth()) * 0.3, abs=1)
    row.set_width_share(0.95)
    assert row.sizes()[0] >= MIN_LEAD_WIDTH
    row.set_width_share(0.01)
    assert row.sizes()[1] == MIN_VIDEO_WIDTH


def test_moving_the_handle_remembers_the_share_and_a_reset_forgets_it(row, qtbot):
    row.set_aspect_ratio(16, 9)
    default_video = row.sizes()[1]
    row.setSizes([700, 698])
    with qtbot.waitSignal(row.width_share_changed):
        row.splitterMoved.emit(700, 1)
    assert row.width_share == pytest.approx(698 / 1398, abs=0.01)
    with qtbot.waitSignal(row.width_share_changed):
        row.handle_reset_requested.emit(1)
    assert row.width_share is None and row.sizes()[1] == default_video


def test_under_the_stack_width_the_video_goes_above_the_multitrack_and_comes_back(row):
    row.resize(STACK_WIDTH - 40, 700)
    assert row.is_stacked() and not row.is_beside()
    assert row.widget(0) is row.video
    video, lead = row.sizes()
    assert video <= (700 - row.handleWidth()) * MAX_DEFAULT_VIDEO_SHARE + 1 and lead > 0
    row.resize(1400, 400)
    assert row.is_beside() and row.widget(1) is row.video


def test_a_stacked_row_never_remembers_a_share(row):
    row.resize(STACK_WIDTH - 40, 700)
    row.splitterMoved.emit(100, 1)
    assert row.width_share is None


def test_without_the_video_the_multitrack_takes_the_whole_row(row, qtbot):
    row.video.hide()
    assert not row.is_beside()
    qtbot.waitUntil(lambda: row.lead.width() == row.width(), timeout=2000)
