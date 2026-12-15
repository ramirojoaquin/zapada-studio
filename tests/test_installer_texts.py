"""The installers show the system language: MSI localization, macOS bundle languages, Linux launcher and metainfo."""
from __future__ import annotations

import importlib.util
import json
import plistlib
import re
import struct
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
PACKAGING_DIR = REPOSITORY_DIR / "packaging"
CATALOGS_DIR = REPOSITORY_DIR / "src" / "zapada" / "app" / "i18n"
DESKTOP_ID = "io.github.ramirojoaquin.ZapadaStudio"
LOCALIZATION_NAMESPACE = "{http://wixtoolset.org/schemas/v4/wxl}"


def load_script(name: str):
    path = REPOSITORY_DIR / "scripts" / f"{name}.py"
    specification = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = module
    specification.loader.exec_module(module)
    return module


GENERATOR = load_script("generate-installer-texts")
APP_LANGUAGES = GENERATOR.app_languages()
CULTURES = json.loads((PACKAGING_DIR / "windows" / "cultures.json").read_text(encoding="utf-8"))
WXS = (PACKAGING_DIR / "windows" / "zapada.wxs").read_text(encoding="utf-8")
CUSTOM_STRING_IDS = set(re.findall(r"!\(loc\.(Zapada\w+)\)", WXS))


def read_wxl(culture: str) -> dict[str, str]:
    root = ElementTree.parse(PACKAGING_DIR / "windows" / "loc" / f"zapada.{culture}.wxl").getroot()
    assert root.get("Culture") == culture
    return {row.get("Id"): row.get("Value") for row in root.iter(f"{LOCALIZATION_NAMESPACE}String")}


def test_the_generated_files_are_up_to_date():
    outdated = [path for path, content in GENERATOR.planned_files(GENERATOR.load_texts()).items()
                if not path.is_file() or path.read_text(encoding="utf-8") != content]
    assert not outdated, f"run scripts/generate-installer-texts.py: {outdated}"


def test_the_msi_has_one_culture_per_windows_language_and_the_english_one_first():
    assert (CULTURES[0]["culture"], CULTURES[0]["lcid"]) == ("en-US", 1033)
    lcids = [lcid for entry in CULTURES for lcid in [entry["lcid"], *entry["extraLcids"]]]
    assert len(lcids) == len(set(lcids))
    covered = {entry["language"] for entry in CULTURES}
    assert covered <= set(APP_LANGUAGES)
    assert {"es", "de", "fr", "ja", "zh_CN", "pt_BR"} <= covered


@pytest.mark.parametrize("culture", [entry["culture"] for entry in CULTURES])
def test_every_culture_has_a_wxl_with_every_custom_string_of_the_wxs(culture):
    strings = read_wxl(culture)
    assert set(strings) >= CUSTOM_STRING_IDS
    assert all(value.strip() for value in strings.values())


def test_the_texts_keep_the_installer_placeholders_out():
    for entry in CULTURES:
        for name, value in read_wxl(entry["culture"]).items():
            assert "[" not in value and "&" not in value, f"{entry['culture']} {name}"


def test_the_wxs_takes_every_visible_text_from_the_localization_and_the_language_from_a_define():
    assert 'Language="$(ZapadaLanguage)"' in WXS
    assert 'ProductCode="$(ProductCode)"' in WXS
    root = ElementTree.fromstring(WXS)
    for element in root.iter():
        for attribute in ("Text", "Title", "Message", "DowngradeErrorMessage", "Description"):
            value = element.get(attribute)
            if value and element.tag.endswith(("Control", "Dialog", "ProgressText", "MajorUpgrade", "Shortcut")):
                is_bitmap = value in {"WixUI_Bmp_Dialog", "WixUI_Bmp_Banner"}
                assert "!(loc." in value or is_bitmap, f"{element.tag} {attribute}={value}"


