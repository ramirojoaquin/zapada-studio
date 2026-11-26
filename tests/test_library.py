"""Lógica de la biblioteca: búsqueda de obras, nombres y conversión de obra rápida a proyecto."""
import json
from pathlib import Path

import pytest

from piano_lab import library


def crear_obra(base: Path, nombre: str, titulo: str, con_notas: bool = False) -> Path:
    root = base / nombre
    transcripcion = root / "Transcripcion"
    (transcripcion / "midi").mkdir(parents=True)
    (transcripcion / "obra.json").write_text(json.dumps({"version": 1, "title": titulo, "duration": 61.0}))
    if con_notas:
        (transcripcion / "midi" / "audio.notes.json").write_text("{}")
    return root


def test_find_works_junta_proyectos_y_rapidas(tmp_path):
    proyectos, rapidas = tmp_path / "projects", tmp_path / "quick"
    crear_obra(proyectos, "A", "Obra A", con_notas=True)
    crear_obra(rapidas, "20260101-000000-abc", "Rapida")
    (proyectos / "sin-obra").mkdir()
    obras = library.find_works(proyectos, rapidas)
    assert {obra.title for obra in obras} == {"Obra A", "Rapida"}
    por_titulo = {obra.title: obra for obra in obras}
    assert por_titulo["Obra A"].sources == ("audio",)
    assert por_titulo["Obra A"].is_quick is False
    assert por_titulo["Rapida"].is_quick is True


def test_find_works_omite_obra_con_json_roto(tmp_path):
    proyectos = tmp_path / "projects"
    root = crear_obra(proyectos, "Rota", "x")
    (root / "Transcripcion" / "obra.json").write_text("{no es json")
    assert library.find_works(proyectos, tmp_path / "quick") == []


def test_sanitize_work_name_quita_separadores():
    assert library.sanitize_work_name('  .Chopin: "Balada/1"  ') == "Chopin Balada 1"
    with pytest.raises(library.LibraryError):
        library.sanitize_work_name(" / ")


def test_project_dir_for_rechaza_nombre_existente(tmp_path):
    crear_obra(tmp_path, "Existe", "x")
    with pytest.raises(library.LibraryError):
        library.project_dir_for("Existe", tmp_path)
    assert library.project_dir_for("Nueva", tmp_path) == tmp_path / "Nueva"


def test_convert_quick_to_project_mueve_la_carpeta(tmp_path):
    proyectos, rapidas = tmp_path / "projects", tmp_path / "quick"
    rapida = crear_obra(rapidas, "q1", "Rapida")
    destino = library.convert_quick_to_project(rapida, "Mi obra", proyectos, rapidas)
    assert destino == proyectos / "Mi obra"
    assert (destino / "Transcripcion" / "obra.json").is_file()
    assert not rapida.exists()


def test_convert_quick_to_project_no_pisa_nada(tmp_path):
    proyectos, rapidas = tmp_path / "projects", tmp_path / "quick"
    rapida = crear_obra(rapidas, "q1", "Rapida")
    existente = crear_obra(proyectos, "Mi obra", "Otra")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(rapida, "Mi obra", proyectos, rapidas)
    assert rapida.exists()
    assert json.loads((existente / "Transcripcion" / "obra.json").read_text())["title"] == "Otra"


def test_convert_quick_to_project_rechaza_carpeta_fuera_de_rapidas(tmp_path):
    proyectos, rapidas = tmp_path / "projects", tmp_path / "quick"
    ajena = crear_obra(tmp_path / "otra", "x", "x")
    with pytest.raises(library.LibraryError):
        library.convert_quick_to_project(ajena, "N", proyectos, rapidas)
