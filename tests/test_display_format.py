"""The one rule for the times and percentages the interface shows."""
from zapada.app.ui.display_format import format_clock, format_percent


def test_format_clock_rounds_to_the_nearest_second():
    assert format_clock(5) == "0:05"
    assert format_clock(192.4) == "3:12"
    assert format_clock(59.6) == "1:00"


def test_format_clock_shows_hours_only_when_there_are_any():
    assert format_clock(3599.4) == "59:59"
    assert format_clock(3723) == "1:02:03"


def test_format_clock_never_goes_negative():
    assert format_clock(-3) == "0:00"


def test_format_percent_rounds_and_stays_between_0_and_100():
    assert format_percent(0.444) == "44%"
    assert format_percent(0.449) == "45%"
    assert format_percent(-0.2) == "0%" and format_percent(1.3) == "100%"
