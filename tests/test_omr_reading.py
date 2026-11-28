"""El piano roll y la pauta leen las mismas notas: notes.json sale de Verovio, el lector que dibuja la pauta.

Cada clase de fallo que Audiveris deja en el MusicXML se arma como una partitura mínima, se repara, se escribe
notes.json y se comprueba contra una segunda lectura de Verovio (su mapa de tiempos y sus ligaduras) que el rollo tiene
las mismas notas, con los mismos ids, alturas y tiempos."""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

verovio = pytest.importorskip("verovio")

from omr_tools.musicxml_repair import repair_musicxml  # noqa: E402
from omr_tools.paths import resolve_omr_outputs  # noqa: E402
from omr_tools.pdf2midi import write_midi_and_notes  # noqa: E402
from piano_lab.verovio_ids import XML_ID_SEED  # noqa: E402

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


def verovio_onsets(musicxml: Path) -> dict[str, tuple[int, float]]:
    """Segunda lectura, independiente del constructor de notas: por cada inicio del mapa de tiempos que no sea la
    continuación de una ligadura, (altura, negra de inicio)."""
    verovio.enableLog(verovio.LOG_OFF)
    toolkit = verovio.toolkit()
    toolkit.setOptions({"breaks": "none", "xmlIdSeed": XML_ID_SEED})
    assert toolkit.loadFile(str(musicxml))
    timemap = toolkit.renderToTimemap({"includeMeasures": True, "includeRests": False})
    continuations = set(re.findall(r'<tie [^>]*endid="#([^"]+)"', toolkit.getMEI({"removeIds": False})))
    return {note_id: (int(toolkit.getMIDIValuesForElement(note_id)["pitch"]), float(entry["qstamp"]))
            for entry in timemap for note_id in entry.get("on", ())
            if re.sub(r"-rend\d+$", "", note_id) not in continuations}


def assert_roll_equals_verovio(folder: Path, musicxml: Path) -> list[dict]:
    """Escribe notes.json con el tempo de la partitura y comprueba que tiene las notas de Verovio, ni una más ni una
    menos. Devuelve las notas."""
    outputs = resolve_omr_outputs(folder / "out")
    summary = write_midi_and_notes(musicxml, outputs, "omr")
    seconds_per_quarter = 60.0 / summary["tempo"].bpm
    roll = {note["score_id"]: note for note in json.loads(outputs.notes.read_text(encoding="utf-8"))["notes"]}
    onsets = verovio_onsets(musicxml)
    assert set(roll) == set(onsets)
    for note_id, (pitch, quarter) in onsets.items():
        assert roll[note_id]["pitch"] == pitch
        assert roll[note_id]["start"] == pytest.approx(quarter * seconds_per_quarter, abs=1e-4)
    return list(roll.values())


def repair_and_read(folder: Path, measures: list[str]) -> tuple[Path, list[dict]]:
    repaired = folder / "repaired.musicxml"
    repair_musicxml(write_score(folder, measures), repaired)
    return repaired, assert_roll_equals_verovio(folder, repaired)


def test_chord_member_has_no_beam_or_tuplet_of_its_own(tmp_path):
    measure = (note("C", 5, 4, "eighth", triplet=True, beam="begin", tuplet="start")
               + note("A", 5, 4, "eighth", chord=True, triplet=True, beam="begin", tuplet="start")
               + note("E", 4, 4, "eighth", triplet=True, beam="continue")
               + note("C", 4, 4, "eighth", triplet=True, beam="end", tuplet="stop")
               + triplet_group([("G", 4), ("E", 4), ("C", 5)]) + triplet_group([("G", 4), ("E", 5), ("C", 5)])
               + triplet_group([("G", 5), ("E", 5), ("C", 5)]))
    repaired, notes = repair_and_read(tmp_path, [measure])
    assert len(notes) == 13
    for member in (element for element in ET.parse(repaired).getroot().iter("note") if element.find("chord") is not None):
        assert member.find("beam") is None
        assert member.find("notations/tuplet") is None
        assert member.find("time-modification") is not None


def test_tied_continuations_are_not_notes_of_their_own(tmp_path):
    first = note("B", 1, 48, "whole", tie="start") + note("B", 2, 48, "whole", chord=True)
    second = note("B", 1, 48, "whole", tie="stop") + note("B", 2, 48, "whole", chord=True)
    _, notes = repair_and_read(tmp_path, [first, second])
    assert sorted((n["pitch"], n["start"], n["end"]) for n in notes) == [(35, 0.0, 4.0), (47, 0.0, 2.0), (47, 2.0, 4.0)]


def test_a_chord_with_only_one_member_tied_replays_the_others(tmp_path):
    first = note("C", 2, 48, "whole") + note("C", 3, 48, "whole", chord=True, tie="start")
    second = note("C", 2, 48, "whole") + note("C", 3, 48, "whole", chord=True, tie="stop")
    notes = assert_roll_equals_verovio(tmp_path, write_score(tmp_path, [first, second]))
    assert sorted((n["pitch"], n["start"], n["end"]) for n in notes) == [(36, 0.0, 2.0), (36, 2.0, 4.0), (48, 0.0, 4.0)]


def test_the_same_pitch_played_by_two_voices_keeps_both_notes(tmp_path):
    path = write_score(tmp_path, [note("G", 4, 24, "half") + "<backup><duration>24</duration></backup>"
                                  + note("G", 4, 36, "half", voice="2", staff="1")])
    assert len(assert_roll_equals_verovio(tmp_path, path)) == 2
