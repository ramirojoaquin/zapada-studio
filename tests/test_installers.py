"""Los instaladores que reemplazan a los scripts de shell: descargas verificadas, piano, lanzador y traducciones."""
from __future__ import annotations

import io
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.project import PROJECT_ROOT, read_description
from zapada.runtime import installers, locations


def make_tar(path: Path, mode: str, files: dict[str, bytes]) -> None:
    with tarfile.open(path, mode) as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))


def test_el_primer_componente_se_descarta_como_strip_components_1():
    members = [tarfile.TarInfo("raiz"), tarfile.TarInfo("raiz/a.sfz"), tarfile.TarInfo("raiz/sub/b.flac")]
    assert [member.name for member in installers.strip_first_component(members)] == ["a.sfz", "sub/b.flac"]


def test_el_piano_se_descomprime_a_su_carpeta_sin_dejar_el_partial(tmp_path):
    archive = tmp_path / "piano.tar.bz2"
    make_tar(archive, "w:bz2", {"Salamander/piano.sfz": b"sfz", "Salamander/samples/a.flac": b"audio"})
    destination = tmp_path / "salamander"
    installers.extract_piano(archive, destination)
    assert (destination / "piano.sfz").read_bytes() == b"sfz"
    assert (destination / "samples" / "a.flac").read_bytes() == b"audio"
    assert not (tmp_path / "salamander.partial").exists()


def test_piano_extraction_replaces_a_folder_left_by_an_interrupted_install(tmp_path):
    archive = tmp_path / "piano.tar.bz2"
    make_tar(archive, "w:bz2", {"Salamander/piano.sfz": b"new"})
    destination = tmp_path / "salamander"
    (destination / "samples").mkdir(parents=True)
    (destination / "old.sfz").write_bytes(b"old")
    installers.extract_piano(archive, destination)
    assert (destination / "piano.sfz").read_bytes() == b"new"
    assert not (destination / "old.sfz").exists()


def test_el_piano_con_otro_sha1_se_rechaza(tmp_path, monkeypatch):
    def fake_download(requested, directory, connections=0):
        (directory / requested.name).write_bytes(b"otro archivo")
        return directory / requested.name

    monkeypatch.setattr(installers, "download", fake_download)
    with pytest.raises(CodedError) as error:
        installers.install_salamander(tmp_path)
    assert error.value.info.code == "model-hash"
    assert not (tmp_path / installers.SALAMANDER_FOLDER).exists()


def test_el_piano_ya_instalado_no_se_vuelve_a_bajar(tmp_path, monkeypatch, capsys):
    folder = tmp_path / installers.SALAMANDER_FOLDER
    folder.mkdir()
    (folder / installers.SALAMANDER_SFZ).write_text("sfz", encoding="utf-8")
    monkeypatch.setattr(installers, "download", lambda *arguments: pytest.fail("no debía bajar nada"))
    assert installers.install_salamander(tmp_path) == folder
    assert "ya instalado" in capsys.readouterr().out


