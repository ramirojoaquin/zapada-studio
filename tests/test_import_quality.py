"""Informe de calidad de la lectura óptica: textos y lectura desde score/<fuente>.report.json."""
from zapada.app.library.import_quality import ImportQuality, read_quality
from zapada.score.score_report import write_report
from zapada.works.work import WorkPaths


def test_hay_aviso_solo_si_se_cortaron_notas():
    assert ImportQuality(3, 2, 0).warning() == ""
    assert "5" in ImportQuality(5, 0, 1).warning()
    assert not ImportQuality().has_repairs and ImportQuality(0, 1, 0).has_repairs


def test_el_detalle_muestra_los_tres_numeros():
    detail = ImportQuality(3, 4, 2).detail()
    assert all(number in detail for number in ("3", "4", "2"))


def test_read_quality_lee_el_informe_de_la_obra(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.score_dir.mkdir(parents=True)
    assert read_quality(paths) is None
    write_report(paths.score_report_file("omr"), {"tempo": {"bpm": 120.0, "source": "default"},
                                                  "repair": {"measures_repaired": 3, "tuplets_inferred": 4,
                                                             "tuplets_completed": 0, "notes_cut": 2}})
    assert read_quality(paths) == ImportQuality(3, 4, 2)
    write_report(paths.score_report_file("omr"), {"tempo": {"bpm": 120.0, "source": "default"}, "repair": None})
    assert read_quality(paths) is None
