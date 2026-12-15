"""When a group of tracks shows as its children: the person's two settings and the rules that apply them. Standard
library only, so the app, the CLI steps and the engines can all read it.

- Split threshold (`split_threshold_percent`, 70 by default): a family (Winds, Brass, Strings) shows as its instruments
  when they explain at least that share of its sound (`subdivision.explained` in curation.json), level by level.
- Split mode: `split-automatically` (the default) applies the threshold; `ask-once` keeps every family whole until the
  person answers one question per work (the answer is saved as `split` or `join` decisions); `keep-together` keeps
  them whole and only the manual Split divides them. A `split` or `join` decision on a work always wins.
- Lines of a section (Trumpet 1, 2): they show as tracks when every line is clean and the mode splits automatically;
  otherwise on demand (`split`).

The app keeps both settings (Settings, "Tracks") and passes them in-process to the readers (`GroupingSettings`); for
the CLI steps it writes them into the environment of every engine process (`grouping_environment`), where
`read_grouping_settings` reads them. Contract in docs/formats.md ("Track tree").
"""
from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass

SPLIT_AUTOMATICALLY = "split-automatically"
ASK_ONCE = "ask-once"
KEEP_TOGETHER = "keep-together"
SPLIT_MODES = (SPLIT_AUTOMATICALLY, ASK_ONCE, KEEP_TOGETHER)
DEFAULT_SPLIT_MODE = SPLIT_AUTOMATICALLY
# The share of a family its children must explain to show as them: the curation's `explained_min` measured on the
# reference works (docs/formats.md, "Curation").
DEFAULT_SPLIT_THRESHOLD_PERCENT = 70
MIN_SPLIT_THRESHOLD_PERCENT = 0
MAX_SPLIT_THRESHOLD_PERCENT = 100
SPLIT_THRESHOLD_ENV = "ZAPADA_SPLIT_THRESHOLD"
SPLIT_MODE_ENV = "ZAPADA_SPLIT_MODE"
# Decisions of curation.json that split or join one group (`user_decisions`).
SPLIT_DECISION = "split"
JOIN_DECISION = "join"
# A group shows as its children only with at least this many of them (fewer: the child takes its place).
MIN_GROUP_CHILDREN = 2


@dataclass(frozen=True)
class GroupingSettings:
    """The person's two settings. A value out of range is a programming error (ValueError): the app validates what it
    reads and the environment reader falls back to the defaults."""

    split_threshold_percent: int = DEFAULT_SPLIT_THRESHOLD_PERCENT
    split_mode: str = DEFAULT_SPLIT_MODE

    def __post_init__(self) -> None:
        if not MIN_SPLIT_THRESHOLD_PERCENT <= self.split_threshold_percent <= MAX_SPLIT_THRESHOLD_PERCENT:
            raise ValueError(f"split threshold out of range: {self.split_threshold_percent}")
        if self.split_mode not in SPLIT_MODES:
            raise ValueError(f"unknown split mode {self.split_mode!r}")

    @property
    def split_threshold(self) -> float:
        return self.split_threshold_percent / 100.0


DEFAULT_GROUPING = GroupingSettings()


def read_grouping_settings(environ: Mapping[str, str] | None = None) -> GroupingSettings:
    """The settings an engine process received; a missing or invalid value counts as its default."""
    environ = os.environ if environ is None else environ
    mode = environ.get(SPLIT_MODE_ENV, DEFAULT_SPLIT_MODE)
    try:
        percent = int(environ.get(SPLIT_THRESHOLD_ENV, DEFAULT_SPLIT_THRESHOLD_PERCENT))
    except ValueError:
        percent = DEFAULT_SPLIT_THRESHOLD_PERCENT
    if not MIN_SPLIT_THRESHOLD_PERCENT <= percent <= MAX_SPLIT_THRESHOLD_PERCENT:
        percent = DEFAULT_SPLIT_THRESHOLD_PERCENT
    return GroupingSettings(percent, mode if mode in SPLIT_MODES else DEFAULT_SPLIT_MODE)


def grouping_environment(settings: GroupingSettings) -> dict[str, str]:
    """The variables the app puts in an engine process for these settings."""
    return {SPLIT_THRESHOLD_ENV: str(settings.split_threshold_percent), SPLIT_MODE_ENV: settings.split_mode}


def is_split_by_rule(explained: float | None, child_count: int, settings: GroupingSettings) -> bool:
    """R4: the family's children explain at least the threshold of its sound (`explained` None: the curation did not
    measure it, a family with fewer than 2 children)."""
    return explained is not None and child_count >= MIN_GROUP_CHILDREN and explained >= settings.split_threshold


def is_family_split(decision: str | None, explained: float | None, child_count: int,
                    settings: GroupingSettings) -> bool:
    """Whether a family shows as its children: the person's decision on it, otherwise the rule in the mode
    `split-automatically` (the other two modes keep it whole until the person decides). A split family left with a
    single child shows as that child (the reader promotes it)."""
    if decision == SPLIT_DECISION:
        return child_count >= 1
    if decision == JOIN_DECISION:
        return False
    return settings.split_mode == SPLIT_AUTOMATICALLY and is_split_by_rule(explained, child_count, settings)


def are_lines_split(decision: str | None, clean_lines: Collection[bool], settings: GroupingSettings) -> bool:
    """R5: whether a section shows as its lines: the person's decision, otherwise automatically when it has 2 or more
    lines, all of them clean, and the mode splits automatically."""
    if decision == SPLIT_DECISION:
        return True
    if decision == JOIN_DECISION:
        return False
    return (settings.split_mode == SPLIT_AUTOMATICALLY and len(clean_lines) >= MIN_GROUP_CHILDREN
            and all(clean_lines))
