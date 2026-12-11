"""Inter comes with the app: the interface measures and draws its texts with it whether or not the system has it."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo

from zapada.app.ui import theme

SOURCE_DIR = Path(__file__).resolve().parent.parent / "src"
USED_WEIGHTS = (QFont.Weight.Normal, QFont.Weight.Medium, QFont.Weight.DemiBold, QFont.Weight.Bold)
DISPLAY_WEIGHTS = (QFont.Weight.Medium, QFont.Weight.DemiBold, QFont.Weight.Bold)

# A child process with no system font at all (fontconfig reads only an empty folder): what it shows as Inter before
# and after the app loads its own files.
FAMILY_PROBE = """
import sys
from PySide6.QtGui import QFont, QFontInfo
from PySide6.QtWidgets import QApplication
application = QApplication(sys.argv)
before = QFontInfo(QFont("Inter")).family()
from zapada.app.ui import theme
theme.load_bundled_fonts()
print(before, "|", QFontInfo(theme.ui_font()).family(), "|", QFontInfo(theme.display_font(20)).family())
"""


def test_the_app_ships_inter_with_its_license():
    files = {path.name for path in theme.FONTS_DIR.iterdir()}
    assert {"Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf", "Inter-Bold.ttf",
            "InterDisplay-Medium.ttf", "InterDisplay-SemiBold.ttf", "InterDisplay-Bold.ttf", "OFL.txt"} <= files
    assert "SIL Open Font License, Version 1.1" in (theme.FONTS_DIR / "OFL.txt").read_text(encoding="utf-8")


def test_every_weight_the_interface_uses_resolves_to_inter(qapp):
    theme.load_bundled_fonts()
    assert {theme.FONT_FAMILY, theme.DISPLAY_FONT_FAMILY} <= set(QFontDatabase.families())
    for weight in USED_WEIGHTS:
        info = QFontInfo(theme.ui_font(13, weight))
        assert (info.family(), info.weight()) == (theme.FONT_FAMILY, weight)
    for weight in DISPLAY_WEIGHTS:
        info = QFontInfo(theme.display_font(24, weight))
        assert (info.family(), info.weight()) == (theme.DISPLAY_FONT_FAMILY, weight)


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="hiding every system font needs fontconfig, which only Linux uses")
def test_the_app_uses_inter_on_a_system_without_it(tmp_path):
    empty_fonts = tmp_path / "no-fonts"
    empty_fonts.mkdir()
    config = tmp_path / "fonts.conf"
    config.write_text(f'<?xml version="1.0"?>\n<fontconfig><dir>{empty_fonts}</dir>'
                      f"<cachedir>{tmp_path / 'cache'}</cachedir></fontconfig>\n", encoding="utf-8")
    environment = {**os.environ, "FONTCONFIG_FILE": str(config), "QT_QPA_PLATFORM": "offscreen",
                   "PYTHONPATH": os.pathsep.join([str(SOURCE_DIR), os.environ.get("PYTHONPATH", "")])}
    result = subprocess.run([sys.executable, "-c", FAMILY_PROBE], env=environment, capture_output=True, text=True,
                            check=False, timeout=60)
    assert result.returncode == 0, result.stderr
    before, after, display = (part.strip() for part in result.stdout.strip().split("|"))
    assert before != "Inter"
    assert (after, display) == ("Inter", "Inter Display")
