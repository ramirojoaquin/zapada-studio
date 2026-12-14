"""Times and percentages as the interface shows them: one rule each, so the same value never reads differently in
two places."""
from __future__ import annotations


def format_clock(seconds: float) -> str:
    """1:05, 12:40 or 1:02:03, rounded to the nearest second (digits without units: it goes with a tabular font)."""
    whole = max(0, round(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def percent_of(fraction: float) -> int:
    """0 to 100, rounded to the nearest whole: one rule, so the same job never reads 44% in one place and 45% in
    another."""
    return round(max(0.0, min(1.0, fraction)) * 100)


def format_percent(fraction: float) -> str:
    return f"{percent_of(fraction)}%"
