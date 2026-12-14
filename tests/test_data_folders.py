"""The library and temporary files folders chosen at install or first start (zapada.runtime.data_folders) and the
Windows installer's source (packaging/windows/zapada.wxs, checked structurally: WiX does not run here). All locations
live in temporary folders."""
from __future__ import annotations

import tomllib
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from zapada.cli import COMMANDS
from zapada.runtime import data_folders, locations

WXS = Path(__file__).resolve().parents[1] / "packaging" / "windows" / "zapada.wxs"
NAMESPACE = {"w": "http://wixtoolset.org/schemas/v4/wxs"}


def tag(name: str) -> str:
    return "{" + NAMESPACE["w"] + "}" + name


@pytest.fixture
def environment(tmp_path) -> dict[str, str]:
    return {locations.CONFIG_DIR_VARIABLE: str(tmp_path / "config")}


def read_paths(environment) -> dict:
    with locations.config_file(environment).open("rb") as stream:
        return tomllib.load(stream)["paths"]


def test_the_chosen_folders_are_written_to_config_and_resolved(environment, tmp_path):
    data_folders.configure_data_folders(tmp_path / "songs", tmp_path / "temporary", environment)
    assert read_paths(environment) == {"library": str(tmp_path / "songs"), "cache": str(tmp_path / "temporary")}
    assert locations.resolve(locations.PROJECTS, environment) == tmp_path / "songs" / "Projects"
    assert locations.resolve(locations.PROXIES, environment) == tmp_path / "temporary" / "proxies"
    assert data_folders.is_chosen(environment)


def test_nothing_chosen_writes_nothing_and_keeps_the_other_keys(environment, tmp_path):
    assert not data_folders.is_chosen(environment)
    data_folders.configure_data_folders(None, None, environment)
    assert not locations.config_file(environment).exists()
    locations.update_configured_paths({locations.DATA: tmp_path / "data"}, environment)
    data_folders.configure_data_folders(tmp_path / "songs", None, environment)
    assert read_paths(environment) == {"data": str(tmp_path / "data"), "library": str(tmp_path / "songs")}
    assert data_folders.is_chosen(environment)


def test_choosing_the_default_again_removes_the_key(environment, tmp_path):
    data_folders.configure_data_folders(tmp_path / "songs", tmp_path / "temporary", environment)
    data_folders.configure_data_folders(locations.default_library_dir(), data_folders.default_cache_dir(), environment)
    assert read_paths(environment) == {}


def test_a_variable_counts_as_chosen(environment, tmp_path):
    assert data_folders.is_chosen({**environment, "ZAPADA_CACHE_DIR": str(tmp_path)})


def test_the_installer_command_writes_the_folders(environment, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(locations.CONFIG_DIR_VARIABLE, environment[locations.CONFIG_DIR_VARIABLE])
    # The installer appends "." so a trailing backslash cannot escape the quote; the path is normalized.
    code = COMMANDS["configure-paths"].run(["--library", f"{tmp_path / 'songs'}/.", "--cache", str(tmp_path / "temp")])
    assert code == 0
    assert read_paths(environment) == {"library": str(tmp_path / "songs"), "cache": str(tmp_path / "temp")}
    assert COMMANDS["configure-paths"].run(["--library", "relative/folder"]) == 1
    assert "absolute" in capsys.readouterr().err


def test_the_installer_source_has_a_one_click_default_and_an_advanced_page():
    root = ElementTree.parse(WXS).getroot()
    dialogs = {dialog.get("Id"): dialog for dialog in root.iter(tag("Dialog"))}
    assert {"ZapadaWelcomeDlg", "ZapadaAdvancedDlg"} <= dialogs.keys()
    welcome = {control.get("Id") for control in dialogs["ZapadaWelcomeDlg"]}
    assert {"Install", "Advanced"} <= welcome
    properties = {edit.get("Property") for edit in dialogs["ZapadaAdvancedDlg"].iter(tag("Control"))
                  if edit.get("Type") == "PathEdit"}
    assert properties == {"INSTALLFOLDER", "LIBRARYFOLDER", "CACHEFOLDER"}
    assert root.find(".//w:Package", NAMESPACE).get("Scope") == "perUser"
    publishes = [(p.get("Dialog"), p.get("Control"), p.get("Event"), p.get("Value"))
                 for p in root.iter(tag("Publish"))]
    assert ("ZapadaWelcomeDlg", "Install", "EndDialog", "Return") in publishes
    welcome_install = [p for p in publishes if p[:2] == ("ZapadaWelcomeDlg", "Install")]
    assert all(p[3] != "1" for p in welcome_install)


def test_the_installer_writes_the_folders_only_after_advanced():
    root = ElementTree.parse(WXS).getroot()
    action = next(a for a in root.iter(tag("CustomAction")) if a.get("Id") == "ConfigureDataFolders")
    assert "configure-paths" in action.get("ExeCommand") and "[LIBRARYFOLDER]" in action.get("ExeCommand")
    scheduled = next(c for c in root.iter(tag("Custom")) if c.get("Action") == "ConfigureDataFolders")
    assert 'CUSTOMDATAFOLDERS = "1"' in scheduled.get("Condition")
    sets_flag = [p for p in root.iter(tag("Publish")) if p.get("Property") == "CUSTOMDATAFOLDERS"]
    assert [p.get("Dialog") for p in sets_flag] == ["ZapadaAdvancedDlg"]
    # The app starts only from the exit dialog's Finish, after the whole execute sequence (folders included) ran.
    assert not [c for c in root.iter(tag("Custom")) if c.get("Action") == "LaunchApp"]
    finish = [p for p in root.iter(tag("Publish")) if p.get("Value") == "LaunchApp"]
    assert [(p.get("Dialog"), p.get("Control")) for p in finish] == [("ExitDialog", "Finish")]
