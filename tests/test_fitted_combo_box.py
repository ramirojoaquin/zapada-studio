"""FittedComboBox: as wide as the text it draws, whatever the font's side bearings."""
from __future__ import annotations

import pytest
from layout_checks import combo_cut
from PySide6.QtGui import QFont

from zapada.app.ui.controls import FittedComboBox

OPTIONS = ("Re-entrant", "Separated piano", "Standard", "Drop D")


# DejaVu Sans draws "Re-entrant" a pixel wider than its ink box: the case QComboBox measures short. Each option goes
# alone, so it is the widest one and sets the size.
@pytest.mark.parametrize("family", ["DejaVu Sans", "Inter", ""])
@pytest.mark.parametrize("option", OPTIONS)
def test_the_widest_option_is_read_whole_at_the_size_it_asks_for(qtbot, family, option):
    combo = FittedComboBox()
    qtbot.addWidget(combo)
    font = QFont(family) if family else QFont()
    font.setPixelSize(13)
    combo.setFont(font)
    combo.addItem(option)
    combo.resize(combo.sizeHint())
    combo.show()
    assert combo_cut(combo) is None
