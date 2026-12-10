"""Texts of the quality report of a score read from an image (score/<source>.report.json): how many measures the
optical reading repaired, how many tuplets it inferred and how many notes it had to drop."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication

from zapada.score.score_report import measures_repaired, notes_cut, read_report
from zapada.works import pipeline
from zapada.works.work import WorkPaths


@dataclass(frozen=True)
class ImportQuality:
    measures_repaired: int = 0
    tuplets_inferred: int = 0
    notes_cut: int = 0

    @property
    def has_repairs(self) -> bool:
        return self.measures_repaired > 0 or self.tuplets_inferred > 0 or self.notes_cut > 0

    def detail(self) -> str:
        """One line with the three numbers, for the detail of the import step."""
        return QCoreApplication.translate(
            "ImportQuality", "Optical reading: {measures} measures repaired, {tuplets} tuplets inferred, "
                             "{notes} notes cut").format(
            measures=self.measures_repaired, tuplets=self.tuplets_inferred, notes=self.notes_cut)

    def warning(self) -> str:
        """The warning when notes were cut (the score may not sound like the printed one); empty otherwise. It names
        what triggers it, the notes cut, and not the measures repaired, which can be zero."""
        if self.notes_cut == 0:
            return ""
        return QCoreApplication.translate(
            "ImportQuality", "The optical reading cut {count} notes; check the score.").format(count=self.notes_cut)


def read_quality(paths: WorkPaths) -> ImportQuality | None:
    """The quality of the work's optical reading; None if it is not a score read from an image."""
    report = read_report(paths.score_report_file(pipeline.imported_score_source(paths)))
    if not report.get("repair"):
        return None
    return ImportQuality(measures_repaired(report), int(report["repair"].get("tuplets_inferred", 0)), notes_cut(report))
