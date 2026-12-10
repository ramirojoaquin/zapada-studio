"""Quality report of the optical reading: texts and reading from score/<source>.report.json."""
from zapada.app.library.import_quality import ImportQuality, read_quality
from zapada.score.score_report import write_report
from zapada.works.work import WorkPaths


def test_there_is_a_warning_only_if_notes_were_cut_and_it_counts_them():
    assert ImportQuality(3, 2, 0).warning() == ""
    warning = ImportQuality(0, 0, 7).warning()
    assert "7" in warning and "0" not in warning
    assert not ImportQuality().has_repairs and ImportQuality(0, 1, 0).has_repairs


def test_the_detail_shows_the_three_numbers():
    detail = ImportQuality(3, 4, 2).detail()
    assert all(number in detail for number in ("3", "4", "2"))


def test_read_quality_reads_the_work_report(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.score_dir.mkdir(parents=True)
    assert read_quality(paths) is None
    write_report(paths.score_report_file("omr"), {"tempo": {"bpm": 120.0, "source": "default"},
                                                  "repair": {"measures_repaired": 3, "tuplets_inferred": 4,
                                                             "tuplets_completed": 0, "notes_cut": 2}})
    assert read_quality(paths) == ImportQuality(3, 4, 2)
    write_report(paths.score_report_file("omr"), {"tempo": {"bpm": 120.0, "source": "default"}, "repair": None})
    assert read_quality(paths) is None
