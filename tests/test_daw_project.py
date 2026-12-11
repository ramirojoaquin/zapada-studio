"""DAWproject of a work (COMP-20): validates against Bitwig's published Project.xsd (MIT) and carries tracks, notes,
tempo and markers."""
import zipfile
from pathlib import Path

import pytest
from lxml import etree
from sample_work import make_sample_work

from zapada.works.daw_project import export_dawproject

FIXTURES = Path(__file__).parent / "fixtures" / "dawproject"


def validate(document: bytes, schema_name: str) -> etree._Element:
    schema = etree.XMLSchema(etree.parse(str(FIXTURES / schema_name)))
    parsed = etree.fromstring(document)
    schema.assertValid(parsed)
    return parsed


@pytest.fixture
def exported(tmp_path):
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "obra.dawproject"
    count = export_dawproject(paths.root, destination)
    return destination, count


def test_the_project_and_the_metadata_validate_against_the_published_schemas(exported):
    destination, count = exported
    assert count == 4
    with zipfile.ZipFile(destination) as archive:
        project = validate(archive.read("project.xml"), "Project.xsd")
        metadata = validate(archive.read("metadata.xml"), "MetaData.xsd")
    assert project.get("version") == "1.0"
    assert metadata.findtext("Title") == "Obra de prueba" and metadata.findtext("Artist") == "Banda"


def test_it_carries_the_stems_the_notes_the_tempo_and_the_markers(exported):
    destination, _count = exported
    with zipfile.ZipFile(destination) as archive:
        names = set(archive.namelist())
        project = etree.fromstring(archive.read("project.xml"))
    assert {"audio/bass.flac", "audio/drums.flac"} <= names
    assert [track.get("name") for track in project.iterfind("Structure/Track[@contentType='audio']")][:2] == [
        "bass", "drums"]
    assert len(project.findall(".//Audio")) == 2 and len(project.findall(".//Notes")) == 2
    assert [note.get("key") for note in project.find(".//Notes").iterfind("Note")] == ["36", "38"]
    assert project.find("Transport/Tempo").get("unit") == "bpm"
    assert [marker.get("name") for marker in project.iterfind("Arrangement/Markers/Marker")] == [
        "Intro", "Estribillo"]


def test_without_stems_it_carries_only_the_notes_and_still_validates(tmp_path):
    paths = make_sample_work(tmp_path / "work")
    destination = tmp_path / "solo-notas.dawproject"
    assert export_dawproject(paths.root, destination, include_stems=False) == 2
    with zipfile.ZipFile(destination) as archive:
        assert not [name for name in archive.namelist() if name.startswith("audio/")]
        validate(archive.read("project.xml"), "Project.xsd")
