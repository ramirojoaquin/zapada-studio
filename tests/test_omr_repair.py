"""Tests of the Audiveris MusicXML repair: inferred measure, trimmed voices and voices normalized for MuseScore."""
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

from omr_tools.musicxml_repair import infer_measure_lengths, meter_for_length, read_measure, repair_musicxml

FULL_4 = Fraction(1)
FULL_6_4 = Fraction(3, 2)


def make_note(duration: int, voice: str = "1", staff: str = "1", chord: bool = False) -> str:
    chord_tag = "<chord/>" if chord else ""
    return (f"<note>{chord_tag}<pitch><step>C</step><octave>4</octave></pitch><duration>{duration}</duration>"
            f"<voice>{voice}</voice><type>quarter</type><staff>{staff}</staff></note>")


def make_score(measures: list[str], first_time: str = "<time><beats>4</beats><beat-type>4</beat-type></time>") -> str:
    body = ""
    for index, notes in enumerate(measures, start=1):
        attributes = (f"<attributes><divisions>12</divisions>{first_time}<staves>2</staves></attributes>"
                      if index == 1 else "")
        body += f'<measure number="{index}">{attributes}{notes}</measure>'
    return f'<score-partwise version="4.0"><part-list/><part id="P1">{body}</part></score-partwise>'


def test_read_measure_places_notes_with_backup_and_forward():
    measure = ET.fromstring(
        "<measure>" + make_note(24) + "<backup><duration>24</duration></backup>"
        "<forward><duration>12</duration><voice>2</voice><staff>1</staff></forward>" + make_note(12, voice="2")
        + "</measure>"
    )
    content = read_measure(measure, 12)
    assert [(event.voice, event.start, event.duration) for event in content.events] == [("1", 0, 24), ("2", 12, 12)]
    assert content.voice_ends() == {("1", "1"): 24, ("1", "2"): 24}


def test_chord_notes_stay_with_their_first_note():
    measure = ET.fromstring("<measure>" + make_note(12) + make_note(12, chord=True) + make_note(12) + "</measure>")
    content = read_measure(measure, 12)
    assert len(content.events) == 2
    assert len(content.events[0].elements) == 2


def test_longer_meter_is_adopted_when_voices_agree_and_short_measures_do_not_undo_it():
    ends = ([[FULL_4, FULL_4]] * 3 + [[FULL_6_4, FULL_6_4, FULL_6_4]] * 4 + [[Fraction(27, 16), FULL_6_4, FULL_6_4]]
            + [[FULL_4, FULL_4]] * 12)
    lengths = infer_measure_lengths(ends, [FULL_4] + [None] * 19)
    assert lengths == [FULL_4] * 3 + [FULL_6_4] * 17


def test_shorter_meter_needs_the_explicit_symbol_read_by_audiveris():
    ends = [[FULL_6_4, FULL_6_4, FULL_6_4]] * 4 + [[FULL_4, FULL_4]] * 4
    assert infer_measure_lengths(ends, [None] * 8) == [FULL_6_4] * 8
    assert infer_measure_lengths(ends, [None] * 4 + [FULL_4] + [None] * 3) == [FULL_6_4] * 4 + [FULL_4] * 4


def test_an_isolated_deviation_is_a_rhythm_error_not_a_meter_change():
    ends = [[FULL_4, FULL_4]] * 3 + [[FULL_6_4, FULL_6_4]] + [[FULL_4, FULL_4]] * 3
    assert infer_measure_lengths(ends, [FULL_4] + [None] * 6) == [FULL_4] * 7


def test_longer_voice_from_a_rhythm_error_does_not_win_the_vote():
    ends = [[FULL_4, FULL_4, Fraction(9, 8)]] * 2
    assert infer_measure_lengths(ends, [None, None]) == [FULL_4, FULL_4]


FULL_7_8 = Fraction(7, 8)
FULL_3_4 = Fraction(3, 4)


def test_seven_eight_is_a_candidate_even_when_audiveris_read_three_four():
    ends = [[FULL_7_8, FULL_7_8]] * 40
    assert infer_measure_lengths(ends, [FULL_3_4] + [None] * 39) == [FULL_7_8] * 40