def test_info_plist_lists_every_app_language():
    plist = plistlib.loads((PACKAGING_DIR / "macos" / "Info.plist").read_bytes().replace(b"@VERSION@", b"1.0.0"))
    expected = {GENERATOR.apple_language(language) for language in APP_LANGUAGES}
    assert set(plist["CFBundleLocalizations"]) == expected
    assert plist["CFBundleDevelopmentRegion"] == "en"
    for code in expected:
        strings = PACKAGING_DIR / "macos" / "lproj" / f"{code}.lproj" / "InfoPlist.strings"
        assert "NSMicrophoneUsageDescription" in strings.read_text(encoding="utf-8"), code


def test_the_desktop_file_has_a_translated_name_and_comment_for_every_language():
    lines = (PACKAGING_DIR / "linux" / f"{DESKTOP_ID}.desktop").read_text(encoding="utf-8").splitlines()
    keys = {line.split("=", 1)[0] for line in lines if "=" in line}
    assert {"GenericName", "Comment"} <= keys
    for language in APP_LANGUAGES:
        if language != "en":
            assert {f"GenericName[{language}]", f"Comment[{language}]"} <= keys, language
    assert len(lines) == len(set(lines))


def test_the_metainfo_has_a_translated_summary_and_description_for_every_language():
    root = ElementTree.parse(PACKAGING_DIR / "linux" / f"{DESKTOP_ID}.metainfo.xml").getroot()
    language_attribute = "{http://www.w3.org/XML/1998/namespace}lang"
    summaries = {element.get(language_attribute) for element in root.findall("summary")}
    paragraphs = {element.get(language_attribute) for element in root.find("description").findall("p")}
    expected = {None, *(language for language in APP_LANGUAGES if language != "en")}
    assert summaries == paragraphs == expected


def bitmap_size(path: Path) -> tuple[int, int, int]:
    header = path.read_bytes()[:30]
    assert header[:2] == b"BM"
    width, height = struct.unpack("<ii", header[18:26])
    return width, abs(height), struct.unpack("<H", header[28:30])[0]


def test_the_wixui_bitmaps_have_the_size_wixui_expects_and_the_wxs_uses_them():
    assert bitmap_size(PACKAGING_DIR / "windows" / "WixUIBannerBmp.bmp")[:2] == (493, 58)
    assert bitmap_size(PACKAGING_DIR / "windows" / "WixUIDialogBmp.bmp")[:2] == (493, 312)
    for variable in ("WixUIBannerBmp", "WixUIDialogBmp"):
        assert f'Id="{variable}" Value="$(sys.SOURCEFILEDIR){variable}.bmp"' in WXS


def png_size(path: Path) -> tuple[int, int]:
    return struct.unpack(">II", path.read_bytes()[16:24])


def test_the_dmg_background_has_a_retina_twin_matching_the_window_of_the_build_script():
    assert png_size(PACKAGING_DIR / "macos" / "dmg-background.png") == (600, 380)
    assert png_size(PACKAGING_DIR / "macos" / "dmg-background@2x.png") == (1200, 760)
    script = (REPOSITORY_DIR / "scripts" / "build-macos.sh").read_text(encoding="utf-8")
    assert "--window-size 600 380" in script and "--icon \"Zapada Studio.app\" 150 190" in script
    assert "--app-drop-link 450 190" in script and "--volicon" in script and "--background" in script


def test_the_msi_and_the_workflow_embed_and_verify_every_language():
    build = (REPOSITORY_DIR / "scripts" / "build-windows.ps1").read_text(encoding="utf-8")
    assert "wix msi transform -acceptEula wix7 -t language" in build and "embed-windows-transforms.ps1" in build
    verify = (REPOSITORY_DIR / "scripts" / "verify-windows-languages.ps1").read_text(encoding="utf-8")
    assert "_Storages" in verify and "Property(7)" in verify
    workflow = (REPOSITORY_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "verify-windows-languages.ps1" in workflow
