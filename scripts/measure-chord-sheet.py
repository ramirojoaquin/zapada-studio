"""Cost of the chord sheet (COMP-14) with a synthetic work the size of a long song.

Measures, without an on-screen window (offscreen), how long it takes to build the sheet, split the rows, paint a frame,
follow playback, write the text, the ChordPro and the PDF, and how much RAM it adds. Usage:

    QT_QPA_PLATFORM=offscreen uv run python scripts/measure-chord-sheet.py [duration in seconds] [verses]
"""
from __future__ import annotations

import resource
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import QApplication

from zapada.app.dialogs.chord_sheet_dialog import ChordSheetDialog, SheetSource
from zapada.chords.document import ChordSegment
from zapada.lyrics.timeline import LyricLine, TimedSyllable
from zapada.score.harmony import find_key
from zapada.structure.document import Section

SYLLABLES_PER_VERSE = 8
REPEATS = 20
CHORD_SECONDS = 2.0
BAR_SECONDS = 2.0


def make_source(duration: float, verse_count: int) -> SheetSource:
    verse_seconds = duration / verse_count
    lyric_lines = []
    for index in range(verse_count):
        start = index * verse_seconds
        step = verse_seconds * 0.9 / SYLLABLES_PER_VERSE
        syllables = tuple(TimedSyllable(f"la{number}", start + number * step, start + (number + 1) * step,
                                        number % 2 == 0, False) for number in range(SYLLABLES_PER_VERSE))
        lyric_lines.append(LyricLine(syllables[0].start, syllables[-1].end, syllables))
    symbols = [("C", 0, ""), ("Am", 9, "m"), ("F", 5, ""), ("G", 7, "")]
    chords = [ChordSegment(index * CHORD_SECONDS, (index + 1) * CHORD_SECONDS, symbols[index % 4][0],
                           symbols[index % 4][1], None, symbols[index % 4][2])
              for index in range(int(duration / CHORD_SECONDS))]
    kinds = ["verse", "chorus"]
    sections = [Section(start, min(start + 30.0, duration), kinds[index % 2], chr(65 + index % 2), 0)
                for index, start in enumerate(range(0, int(duration), 30))]
    bar_starts = [index * BAR_SECONDS for index in range(int(duration / BAR_SECONDS) + 1)]
    return SheetSource("Obra de prueba", lyric_lines, chords, sections, bar_starts, find_key("C major"))


def time_it(action: Callable[[], object]) -> tuple[float, float]:
    """Median and p95 in milliseconds of `REPEATS` runs."""
    durations = []
    for _ in range(REPEATS):
        started = time.perf_counter()
        action()
        durations.append((time.perf_counter() - started) * 1000.0)
    durations.sort()
    return statistics.median(durations), durations[int(len(durations) * 0.95) - 1]


def peak_megabytes() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def main() -> None:
    duration = float(sys.argv[1]) if len(sys.argv) > 1 else 306.0
    verse_count = int(sys.argv[2]) if len(sys.argv) > 2 else 48
    application = QApplication.instance() or QApplication(sys.argv)
    base_megabytes = peak_megabytes()
    source = make_source(duration, verse_count)
    dialog = ChordSheetDialog()
    dialog.resize(900, 700)
    dialog.show()
    application.processEvents()
    dialog.position_provider = lambda: 100.0
    cpu_started = time.process_time()
    results = {
        "build the sheet (set_source)": time_it(lambda: dialog.set_source(source)),
        "split the rows": time_it(dialog.canvas.refresh),
        "paint a frame": time_it(lambda: dialog.canvas.grab()),
        "follow playback (no verse change)": time_it(dialog.follow_playback),
        "plain text": time_it(dialog.text_of_sheet),
        "ChordPro": time_it(dialog.chordpro_of_sheet),
    }
    with tempfile.TemporaryDirectory() as folder:
        pdf_path = Path(folder) / "sheet.pdf"
        results["export PDF"] = time_it(lambda: dialog.export_pdf(pdf_path))
        pdf_kilobytes = pdf_path.stat().st_size / 1024.0
    rows = len(dialog.canvas.sheet_layout.rows)
    print(f"work: {duration:.0f} s, {verse_count} verses, {rows} rows, PDF of {pdf_kilobytes:.0f} KB")
    for name, (median, p95) in results.items():
        print(f"{name}: median {median:.2f} ms, p95 {p95:.2f} ms")
    print(f"Total CPU of the measurement: {time.process_time() - cpu_started:.2f} s")
    print(f"Peak RAM: {peak_megabytes():.0f} MB (before opening the sheet: {base_megabytes:.0f} MB)")
    dialog.close()


if __name__ == "__main__":
    main()