def test_seven_eight_repair_keeps_every_note(tmp_path):
    eighth = ("<note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration>"
              "<voice>1</voice><type>eighth</type><staff>1</staff></note>")
    source = tmp_path / "in.musicxml"
    left = eighth.replace("<staff>1</staff>", "<staff>2</staff>").replace("<voice>1</voice>", "<voice>5</voice>")
    measure = eighth * 7 + "<backup><duration>42</duration></backup>" + left * 7
    source.write_text(make_score([measure] * 40, "<time><beats>3</beats><beat-type>4</beat-type></time>"))
    report = repair_musicxml(source, tmp_path / "out.musicxml")
    assert report.events_dropped == 0
    assert report.meters == [(1, "7/8")]


def test_meter_for_length_prefers_the_declared_denominator():
    assert meter_for_length(Fraction(3, 4), (6, 8)) == (6, 8)
    assert meter_for_length(Fraction(3, 2), (4, 4)) == (6, 4)
    assert meter_for_length(Fraction(9, 8), None) == (9, 8)


def test_repair_writes_six_four_and_trims_voices_that_overflow(tmp_path):
    lower_voice = "".join(make_note(24, "5", "2") for _ in range(3))
    full_6_4 = "".join(make_note(12) for _ in range(6)) + "<backup><duration>72</duration></backup>" + lower_voice
    overflowing = ("".join(make_note(12) for _ in range(6)) + make_note(6) + "<backup><duration>78</duration></backup>"
                   + lower_voice)
    source = tmp_path / "in.musicxml"
    source.write_text(make_score([full_6_4] * 3 + [overflowing] + [full_6_4] * 3, first_time=""))
    target = tmp_path / "out.musicxml"
    report = repair_musicxml(source, target)
    assert report.meters == [(1, "6/4")]
    assert report.events_dropped == 1
    repaired = ET.parse(target).getroot()
    measure = repaired.find("part").findall("measure")[3]
    durations = [int(note.findtext("duration")) for note in measure.findall("note") if note.findtext("voice") == "1"]
    assert sum(durations) == 72


def make_tuplet_note(duration: int, voice: str = "1", note_type: str = "eighth", ratio: tuple[int, int] = (3, 2),
                     tuplet: str | None = None, extra_notations: str = "") -> str:
    tag = f'<tuplet type="{tuplet}" number="1"/>' if tuplet else ""
    notations = f"<notations>{tag}{extra_notations}</notations>" if tag or extra_notations else ""
    return (f"<note><pitch><step>E</step><octave>5</octave></pitch><duration>{duration}</duration>"
            f"<voice>{voice}</voice>"
            f"<type>{note_type}</type><time-modification><actual-notes>{ratio[0]}</actual-notes>"
            f"<normal-notes>{ratio[1]}</normal-notes></time-modification><staff>1</staff>{notations}</note>")


def repaired_measures(tmp_path, measures: list[str]) -> list[ET.Element]:
    source = tmp_path / "in.musicxml"
    source.write_text(make_score(measures))
    target = tmp_path / "out.musicxml"
    repair_musicxml(source, target)
    return ET.parse(target).getroot().find("part").findall("measure")


def test_voices_are_fixed_per_staff_so_musescore_does_not_carry_them_across_measures(tmp_path):
    # Root cause of the MuseScore rejection: Audiveris uses voice 1 on both staves and more than 4 voices on one.
    # MuseScore assigns voices to staves once for the whole part and shifts the notes of later measures.
    crowded = (make_note(48) + "<backup><duration>48</duration></backup>"
               + "".join(f"<forward><duration>{12 * lane}</duration></forward>" + make_note(12, voice=str(lane + 2))
                         + f"<backup><duration>{12 * lane + 12}</duration></backup>" for lane in range(4))
               + make_note(48, voice="1", staff="2"))
    measures = repaired_measures(tmp_path,
                                 [crowded,
                                  make_note(48) + "<backup><duration>48</duration></backup>"
                                  + make_note(48, voice="1", staff="2")])
    for measure in measures:
        voices_by_staff = {}
        for note in measure.findall("note"):
            voices_by_staff.setdefault(note.findtext("staff"), set()).add(int(note.findtext("voice")))
        assert voices_by_staff["1"] <= {1, 2, 3, 4}
        assert voices_by_staff["2"] <= {5, 6, 7, 8}
    content = read_measure(measures[0], 12)
    assert len(content.events) == 6
    assert sorted((event.staff, event.start) for event in content.events) == [
        ("1", 0), ("1", 0), ("1", 12), ("1", 24), ("1", 36), ("2", 0)]


