"""Líneas de digitación de los visores de vientos y fuelle (VIS-14, VIS-15, VIS-20, VIS-22, VIS-23, VIS-24): la
melodía de una parte, la transposición de la app, la octava corrida (VIS-06), la digitación de la ficha y lo que la
tabla no cubre o deja en duda, sin inventar nada."""
import numpy as np
import pytest

from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    BUTTON_ACCORDION_VIEWER,
    FINGERING_VIEWERS,
    HARMONICA_VIEWER,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    build_bandoneon_line,
    build_brass_line,
    build_button_accordion_line,
    build_harmonica_line,
    build_woodwind_line,
    fingering_viewer_for,
    melody_notes,
    resolve_instrument,
    suggest_key,
    viewer_instruments,
)
from zapada.instruments.bandoneon import DIRECTION_CLOSE, DIRECTION_OPEN
from zapada.instruments.catalog import load_catalog
from zapada.instruments.notes import parse_note

CATALOG = load_catalog()


def notes(*names: str, step: float = 1.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    starts = np.arange(len(names), dtype=np.float64) * step
    return starts, starts + step * 0.9, np.array([parse_note(name) for name in names], dtype=np.int32)


def test_the_melody_is_the_highest_note_of_each_attack():
    starts = np.array([0.0, 1.0, 1.02, 2.0])
    ends = np.array([1.5, 1.8, 2.5, 3.0])
    pitches = np.array([60, 64, 67, 62])
    melody_starts, melody_ends, melody = melody_notes(starts, ends, pitches)
    assert melody.tolist() == [60, 67, 62]
    assert melody_starts.tolist() == [0.0, 1.0, 2.0]
    assert melody_ends.tolist() == [1.0, 2.0, 3.0]


def test_the_alto_sax_fingers_the_written_note_from_its_table():
    """Suena Do#4 en el saxo alto: se lee Sib4 escrito (Do#4 + 9) con el índice izquierdo y el Sib bis."""
    line = build_woodwind_line(*notes("C#4", "C5"), CATALOG.get("alto-sax"))
    first, second = line.steps
    assert (first.sounding, first.written) == (parse_note("C#4"), parse_note("Bb4"))
    assert first.fingering.keys == {"lh1", "bis"} and not first.fingering.is_doubtful
    assert second.written == parse_note("A5") and "octave" in second.fingering.keys
    assert line.uncovered == 0 and line.octave_shift == 0


def test_the_app_transposition_shifts_what_is_played():
    line = build_woodwind_line(*notes("C#4"), CATALOG.get("alto-sax"), transpose=2)
    assert line.steps[0].sounding == parse_note("D#4") and line.steps[0].written == parse_note("C5")


def test_what_does_not_fit_is_shifted_by_octave():
    line = build_woodwind_line(*notes("C2", "D2"), CATALOG.get("flute"))
    assert [step.octaves for step in line.steps] == [2, 2] and line.octave_shift == 2
    assert line.steps[0].shown == parse_note("C4") and line.steps[0].is_covered


def test_the_oboe_from_c_sharp_6_has_no_fingering():
    """La tabla del oboe llega a Do6: Re6 está en el rango del oboe pero sin digitación, y no se inventa."""
    line = build_woodwind_line(*notes("C6", "D6"), CATALOG.get("oboe"))
    assert line.steps[0].is_covered
    assert line.steps[1].octaves == 0 and line.steps[1].fingering is None
    assert line.uncovered == 1


def test_the_bassoon_from_e_flat_4_has_no_fingering():
    line = build_woodwind_line(*notes("D4", "Eb4", "E4"), CATALOG.get("bassoon"))
    assert [step.is_covered for step in line.steps] == [True, False, False]


def test_the_clarinet_altissimo_has_no_fingering():
    """El clarinete en Sib llega en la ficha a Sib6 real (Do7 escrito) y la tabla a Do6 escrito."""
    line = build_woodwind_line(*notes("A5", "Bb6"), CATALOG.get("clarinet-bb"))
    assert line.steps[0].is_covered and line.steps[1].written == parse_note("C7") and not line.steps[1].is_covered


def test_a_doubtful_fingering_arrives_with_its_reason():
    line = build_woodwind_line(*notes("C7"), CATALOG.get("flute"))
    assert line.steps[0].fingering.is_doubtful and "confirmar" in line.steps[0].fingering.doubt


def test_the_b_flat_trumpet_shows_the_valves_of_each_note():
    """Escritas Do4, Re4, Mi4 y La4 en la trompeta en Sib: al aire, 1-3, 1-2 y 1-2."""
    line = build_brass_line(*notes("Bb3", "C4", "D4", "G4"), CATALOG.get("trumpet-bb"))
    assert [step.written for step in line.steps] == [parse_note(name) for name in ("C4", "D4", "E4", "A4")]
    assert [step.fingering.valves for step in line.steps] == [(), (1, 3), (1, 2), (1, 2)]
    assert (3,) in [alternate.valves for alternate in line.steps[3].alternates]


def test_the_trombone_shows_the_slide_position_and_shifts_the_octave():
    line = build_brass_line(*notes("Bb2", "A2", "F3", "E1"), CATALOG.get("trombone-tenor"))
    assert [step.fingering.slide_position for step in line.steps] == [1, 2, 1, 7]
    assert line.steps[3].octaves == 1 and line.steps[3].shown == parse_note("E2")
    assert line.octave_shift == 1


def test_the_double_horn_uses_the_trigger_and_the_tuba_the_fourth_valve():
    horn = build_brass_line(*notes("F4"), CATALOG.get("french-horn")).steps[0]
    assert horn.fingering is not None and horn.written == parse_note("C5")
    tuba = build_brass_line(*notes("F1"), CATALOG.get("tuba")).steps[0]
    assert 4 in tuba.fingering.valves


def test_the_harmonica_gives_hole_and_direction_with_bends():
    """En la diatónica en Do: Do4 es 1 soplado, Re4 -1, Do#4 es -1 con benda de 1 semitono."""
    line = build_harmonica_line(*notes("C4", "D4", "C#4"), CATALOG.get("diatonic-harmonica"), "C")
    blow, draw, bend = (step.option for step in line.steps)
    assert (blow.symbol, draw.symbol, bend.symbol) == ("1", "-1", "-1")
    assert bend.bend_semitones == 1 and not blow.is_bend


def test_the_harmonica_suggests_the_key_and_shifts_the_range():
    instrument = CATALOG.get("diatonic-harmonica")
    starts, ends, pitches = notes("G3", "B3", "D4", "G4")
    assert suggest_key(instrument, pitches) == "G"
    line = build_harmonica_line(starts, ends, pitches, instrument, "G")
    # Re4 es -2 o 3 soplado: queda -2, el agujero más cerca del anterior.
    assert [step.option.symbol for step in line.steps] == ["1", "2", "-2", "4"]
    assert all(step.octaves == 0 for step in line.steps)


def test_the_chromatic_uses_the_slide():
    line = build_harmonica_line(*notes("C#4"), CATALOG.get("chromatic-harmonica-12"), "C")
    assert line.steps[0].option.slide and line.steps[0].option.hole == 1


def test_a_note_without_a_hole_has_no_fingering():
    """Fa#5 no existe en la diatónica en Do sin overblow (avanzado, apagado)."""
    line = build_harmonica_line(*notes("F#5"), CATALOG.get("diatonic-harmonica"), "C")
    assert line.steps[0].option is None and line.uncovered == 1


def test_the_bandoneon_assigns_button_and_direction_with_chords():
    starts = np.array([0.0, 0.0, 1.0])
    ends = np.array([2.0, 0.9, 1.9])
    pitches = np.array([parse_note("C3"), parse_note("C4"), parse_note("E4")])
    line = build_bandoneon_line(starts, ends, pitches, CATALOG.get("bandoneon"))
    assert len(line) == 2 and [len(step.notes) for step in line.steps] == [2, 1]
    # El Do3 solo está en la mano izquierda (la derecha empieza en La3).
    assert line.steps[0].notes[0].choice.chosen.hand == "left"
    assert all(step.direction in (DIRECTION_OPEN, DIRECTION_CLOSE) for step in line.steps)
    # A los 1.5 s suena el Do3 sostenido del primer ataque y el Mi4 del segundo.
    assert sorted(line.sounding_notes(1.5)) == [(0, 0), (1, 0)]


def test_each_woodwind_and_brass_in_the_catalog_has_its_viewer():
    """VIS-24: las maderas, metales, armónicas y el bandoneón del catálogo abren un visor de digitación."""
    expected = {"woodwind": WOODWIND_VIEWER, "harmonica": HARMONICA_VIEWER}
    for instrument in CATALOG.instruments:
        viewer = fingering_viewer_for(instrument)
        if instrument.family in expected:
            assert viewer == expected[instrument.family], instrument.id
        elif instrument.family == "brass":
            assert viewer == (SLIDE_VIEWER if instrument.slide_positions else VALVES_VIEWER), instrument.id
        elif instrument.id == "bandoneon":
            assert viewer == BANDONEON_VIEWER
        elif instrument.id == "button-accordion":
            assert viewer == BUTTON_ACCORDION_VIEWER
        else:
            assert viewer is None, instrument.id
    assert all(viewer_instruments(viewer) for viewer in FINGERING_VIEWERS)


@pytest.mark.parametrize("viewer", FINGERING_VIEWERS)
def test_each_profile_reads_its_whole_range_without_error(viewer):
    builders = {WOODWIND_VIEWER: build_woodwind_line, VALVES_VIEWER: build_brass_line, SLIDE_VIEWER: build_brass_line,
                BANDONEON_VIEWER: build_bandoneon_line}
    for instrument in viewer_instruments(viewer):
        pitches = np.arange(instrument.range_low - 3, instrument.range_high + 4, dtype=np.int32)
        starts = np.arange(len(pitches), dtype=np.float64)
        if viewer == HARMONICA_VIEWER:
            line = build_harmonica_line(starts, starts + 0.5, pitches, instrument, "C")
        elif viewer == BUTTON_ACCORDION_VIEWER:
            line = build_button_accordion_line(starts, starts + 0.5, pitches, instrument, "C", 5)
        else:
            line = builders[viewer](starts, starts + 0.5, pitches, instrument)
        assert len(line) and line.uncovered < len(pitches), instrument.id


def test_the_sax_is_suggested_by_register_and_can_be_changed():
    """VIS-14: una parte de saxo (o de otro instrumento) se lee en el saxo que mejor cubre su registro; lo elegido
    en la barra manda; una madera que no es saxo se lee en su ficha."""
    low_melody = np.array([parse_note(name) for name in ("A2", "C3", "E3", "G3", "C4")])
    resolved = resolve_instrument(WOODWIND_VIEWER, "alto-sax", "", low_melody)
    assert resolved.instrument.id in ("tenor-sax", "baritone-sax") and resolved.is_suggested
    assert resolve_instrument(WOODWIND_VIEWER, "piano", "", low_melody).is_suggested
    chosen = resolve_instrument(WOODWIND_VIEWER, "alto-sax", "soprano-sax", low_melody)
    assert chosen.instrument.id == "soprano-sax" and not chosen.is_suggested
    assert resolve_instrument(WOODWIND_VIEWER, "oboe", "", low_melody).instrument.id == "oboe"
    assert resolve_instrument(VALVES_VIEWER, "piano", "", low_melody).instrument.id == "trumpet-bb"
    assert resolve_instrument(VALVES_VIEWER, "tuba", "", low_melody).instrument.id == "tuba"
    assert resolve_instrument(SLIDE_VIEWER, "trumpet-bb", "", low_melody).instrument.id == "trombone-tenor"
    assert resolve_instrument(HARMONICA_VIEWER, "piano", "chromatic-harmonica-16",
                              low_melody).instrument.id == "chromatic-harmonica-16"


def test_the_button_accordion_picks_a_button_per_note_and_reads_the_chords():
    """VIS-27: cada nota del acorde tiene su botón; con 3 filas no hay alternativas y con 5 la nota repetida las
    trae."""
    instrument = CATALOG.get("button-accordion")
    starts = np.array([0.0, 0.0, 1.0])
    ends = np.array([0.8, 0.8, 1.8])
    pitches = np.array([parse_note("C4"), parse_note("E4"), parse_note("G4")], dtype=np.int32)
    five = build_button_accordion_line(starts, ends, pitches, instrument, "C", 5)
    assert len(five.steps) == 2 and len(five.steps[0].notes) == 2
    assert [note.shown for note in five.steps[0].notes] == [parse_note("C4"), parse_note("E4")]
    assert five.note_starts.tolist() == [0.0, 0.0, 1.0] and five.uncovered == 0
    three = build_button_accordion_line(starts, ends, pitches, instrument, "B", 3)
    assert all(not note.alternatives for step in three.steps for note in step.notes)
    assert all(note.button.midi == note.shown for step in three.steps for note in step.notes)


def test_the_button_accordion_shifts_the_octave_of_what_does_not_fit():
    instrument = CATALOG.get("button-accordion")
    line = build_button_accordion_line(*notes("C2", "C4"), instrument, "C", 5)
    first = line.steps[0].notes[0]
    assert (first.sounding, first.shown, first.octaves, line.octave_shift) == (parse_note("C2"), parse_note("C4"), 2, 2)
