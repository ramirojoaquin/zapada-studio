"""The MusicXML 3.0 an export is written as: the version and DOCTYPE it declares, what 3.1 and 4.0 added that is
removed, and the compressed `.mxl` package (zip layout of the MusicXML specification)."""
from __future__ import annotations

import io
import xml.etree.ElementTree as ElementTree
import zipfile

import pytest

from zapada.score.musicxml_compat import (
    CONTAINER_PATH,
    ELEMENTS_3_0,
    NEWER_ATTRIBUTES,
    musicxml_package,
    to_musicxml_3_0,
)

SCORE_4_0 = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="4.0">
  <work><work-title>Song</work-title></work>
  <credit id="c1" page="1"><credit-words id="w1">Song</credit-words></credit>
  <part-list><score-part id="P1"><part-name>Piano</part-name>
    <part-link xlink:href="piano.xml" xmlns:xlink="http://www.w3.org/1999/xlink"/>
    <score-instrument id="P1-I1"><instrument-name>Piano</instrument-name></score-instrument>
    <player id="pl1"><player-name>Pianist</player-name></player>
  </score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time id="t1"><beats>4</beats><beat-type>4</beat-type></time>
        <for-part><part-clef><sign>G</sign><line>2</line></part-clef><part-transpose><chromatic>0</chromatic>
        </part-transpose></for-part></attributes>
      <direction><direction-type><swing><straight/></swing></direction-type></direction>
      <direction id="d1"><direction-type><words id="x">Swing</words><swing><straight/></swing></direction-type>
        <sound tempo="100"/></direction>
      <harmony><numeral><numeral-root>1</numeral-root></numeral></harmony>
      <harmony><root><root-step>C</root-step></root><kind>major</kind></harmony>
      <note id="n1" print-leger="no"><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>
        <type>whole</type><notehead smufl="noteheadBlack">normal</notehead>
        <notations><ornaments><smear/></ornaments><slur id="s1" type="start" number="1"/></notations></note>
      <listen><assess type="yes"/></listen>
    </measure>
  </part>
</score-partwise>
"""


def tags_and_attributes(root: ElementTree.Element) -> tuple[set[str], set[tuple[str, str]]]:
    tags = {element.tag for element in root.iter()}
    attributes = {(element.tag, name) for element in root.iter() for name in element.attrib}
    return tags, attributes


def test_the_document_declares_musicxml_3_0_in_its_version_and_its_doctype():
    text = to_musicxml_3_0(SCORE_4_0.encode()).decode()
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC '
                           '"-//Recordare//DTD MusicXML 3.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">')
    assert ElementTree.fromstring(text.split("\n", 2)[2]).get("version") == "3.0"
    assert "4.0" not in text


def test_nothing_newer_than_3_0_is_left():
    root = ElementTree.fromstring(to_musicxml_3_0(SCORE_4_0.encode()).split(b"\n", 2)[2])
    tags, attributes = tags_and_attributes(root)
    assert tags <= ELEMENTS_3_0
    assert not [pair for pair in attributes if pair[1] in NEWER_ATTRIBUTES.get(pair[0], ())]
    assert {"for-part", "listen", "swing", "player", "numeral"}.isdisjoint(tags)
    assert not [name for tag, name in attributes if name == "id" and tag in ("note", "credit", "time", "words")]
    assert root.find(".//notehead").attrib == {} and root.find(".//note").attrib == {}


def test_what_the_score_says_in_3_0_is_kept():
    root = ElementTree.fromstring(to_musicxml_3_0(SCORE_4_0.encode()).split(b"\n", 2)[2])
    assert root.findtext(".//work-title") == "Song" and root.findtext(".//note/pitch/step") == "C"
    assert root.find(".//slur").get("type") == "start" and root.find(".//score-instrument").get("id") == "P1-I1"
    assert root.findtext(".//harmony/root/root-step") == "C" and len(root.findall(".//harmony")) == 1
    assert [sound.get("tempo") for sound in root.iter("sound")] == ["100"]


def test_a_part_left_empty_by_the_removal_goes_too():
    root = ElementTree.fromstring(to_musicxml_3_0(SCORE_4_0.encode()).split(b"\n", 2)[2])
    directions = root.findall(".//direction")
    assert len(directions) == 1 and directions[0].findtext("direction-type/words") == "Swing"
    assert root.find(".//ornaments") is None and root.find(".//notations/slur") is not None


def test_a_timewise_score_gets_the_timewise_doctype():
    text = to_musicxml_3_0(b'<score-timewise version="4.0"><part-list/></score-timewise>').decode()
    assert "MusicXML 3.0 Timewise//EN" in text and "timewise.dtd" in text


@pytest.mark.parametrize("content", [b"<html/>", b"not xml at all"])
def test_a_document_that_is_not_a_score_is_refused(content):
    with pytest.raises(ValueError, match="MusicXML"):
        to_musicxml_3_0(content)


def test_the_package_is_a_zip_with_the_stored_mimetype_first_and_the_container_naming_the_root_file():
    musicxml = to_musicxml_3_0(SCORE_4_0.encode())
    packed = musicxml_package(musicxml, "Song & Co.musicxml")
    with zipfile.ZipFile(io.BytesIO(packed)) as archive:
        entries = archive.infolist()
        assert [entry.filename for entry in entries] == ["mimetype", CONTAINER_PATH, "Song & Co.musicxml"]
        assert entries[0].compress_type == zipfile.ZIP_STORED
        assert archive.read("mimetype") == b"application/vnd.recordare.musicxml"
        rootfile = ElementTree.fromstring(archive.read(CONTAINER_PATH)).find("rootfiles/rootfile")
        assert rootfile.get("full-path") == "Song & Co.musicxml"
        assert rootfile.get("media-type") == "application/vnd.recordare.musicxml+xml"
        assert archive.read(rootfile.get("full-path")) == musicxml
        assert entries[2].compress_type == zipfile.ZIP_DEFLATED
    assert packed.startswith(b"PK\x03\x04") and b"mimetypeapplication/vnd.recordare.musicxml" in packed[:100]