def test_incomplete_tuplet_is_completed_with_a_hidden_rest_in_its_gap(tmp_path):
    measure = (make_note(12) + make_note(12) + make_tuplet_note(4, tuplet="start")
               + "<forward><duration>8</duration><voice>1</voice><staff>1</staff></forward>" + make_note(12))
    repaired = repaired_measures(tmp_path, [measure])[0]
    rests = [note for note in repaired.findall("note") if note.get("print-object") == "no"]
    assert [(rest.findtext("duration"), rest.findtext("type")) for rest in rests] == [("4", "eighth"), ("4", "eighth")]
    assert rests[-1].find("notations/tuplet").get("type") == "stop"
    content = read_measure(repaired, 12)
    assert [event.start for event in content.events if event.elements[0].find("pitch") is not None] == [0, 12, 24, 36]


def test_incomplete_tuplet_without_gap_becomes_a_plain_figure(tmp_path):
    # With no room to complete the triplet, the note stretches to the barline as a plain figure (eighth)
    measure = make_note(12) + make_note(12) + make_note(12) + make_note(6) + make_tuplet_note(4, tuplet="start")
    repaired = repaired_measures(tmp_path, [measure])[0]
    last = repaired.findall("note")[-1]
    assert last.find("time-modification") is None and last.find("notations/tuplet") is None
    assert (last.findtext("duration"), last.findtext("type")) == ("6", "eighth")


def test_six_four_with_three_notes_is_a_complete_three_two(tmp_path):
    notes = "".join(make_tuplet_note(8, note_type="quarter", ratio=(6, 4)) for _ in range(3))
    repaired = repaired_measures(tmp_path, [notes + make_note(24)])[0]
    ratios = {(note.findtext("time-modification/actual-notes"), note.findtext("time-modification/normal-notes"))
              for note in repaired.findall("note") if note.find("time-modification") is not None}
    assert ratios == {("3", "2")}
    assert not [note for note in repaired.findall("note") if note.get("print-object") == "no"]


def test_short_measure_is_padded_to_the_meter(tmp_path):
    full = "".join(make_note(12) for _ in range(4))
    short = make_note(12) + "<forward><duration>4</duration><voice>1</voice><staff>1</staff></forward>" + make_note(12)
    repaired = repaired_measures(tmp_path, [full, full, short, full])[2]
    cursor = 0
    for element in repaired:
        if element.tag in ("note", "forward"):
            cursor += int(element.findtext("duration"))
        elif element.tag == "backup":
            cursor -= int(element.findtext("duration"))
    assert cursor == 48


def test_breath_mark_after_the_last_tuplet_note_of_the_measure_is_dropped(tmp_path):
    breath = "<articulations><breath-mark>comma</breath-mark></articulations>"
    measure = (make_note(12) + make_note(12) + make_note(12) + make_tuplet_note(4, tuplet="start") + make_tuplet_note(4)
               + make_tuplet_note(4, tuplet="stop", extra_notations=breath))
    repaired = repaired_measures(tmp_path, [measure])[0]
    assert repaired.find(".//breath-mark") is None


def test_figure_for_duration_knows_dots():
    from omr_tools.musicxml_repair import figure_for_duration

    assert figure_for_duration(Fraction(3, 8)) == ("quarter", 1)
    assert figure_for_duration(Fraction(1, 12)) is None


def eighth(duration: int, pitch: str = "C", voice: str = "1", staff: str = "1", modified: bool = False) -> str:
    modification = ("<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes>"
                    "</time-modification>" if modified else "")
    return (f"<note><pitch><step>{pitch}</step><octave>4</octave></pitch><duration>{duration}</duration>"
            f"<voice>{voice}</voice><type>eighth</type>{modification}<staff>{staff}</staff></note>")


def sixteenth(duration: int, voice: str = "1") -> str:
    return (f"<note><pitch><step>D</step><octave>4</octave></pitch><duration>{duration}</duration>"
            f"<voice>{voice}</voice><type>16th</type><staff>1</staff></note>")


def repair_to_notes(tmp_path, measures, time="<time><beats>2</beats><beat-type>2</beat-type></time>", divisions=12):
    source = tmp_path / "in.musicxml"
    text = make_score(measures, first_time=time).replace("<divisions>12</divisions>",
                                                         f"<divisions>{divisions}</divisions>")
    source.write_text(text, encoding="utf-8")
    target = tmp_path / "out.musicxml"
    report = repair_musicxml(source, target)
    return report, ET.parse(target).getroot()