def test_en_windows_solo_baja_el_piano_y_explica_el_paso_manual_de_sfizz(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(installers, "install_salamander", lambda root: root / installers.SALAMANDER_FOLDER)
    monkeypatch.setattr(installers, "build_sfizz", lambda *arguments: pytest.fail("no se compila en Windows"))
    assert installers.install_piano_sound(tmp_path) == 0
    assert installers.SFIZZ_WINDOWS_STEP in capsys.readouterr().out


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_sin_cmake_en_linux_y_macos_pide_instalarlo(platform, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(installers, "install_salamander", lambda root: root / installers.SALAMANDER_FOLDER)
    monkeypatch.setattr(installers.shutil, "which", lambda name, **keywords: None)
    assert installers.install_piano_sound(tmp_path) == 1
    assert "Falta cmake" in capsys.readouterr().out


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_el_lanzador_de_escritorio_no_aplica_fuera_de_linux(platform, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert installers.install_desktop() == 0
    assert "no aplica" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


def test_el_lanzador_de_escritorio_se_instala_en_linux_con_su_icono(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(installers.shutil, "which", lambda name, **keywords: None)
    assert installers.install_desktop() == 0
    entry = (tmp_path / "applications" / "zapada-studio.desktop").read_text(encoding="utf-8")
    assert f"Exec={sys.executable} -m zapada app" in entry
    assert "Icon=zapada\n" in entry
    # La descripción sale del proyecto: no queda una vieja escrita a mano en el instalador.
    assert f"Comment={read_description()}\n" in entry
    assert "Keywords=" in entry
    assert (tmp_path / "icons" / "hicolor" / "scalable" / "apps" / "zapada.svg").is_file()
    for pixels in (16, 32, 48, 64, 128, 256, 512):
        assert (tmp_path / "icons" / "hicolor" / f"{pixels}x{pixels}" / "apps" / "zapada.png").is_file()


def test_an_appimage_adds_itself_to_the_menu_once_and_again_when_moved(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(installers.shutil, "which", lambda name, **keywords: None)
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert not installers.ensure_appimage_desktop_entry()
    monkeypatch.setenv("APPIMAGE", "/home/ana/Aplicaciones/Zapada Studio-1.0.0-x86_64.AppImage")
    assert installers.ensure_appimage_desktop_entry()
    entry = tmp_path / "applications" / "zapada-studio.desktop"
    assert 'Exec="/home/ana/Aplicaciones/Zapada Studio-1.0.0-x86_64.AppImage"\n' in entry.read_text(encoding="utf-8")
    assert not installers.ensure_appimage_desktop_entry()
    monkeypatch.setenv("APPIMAGE", "/home/ana/.local/bin/Zapada-Studio.AppImage")
    assert installers.ensure_appimage_desktop_entry()
    assert "Exec=/home/ana/.local/bin/Zapada-Studio.AppImage\n" in entry.read_text(encoding="utf-8")


def test_an_appimage_without_fuse_keeps_running_extracted_from_the_menu():
    environ = {"APPIMAGE": "/home/ana/.local/bin/Zapada-Studio.AppImage", "APPIMAGE_EXTRACT_AND_RUN": "1"}
    assert installers.desktop_command(environ) == "env APPIMAGE_EXTRACT_AND_RUN=1 /home/ana/.local/bin/Zapada-Studio.AppImage"


def test_las_fuentes_a_traducir_excluyen_las_de_su_propia_tr_y_suman_las_visualizaciones(tmp_path):
    for name in ("main_window.py", "keyboard.py", "falling_roll.py", "jobs.py"):
        (tmp_path / name).write_text("", encoding="utf-8")
    names = [path.name for path in installers.translation_sources(tmp_path)]
    assert names == ["jobs.py", "main_window.py", "visualization_strings.py"]


def test_las_fuentes_a_traducir_incluyen_los_subpaquetes_una_sola_vez(tmp_path):
    for relative in ("main_window.py", "work/work_view.py", "viewers/piano/keyboard.py",
                     "i18n/visualization_strings.py"):
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text("", encoding="utf-8")
    sources = [path.relative_to(tmp_path).as_posix() for path in installers.translation_sources(tmp_path)]
    assert sources == ["main_window.py", "work/work_view.py", "i18n/visualization_strings.py"]


def test_el_avance_de_una_descarga_se_imprime_cada_10_por_ciento(capsys):
    report = installers.progress_printer("modelo")
    for done in (1, 5, 9, 10, 15, 100):
        report(done, 100)
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["modelo: 0 %", "modelo: 10 %", "modelo: 100 %"]


def test_los_comandos_del_cli_llaman_a_cada_instalador(monkeypatch):
    calls = []
    monkeypatch.setattr(installers, "install_piano_sound", lambda: calls.append("piano") or 0)
    monkeypatch.setattr(installers.addons, "install_tessdata", lambda on_bytes: calls.append("tessdata"))
    monkeypatch.setattr(installers, "install_desktop", lambda: calls.append("desktop") or 0)
    monkeypatch.setattr(installers, "update_translations", lambda: calls.append("translations") or 0)
    assert [installers.run_install_piano_sound([]), installers.run_install_tessdata([]),
            installers.run_install_desktop([]), installers.run_update_translations([])] == [0] * 4
    assert calls == ["piano", "tessdata", "desktop", "translations"]


def test_la_raiz_del_piano_se_puede_cambiar_por_variable(monkeypatch, tmp_path):
    monkeypatch.delenv("ZAPADA_PIANO_ROOT", raising=False)
    monkeypatch.delenv("ZAPADA_SOUNDS_DIR", raising=False)
    monkeypatch.setenv("ZAPADA_DATA_DIR", str(tmp_path / "data"))
    assert locations.piano_dir() == tmp_path / "data" / "sounds" / "piano"
    monkeypatch.setenv("ZAPADA_PIANO_ROOT", str(tmp_path))
    assert locations.piano_dir() == tmp_path


def test_la_descripcion_del_proyecto_es_la_de_pyproject():
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject:
        expected = tomllib.load(pyproject)["project"]["description"]
    assert read_description() == expected
