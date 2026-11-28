"""Coherencia entre las dos lecturas de un MusicXML: Verovio (pauta de la app) y music21 (piano roll y sonido).

Cada clase de fallo que Audiveris deja en el MusicXML se arma como una partitura mínima, se repara y se comprueba que
las dos lecturas den las mismas notas en los mismos tiempos."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

pytest.importorskip("music21")
pytest.importorskip("verovio")

from omr_tools.musicxml_repair import repair_musicxml  # noqa: E402
from omr_tools.reading_check import compare_readings, format_comparison  # noqa: E402

BEAM_ROLE = ("begin", "continue", "end")
TUPLET_ROLE = ("start", None, "stop")


def note(step: str, octave: int, duration: int, note_type: str, *, voice: str = "1", staff: str = "1",
         chord: bool = False, tie: str | None = None, triplet: bool = False, beam: str | None = None,
         tuplet: str | None = None) -> str:
    modification = ("<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
                    if triplet else "")
    notations = (f'<tied type="{tie}"/>' if tie else "") + (f'<tuplet type="{tuplet}" number="1"/>' if tuplet else "")
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>{duration}</duration>{f'<tie type=\"{tie}\"/>' if tie else ''}<voice>{voice}</voice>"
            f"<type>{note_type}</type>{modification}<staff>{staff}</staff>"
            f"{f'<beam number=\"1\">{beam}</beam>' if beam else ''}"
            f"{f'<notations>{notations}</notations>' if notations else ''}</note>")


def triplet_group(pitches: list[tuple[str, int]], voice: str = "1") -> str:
    """Tres corcheas de tresillo (4 de 12 divisiones) con barra y marca de tresillo completas."""
    return "".join(note(step, octave, 4, "eighth", voice=voice, triplet=True, beam=BEAM_ROLE[index],
                        tuplet=TUPLET_ROLE[index]) for index, (step, octave) in enumerate(pitches))


def write_score(folder: Path, measures: list[str]) -> Path:
    body = ""
    for index, notes in enumerate(measures, start=1):
        attributes = ("<attributes><divisions>12</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                      "<staves>2</staves></attributes>") if index == 1 else ""
        body += f'<measure number="{index}">{attributes}{notes}</measure>'
    path = folder / "raw.musicxml"
    path.write_text('<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1">'
                    f'<part-name>P</part-name></score-part></part-list><part id="P1">{body}</part></score-partwise>',
                    encoding="utf-8")
    return path


def repair_and_compare(folder: Path, measures: list[str]) -> tuple[Path, str]:
    repaired = folder / "repaired.musicxml"
    repair_musicxml(write_score(folder, measures), repaired)
    comparison = compare_readings(repaired)
    return repaired, "" if comparison.is_equal else format_comparison(repaired.name, comparison)


def test_check_flags_a_voice_that_verovio_drops(tmp_path):
    """Sin reparar, un miembro de acorde con barra propia hace que Verovio pierda las notas del compás."""
    measure = (note("C", 5, 4, "eighth", triplet=True, beam="begin", tuplet="start")
               + note("A", 5, 4, "eighth", chord=True, triplet=True, beam="begin")
               + note("E", 4, 4, "eighth", triplet=True, beam="continue")
               + note("C", 4, 4, "eighth", triplet=True, beam="end", tuplet="stop")
               + triplet_group([("G", 4), ("E", 4), ("C", 5)]) + triplet_group([("G", 4), ("E", 5), ("C", 5)])
               + triplet_group([("G", 5), ("E", 5), ("C", 5)]))
    comparison = compare_readings(write_score(tmp_path, [measure]))
    assert not comparison.is_equal
    assert comparison.differences[0].only_music21


def test_chord_member_has_no_beam_or_tuplet_of_its_own(tmp_path):
    measure = (note("C", 5, 4, "eighth", triplet=True, beam="begin", tuplet="start")
               + note("A", 5, 4, "eighth", chord=True, triplet=True, beam="begin", tuplet="start")
               + note("E", 4, 4, "eighth", triplet=True, beam="continue")
               + note("C", 4, 4, "eighth", triplet=True, beam="end", tuplet="stop")
               + triplet_group([("G", 4), ("E", 4), ("C", 5)]) + triplet_group([("G", 4), ("E", 5), ("C", 5)])
               + triplet_group([("G", 5), ("E", 5), ("C", 5)]))
    repaired, differences = repair_and_compare(tmp_path, [measure])
    assert differences == ""
    for member in (element for element in ET.parse(repaired).getroot().iter("note") if element.find("chord") is not None):
        assert member.find("beam") is None
        assert member.find("notations/tuplet") is None
        assert member.find("time-modification") is not None


def test_tied_continuations_are_not_onsets_in_either_reading(tmp_path):
    first = note("B", 1, 48, "whole", tie="start") + note("B", 2, 48, "whole", chord=True)
    second = note("B", 1, 48, "whole", tie="stop") + note("B", 2, 48, "whole", chord=True)
    _, differences = repair_and_compare(tmp_path, [first, second])
    assert differences == ""


def test_midi_replays_chord_members_that_are_not_tied(tmp_path):
    """Un acorde de dos notas con solo la grave ligada: la aguda se vuelve a tocar en el MIDI, como en la partitura."""
    from music21 import converter

    from omr_tools.pdf2midi import notes_from_midi, split_partially_tied_chords

    first = (note("C", 2, 48, "whole") + note("C", 3, 48, "whole", chord=True, tie="start"))
    second = (note("C", 2, 48, "whole") + note("C", 3, 48, "whole", chord=True, tie="stop"))
    path = write_score(tmp_path, [first, second])
    assert not compare_readings(path).differences

    def count_midi_notes(split: bool) -> int:
        parsed = converter.parse(str(path))
        if split:
            split_partially_tied_chords(parsed)
        midi_path = tmp_path / f"{split}.mid"
        parsed.write("midi", fp=str(midi_path))
        return len(notes_from_midi(midi_path))

    assert count_midi_notes(split=False) == 2
    assert count_midi_notes(split=True) == 3


def test_notes_from_midi_keeps_the_same_pitch_played_by_two_voices(tmp_path):
    from music21 import converter

    from omr_tools.pdf2midi import notes_from_midi

    path = write_score(tmp_path, [note("G", 4, 24, "half") + "<backup><duration>24</duration></backup>"
                                  + note("G", 4, 36, "half", voice="2", staff="1")])
    midi_path = tmp_path / "voices.mid"
    converter.parse(str(path)).write("midi", fp=str(midi_path))
    assert len(notes_from_midi(midi_path)) == 2