def voice_notes(root, measure_index=0, voice="1"):
    measure = root.findall("part/measure")[measure_index]
    return [note for note in measure.findall("note") if note.findtext("voice") == voice]


def test_implicit_triplets_in_cut_time_keep_all_twelve_notes(tmp_path):
    # 12 eighths of 6 divisions in 2/2 (8 eighths per measure): four triplets that the score does not label
    report, root = repair_to_notes(tmp_path, [eighth(6) * 12])
    notes = voice_notes(root)
    assert len(notes) == 12
    assert {note.findtext("duration") for note in notes} == {"4"}
    assert all(note.findtext("time-modification/actual-notes") == "3" for note in notes)
    assert [t.get("type") for t in root.iter("tuplet")] == ["start", "stop"] * 4
    assert report.tuplets_inferred == 4 and report.events_dropped == 0 and report.measures_repaired == 1


def test_implicit_triplets_in_common_time_fill_the_measure(tmp_path):
    report, root = repair_to_notes(tmp_path, [eighth(6) * 12],
                                   time="<time><beats>4</beats><beat-type>4</beat-type></time>")
    assert len(voice_notes(root)) == 12 and report.tuplets_inferred == 4 and report.events_dropped == 0


def test_implicit_triplets_scale_divisions_when_a_third_of_a_note_is_not_whole(tmp_path):
    # divisions=4: the eighth lasts 2 and a third does not fall on an integer; the repairer multiplies the divisions by
    # 3
    report, root = repair_to_notes(tmp_path, [eighth(2) * 12], divisions=4)
    notes = voice_notes(root)
    assert len(notes) == 12 and report.tuplets_inferred == 4
    assert root.findtext("part/measure/attributes/divisions") == "12"
    assert {note.findtext("duration") for note in notes} == {"4"}


def test_sixteenths_in_groups_of_six_become_a_sextuplet_reading(tmp_path):
    # 4/4 (48 divisions): 12 sixteenths of 3 take 36, the rest are 2 quarters; as sextuplets they take 24 and with the 2
    # quarter notes fill 48
    quarter = ("<note><pitch><step>E</step><octave>4</octave></pitch><duration>12</duration>"
               "<voice>1</voice><type>quarter</type><staff>1</staff></note>")
    measure = sixteenth(3) * 12 + quarter * 2
    report, root = repair_to_notes(tmp_path, [measure], time="<time><beats>4</beats><beat-type>4</beat-type></time>")
    # the full 6:4 group is normalized to two 3:2 of sixteenths (the minimum ratio that closes it)
    modified = [note for note in voice_notes(root) if note.find("time-modification") is not None]
    assert len(modified) == 12 and {note.findtext("duration") for note in modified} == {"2"}
    assert report.tuplets_inferred == 2 and report.events_dropped == 0


def test_overflow_that_is_not_a_triplet_reading_is_cut_and_counted(tmp_path):
    # 9 eighths in 4/4 (8 fit): as triplets they would take 6, do not fill the measure and there are no explicit
    # triplets before. The neighboring 4/4 measures hold the meter: an isolated measure that overflows is a rhythm
    # error.
    report, root = repair_to_notes(tmp_path, [eighth(6) * 9, eighth(6) * 8, eighth(6) * 8],
                                   time="<time><beats>4</beats><beat-type>4</beat-type></time>")
    assert report.tuplets_inferred == 0
    assert len(voice_notes(root)) == 8 and report.events_dropped == 1 and report.measures_repaired == 1
    assert root.find("part/measure/note/time-modification") is None


def test_explicit_tuplets_earlier_in_the_part_justify_a_reading_that_does_not_fill_the_measure(tmp_path):
    # 4/4 of 48 divisions: measure 1 has marked triplets; measure 2 has 9 eighths and as triplets 12 divisions are left
    # over
    first = eighth(4, modified=True) * 12
    second = eighth(6) * 9
    report, root = repair_to_notes(tmp_path, [first, second],
                                   time="<time><beats>4</beats><beat-type>4</beat-type></time>")
    assert report.tuplets_inferred == 3 and report.events_dropped == 0
    assert len(voice_notes(root, 1)) == 9
