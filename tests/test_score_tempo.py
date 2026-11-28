"""Tempo de una partitura importada: marca de metrónomo, palabra de tempo, 120 por omisión y cambio desde la app."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.tempo_marking import choose_tempo, tempo_from_word  # noqa: E402
from piano_lab.errors import CodedError  # noqa: E402
from piano_lab.score_report import measures_repaired, notes_cut, read_report, report_path, write_report  # noqa: E402

NOTES = "".join("<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>"
                for _ in range(4))


def write_score(path: Path, direction: str = "", header: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">{header}'
        '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
        '<part id="P1"><measure number="1"><attributes><divisions>1</divisions>'
        '<time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        f'{direction}{NOTES}</measure></part></score-partwise>', encoding="utf-8")
    return path


def metronome(unit: str, per_minute: int, dots: int = 0) -> str:
    return (f"<direction><direction-type><metronome><beat-unit>{unit}</beat-unit>{'<beat-unit-dot/>' * dots}"
            f"<per-minute>{per_minute}</per-minute></metronome></direction-type></direction>")


def test_metronome_mark_wins_over_a_tempo_word(tmp_path):
    score = write_score(tmp_path / "score.musicxml", metronome("quarter", 84), "<movement-title>Allegro</movement-title>")
    choice = choose_tempo(score)
    assert (choice.bpm, choice.source) == (84, "metronome")


def test_metronome_in_other_units_is_converted_to_quarter_notes(tmp_path):
    assert choose_tempo(write_score(tmp_path / "a.musicxml", metronome("half", 60))).bpm == 120
    assert choose_tempo(write_score(tmp_path / "b.musicxml", metronome("quarter", 60, dots=1))).bpm == 90
    assert choose_tempo(write_score(tmp_path / "c.musicxml", metronome("eighth", 120))).bpm == 60


def test_sound_tempo_counts_as_a_metronome_mark(tmp_path):
    score = write_score(tmp_path / "score.musicxml", '<direction><sound tempo="72"/></direction>')
    assert (choose_tempo(score).bpm, choose_tempo(score).source) == (72, "metronome")


@pytest.mark.parametrize("text, bpm, word", [
    ("Adagio sostenuto", 55, "adagio"),
    ("ALLEGRO", 138, "allegro"),
    ("Allegro moderato", 118, "allegro moderato"),
    ("Presto agitato", 184, "presto"),
    ("Prestissimo", 200, "prestissimo"),
])
def test_a_tempo_word_maps_to_the_midpoint_of_its_range(text, bpm, word):
    choice = tempo_from_word(text)
    assert (choice.bpm, choice.word, choice.source) == (bpm, word, "word")


def test_text_without_a_tempo_word_has_no_choice():
    assert tempo_from_word("Sonata quasi una Fantasia") is None


def test_tempo_word_is_found_in_the_title_or_credit_fields(tmp_path):
    header = "<movement-title>Adagio sostenuto</movement-title>"
    choice = choose_tempo(write_score(tmp_path / "score.musicxml", header=header))
    assert (choice.bpm, choice.source) == (55, "word")
    credit = '<credit><credit-words>Andante</credit-words></credit>'
    assert choose_tempo(write_score(tmp_path / "other.musicxml", header=credit)).bpm == 82


def test_without_metronome_or_word_the_tempo_is_120(tmp_path):
    choice = choose_tempo(write_score(tmp_path / "score.musicxml"))
    assert (choice.bpm, choice.source) == (120, "default")


def test_report_round_trip_and_counters(tmp_path):
    path = report_path(tmp_path / "score" / "omr.musicxml")
    assert path.name == "omr.report.json" and read_report(path) == {}
    write_report(path, {"tempo": {"bpm": 55.0, "source": "word"},
                        "repair": {"measures_repaired": 3, "tuplets_inferred": 4, "tuplets_completed": 0,
                                   "notes_cut": 2}})
    report = read_report(path)
    assert measures_repaired(report) == 3 and notes_cut(report) == 2
    assert notes_cut({"repair": None}) == 0


def make_work(tmp_path: Path, direction: str = "", header: str = "") -> Path:
    work = tmp_path / "work"
    write_score(work / "Transcripcion" / "score" / "omr.musicxml", direction, header)
    (work / "Transcripcion" / "obra.json").write_text("{}", encoding="utf-8")
    return work


def last_end(work: Path) -> float:
    notes = json.loads((work / "Transcripcion" / "midi" / "omr.notes.json").read_text(encoding="utf-8"))["notes"]
    return max(note["end"] for note in notes)


def test_write_midi_uses_the_tempo_word_and_set_tempo_overrides_it(tmp_path):
    pytest.importorskip("music21")
    from omr_tools.paths import resolve_omr_outputs
    from omr_tools.pdf2midi import write_midi_and_notes
    from omr_tools.set_tempo import set_tempo
    from piano_lab.progress import ProgressReporter

    work = make_work(tmp_path, header="<movement-title>Largo</movement-title>")
    outputs = resolve_omr_outputs(work / "Transcripcion", "omr", is_work_folder=True)
    summary = write_midi_and_notes(outputs.musicxml, outputs, "omr")
    assert (summary["tempo"].bpm, summary["tempo"].source) == (53, "word")
    assert last_end(work) == pytest.approx(4 * 60 / 53, abs=0.02)
    write_report(report_path(outputs.musicxml), {"tempo": summary["tempo"].to_report(), "repair": {"notes_cut": 1}})

    assert set_tempo(work, 60, ProgressReporter(stream=open("/dev/null", "w"))) == "omr"
    assert last_end(work) == pytest.approx(4.0, abs=0.02)
    report = read_report(report_path(outputs.musicxml))
    assert report["tempo"] == {"bpm": 60.0, "source": "manual"} and report["repair"] == {"notes_cut": 1}


def test_set_tempo_rejects_a_tempo_out_of_range(tmp_path):
    pytest.importorskip("music21")
    from omr_tools.set_tempo import set_tempo
    from piano_lab.progress import ProgressReporter

    work = make_work(tmp_path)
    with pytest.raises(CodedError) as error:
        set_tempo(work, 900, ProgressReporter(stream=open("/dev/null", "w")))
    assert error.value.info.code == "tempo-out-of-range"
