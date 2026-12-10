"""Lógica de la biblioteca: búsqueda de obras, nombres y conversión de obra rápida a proyecto."""
import json
from pathlib import Path

import pytest

from zapada.works import library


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


def test_miniatura_va_a_analysis_y_se_escribe_en_un_parcial(tmp_path):
    from zapada.works.work import WorkPaths
    destino = library.thumbnail_file(WorkPaths(tmp_path / "obra"))
    assert destino.name == "thumb.jpg" and destino.parent.name == "analysis"
    comando = library.build_thumbnail_command("ffmpeg", tmp_path / "v.mp4", destino, 12.345)
    assert comando[0] == "ffmpeg"
    assert comando[comando.index("-ss") + 1] == "12.35"
    assert comando[-1] == str(destino.with_name("thumb.partial.jpg"))
    assert library.thumbnail_seconds(100.0) == pytest.approx(20.0)


@pytest.mark.parametrize("content", ["[]", "3", json.dumps({"version": 1, "title": "x", "duration": "abc"})])
def test_find_works_skips_or_tolerates_an_odd_work_and_lists_the_others(tmp_path, content):
    projects = tmp_path / "projects"
    crear_obra(projects, "Good", "Good work")
    odd = crear_obra(projects, "Odd", "Odd work")
    (odd / "Transcripcion" / "obra.json").write_text(content)
    titles = {work.title for work in library.find_works(projects, tmp_path / "quick")}
    assert "Good work" in titles
    assert titles <= {"Good work", "x"}


def test_a_non_numeric_duration_reads_as_zero(tmp_path):
    root = crear_obra(tmp_path / "projects", "Odd", "x")
    (root / "Transcripcion" / "obra.json").write_text(json.dumps({"version": 1, "title": "x", "duration": "abc"}))
    [work] = library.find_works(tmp_path / "projects", tmp_path / "quick")
    assert work.duration == 0.0


def test_a_user_folder_named_partitura_is_never_owned_by_the_work(tmp_path):
    root = crear_obra(tmp_path / "projects", "Song", "Song")
    (root / "Partitura").mkdir()
    (root / "Partitura" / "mine.pdf").write_bytes(b"%PDF")
    assert library.owned_paths(root) == [root.resolve() / "Transcripcion"]
