"""Avance de Audiveris leído de su log (hojas y pasos por hoja)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.pdf2midi import AUDIVERIS_STEPS, AudiverisProgress  # noqa: E402

AUDIVERIS_LOG = """INFO  [ref]                      Book 560  | 2 sheets in /tmp/ref.pdf
INFO  [ref]            StepMonitoring 98   | LOAD
INFO  [ref]                    Grid 12   | something else
INFO  [ref]            StepMonitoring 98   | BINARY
"""


def test_audiveris_progress_counts_sheets_and_steps():
    reader = AudiverisProgress()
    changed = [reader.read_line(line) for line in AUDIVERIS_LOG.splitlines()]
    assert changed == [True, True, False, True]
    assert reader.sheet_count == 2
    assert reader.sheets_done == pytest.approx(2 / len(AUDIVERIS_STEPS))
    for _ in range(len(AUDIVERIS_STEPS) * 3):
        reader.read_line("StepMonitoring 98   | PAGE")
    assert reader.sheets_done == 2.0
