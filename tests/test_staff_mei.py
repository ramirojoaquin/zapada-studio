"""El MEI del pentagrama fijo: armadura, alteraciones solo donde la armadura no alcanza, manos y alturas."""
import logging
import re

import pytest

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN
from zapada.app.viewers.score import staff_mei
from zapada.app.viewers.score.staff_mei import (
    TRAILING_SPACE,
    StaffNote,
    build_staff_mei,
    crop_svg_width,
    is_treble_note,
    key_signature_text,
    render_staff,
)
from zapada.score.harmony import find_key, read_chord


def spell_sounding_notes(notes, key):
    """La ortografía de cada altura leída como acorde (Fa# y no Solb en un acorde de Re mayor), con la escala de la
    tonalidad."""
    reading = read_chord([pitch for pitch, _hand in notes], key)
    return {} if reading is None else {note.midi: note for note in reading.spelled}


def staff_notes(pitches_and_hands, key=None):
    spelled = spell_sounding_notes(pitches_and_hands, key)
    return [StaffNote(spelled[pitch], hand, "#123456") for pitch, hand in pitches_and_hands]


def staff_content(mei, number):
    return re.search(rf'<staff n="{number}"><layer n="1">(.*?)</layer>', mei).group(1)


@pytest.mark.parametrize("label, text", [("C major", "0"), ("A minor", "0"), ("G major", "1s"), ("E minor", "1s"),
                                         ("Bb major", "2f"), ("F# major", "6s"), ("Db major", "5f")])
def test_key_signature_text(label, text):
    assert key_signature_text(find_key(label)) == text
    assert f'key.sig="{text}"' in build_staff_mei([], find_key(label))


def test_no_key_has_an_empty_signature():
    assert key_signature_text(None) == "0"


def test_hands_choose_the_staff_and_unknown_hand_goes_by_pitch():
    assert is_treble_note(40, HAND_RIGHT) and not is_treble_note(80, HAND_LEFT)
    assert is_treble_note(60, HAND_UNKNOWN) and not is_treble_note(59, HAND_UNKNOWN)
    mei = build_staff_mei(staff_notes([(72, HAND_LEFT), (48, HAND_RIGHT), (62, HAND_UNKNOWN), (50, HAND_UNKNOWN)]),
                          None)
    treble, bass = staff_content(mei, 1), staff_content(mei, 2)
    assert 'pname="c" oct="3"' in treble and 'pname="d" oct="4"' in treble
    assert 'pname="c" oct="5"' in bass and 'pname="d" oct="3"' in bass


def test_empty_staff_has_a_measure_space_and_no_notes():
    mei = build_staff_mei([], None)
    # La pauta de abajo lleva el ancla del "Ped." (siempre, para reservarle el lugar) y ninguna nota.
    assert staff_content(mei, 1) == "<mSpace/>" and staff_content(mei, 2) == '<mSpace xml:id="pedal-anchor"/>'


def test_accidentals_only_where_the_signature_does_not_cover_them():
    d_major = find_key("D major")
    mei = build_staff_mei(staff_notes([(66, HAND_RIGHT), (73, HAND_RIGHT), (69, HAND_RIGHT)], d_major), d_major)
    treble = staff_content(mei, 1)
    fsharp = re.search(r'<note [^>]*pname="f" oct="4"[^>]*/>', treble).group()
    assert 'accid=' not in fsharp and 'accid.ges="s"' in fsharp
    assert "accid=" not in re.search(r'<note [^>]*pname="a"[^>]*/>', treble).group()
    csharp = re.search(r'<note [^>]*pname="c" oct="5"[^>]*/>', treble).group()
    assert 'accid.ges="s"' in csharp


def test_a_note_outside_the_key_shows_its_accidental():
    c_major = find_key("C major")
    mei = build_staff_mei(staff_notes([(61, HAND_RIGHT)], c_major), c_major)
    assert 'accid="' in staff_content(mei, 1)
    d_major = find_key("D major")
    natural = build_staff_mei(staff_notes([(65, HAND_RIGHT)], d_major), d_major)
    assert 'accid="n"' in staff_content(natural, 1)


def test_spelling_follows_the_key():
    assert spell_sounding_notes([(61, 0)], find_key("D major"))[61].name() == "C#4"
    assert spell_sounding_notes([(70, 0)], find_key("F major"))[70].name() == "Bb4"
    assert spell_sounding_notes([], None) == {}


def test_render_is_cached_and_draws_ledger_lines():
    notes = staff_notes([(96, HAND_RIGHT), (24, HAND_LEFT)])
    first = render_staff(notes, None, "#222222")
    assert render_staff(notes, None, "#222222") is first
    assert first.svg.startswith(b"<?xml") or b"<svg" in first.svg
    assert first.width > 0 and first.height > 0
    assert render_staff([], None, "#222222").svg != first.svg


def test_staff_lines_end_just_past_the_chord():
    key = find_key("G major")
    drawing = render_staff(staff_notes([(67, HAND_RIGHT), (43, HAND_LEFT)], key), key, "#222222", 8)
    chord_right = max(x for x, _y in drawing.heads.values()) + drawing.head_width
    assert drawing.width == pytest.approx(chord_right + TRAILING_SPACE)
    view_box = re.search(rb'<svg[^>]*viewBox="([^"]+)"', drawing.svg).group(1).split()
    assert float(view_box[2]) == pytest.approx(drawing.width, abs=0.01)
    assert 0 < drawing.signature_right < min(x for x, _y in drawing.heads.values())


@pytest.mark.parametrize("root", [b'<svg viewBox="0 0 156 150">', b'<svg id="a" viewBox="0,0,156.25,1.5e2">',
                                  b'<svg viewBox="  -2 0 156 150 ">'])
def test_crop_reads_any_number_format(root):
    cropped = crop_svg_width(root + b'<svg viewBox="0 0 9 9"/></svg>', 100.5)
    assert re.match(rb'<svg[^>]*viewBox="-?\d+ 0 100\.5 150"', cropped)
    assert cropped.endswith(b'<svg viewBox="0 0 9 9"/></svg>')


@pytest.mark.parametrize("svg", [b"<svg><g/></svg>", b'<svg viewBox="0 0 wide 150"></svg>', b"<g/>"])
def test_crop_without_a_readable_view_box_gives_none(svg):
    assert crop_svg_width(svg, 100) is None


def test_render_without_a_readable_view_box_warns_and_stays_whole(monkeypatch, caplog):
    monkeypatch.setattr(staff_mei, "crop_svg_width", lambda _svg, _width: None)
    staff_mei._cache.clear()
    notes = staff_notes([(62, HAND_RIGHT)])
    with caplog.at_level(logging.WARNING, logger="zapada.app.viewers.score.staff_mei"):
        drawing = render_staff(notes, None, "#333333", 3)
    staff_mei._cache.clear()
    assert "viewBox" in caplog.text
    chord_right = max(x for x, _y in drawing.heads.values()) + drawing.head_width
    assert drawing.width > chord_right + TRAILING_SPACE
