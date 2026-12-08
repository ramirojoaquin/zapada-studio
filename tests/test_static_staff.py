"""El pentagrama fijo en su widget: el acorde queda a la distancia buscada de la armadura y las anotaciones empiezan
después del final real de las líneas, sin que ninguna pase por debajo."""
import pytest

from zapada.app.viewers.piano.keyboard import HAND_LEFT, HAND_RIGHT
from zapada.app.viewers.score.static_staff import CHORD_GAP, StaffChord, StaticStaff
from zapada.score.harmony import find_key

CHORDS = {
    "gmaj": StaffChord(sounding=((43, HAND_LEFT), (55, HAND_LEFT), (59, HAND_RIGHT), (62, HAND_RIGHT),
                                 (66, HAND_RIGHT), (69, HAND_RIGHT), (73, HAND_RIGHT)), key=find_key("G major")),
    "a7": StaffChord(sounding=((64, HAND_RIGHT),), held=((45, HAND_LEFT), (55, HAND_RIGHT), (57, HAND_RIGHT),
                                                          (61, HAND_RIGHT)), is_pedal_down=True),
    "eb": StaffChord(sounding=((51, HAND_LEFT), (67, HAND_RIGHT)), key=find_key("Eb major")),
}
SIZES = [(1100, 380), (1808, 380), (1808, 560), (900, 200)]


def show_staff(qtbot, chord, size):
    staff = StaticStaff()
    qtbot.addWidget(staff)
    staff.resize(*size)
    staff.set_chord(chord)
    return staff


@pytest.mark.parametrize("name", CHORDS)
@pytest.mark.parametrize("size", SIZES)
def test_chord_sits_at_the_chord_gap_after_the_signature(qtbot, name, size):
    staff = show_staff(qtbot, CHORDS[name], size)
    drawing = staff._drawing
    scale = staff.staff_rect().height() / drawing.height
    gap = (min(x for x, _y in drawing.heads.values()) - drawing.signature_right) * scale
    assert gap == pytest.approx(CHORD_GAP, abs=20)


@pytest.mark.parametrize("name", CHORDS)
@pytest.mark.parametrize("size", SIZES)
def test_labels_start_after_the_staff_lines_end(qtbot, name, size):
    staff = show_staff(qtbot, CHORDS[name], size)
    right_edge, labels = staff.note_labels()
    staff_right = staff.staff_rect().right()
    assert labels
    assert right_edge < staff_right < staff.label_left()
    assert staff.label_left() + 60 <= staff.width()
