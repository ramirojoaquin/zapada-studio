"""Textos del informe de calidad de una partitura leída de una imagen (score/<fuente>.report.json): cuántos compases
reparó la lectura óptica, cuántos tresillos infirió y cuántas notas tuvo que descartar."""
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
        """Una línea con los tres números, para el detalle del paso de importación."""
        return QCoreApplication.translate(
            "ImportQuality", "Optical reading: {measures} measures repaired, {tuplets} tuplets inferred, "
                             "{notes} notes cut").format(
            measures=self.measures_repaired, tuplets=self.tuplets_inferred, notes=self.notes_cut)

    def warning(self) -> str:
        """El aviso cuando se cortaron notas (la partitura puede no sonar como la impresa); vacío si no."""
        if self.notes_cut == 0:
            return ""
        return QCoreApplication.translate(
            "ImportQuality", "The optical reading corrected {count} measures; check the score.").format(
            count=self.measures_repaired)


def read_quality(paths: WorkPaths) -> ImportQuality | None:
    """La calidad de la lectura óptica de la obra; None si no es una partitura leída de una imagen."""
    report = read_report(paths.score_report_file(pipeline.imported_score_source(paths)))
    if not report.get("repair"):
        return None
    return ImportQuality(measures_repaired(report), int(report["repair"].get("tuplets_inferred", 0)), notes_cut(report))
