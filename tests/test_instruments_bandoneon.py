"""Bandoneón de 142 voces (VIS-23): disposición completa y regresión contra la frase del prototipo."""
import pytest

from zapada.instruments.bandoneon import assign_bandoneon, load_layout
from zapada.instruments.notes import parse_note

# Frase de tango de ejemplo del prototipo (viewers_more.py, BANDONEON_PHRASE), en altura real.
PROTOTYPE_PHRASE = ["E5", "D5", "C5", "A4", "G#4", "A4", "B4", "C5", "D5", "E5", "F5", "E5", "E3", "D#2", "E2"]
# Sugerido por el prototipo: (mano, botón, sentido) en cada nota de la frase.
PROTOTYPE_PATH = [
    ("right", 36, "open"), ("right", 27, "open"), ("right", 31, "open"), ("right", 25, "open"), ("right", 15, "open"),
    ("right", 25, "open"), ("right", 21, "open"), ("right", 31, "open"), ("right", 27, "open"), ("right", 36, "open"),
    ("right", 14, "open"), ("right", 36, "open"), ("left", 3, "open"), ("left", 29, "open"), ("left", 2, "open"),
]


def test_la_disposicion_tiene_142_voces_en_71_botones():
    layout = load_layout()
    assert len(layout) == 71
    assert sum(1 for button in layout if button.hand == "right") == 38
    assert sum(1 for button in layout if button.hand == "left") == 33


def test_la_frase_de_tango_da_el_mismo_camino_que_el_prototipo():
    choices = assign_bandoneon([parse_note(note) for note in PROTOTYPE_PHRASE])
    path = [(choice.chosen.hand, choice.chosen.number, choice.chosen.direction) for choice in choices]
    assert path == PROTOTYPE_PATH


def test_cada_eleccion_trae_alternativas_del_mismo_sentido_y_del_otro():
    choices = assign_bandoneon([parse_note("E5")])
    choice = choices[0]
    assert all(candidate.direction == choice.chosen.direction for candidate in choice.same_direction)
    assert all(candidate.direction != choice.chosen.direction for candidate in choice.other_direction)
    assert choice.chosen not in choice.same_direction + choice.other_direction


def test_una_nota_fuera_de_la_disposicion_lanza_error():
    with pytest.raises(ValueError, match="no existe en el bandoneón"):
        assign_bandoneon([parse_note("C8")])


def test_secuencia_vacia_no_da_eleccion():
    assert assign_bandoneon([]) == ()
