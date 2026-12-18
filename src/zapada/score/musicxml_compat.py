"""MusicXML 3.0 for the scores we hand to other programs.

Sibelius (and other notation programs) refuse a file that declares a MusicXML version newer than the one they read;
3.0 is the version every current program opens. `to_musicxml_3_0` is the last step before an exported MusicXML is
written: it declares 3.0 (version attribute and DOCTYPE) and removes what 3.1 and 4.0 added, so the file contains only
elements and attributes of the 3.0 schema. The app's own score files are not touched.

`ELEMENTS_3_0` is the element vocabulary of the 3.0 schema (musicxml.xsd of the W3C Music Notation Community Group,
tag v3.0); `NEWER_ATTRIBUTES` lists, by element, the attributes 3.1 and 4.0 added to elements that already existed.
Tests check an export against both, so a writer that starts to emit something newer is caught.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ElementTree
import zipfile

MUSICXML_VERSION = "3.0"
MUSICXML_MEDIA_TYPE = "application/vnd.recordare.musicxml"
MUSICXML_FILE_MEDIA_TYPE = "application/vnd.recordare.musicxml+xml"
CONTAINER_PATH = "META-INF/container.xml"
DOCTYPES = {
    "score-partwise": ('<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 3.0 Partwise//EN" '
                       '"http://www.musicxml.org/dtds/partwise.dtd">'),
    "score-timewise": ('<!DOCTYPE score-timewise PUBLIC "-//Recordare//DTD MusicXML 3.0 Timewise//EN" '
                       '"http://www.musicxml.org/dtds/timewise.dtd">'),
}

ELEMENTS_3_0 = frozenset({
    "accent", "accidental", "accidental-mark", "accidental-text", "accord", "accordion-high", "accordion-low",
    "accordion-middle", "accordion-registration", "actual-notes", "alter", "appearance", "arpeggiate", "arrow",
    "arrow-direction", "arrow-style", "articulations", "artificial", "attributes", "backup", "bar-style", "barline",
    "barre", "base-pitch", "bass", "bass-alter", "bass-step", "beam", "beat-repeat", "beat-type", "beat-unit",
    "beat-unit-dot", "beater", "beats", "bend", "bend-alter", "bookmark", "bottom-margin", "bracket", "breath-mark",
    "caesura", "cancel", "capo", "chord", "chromatic", "circular-arrow", "clef", "clef-octave-change", "coda",
    "creator", "credit", "credit-image", "credit-type", "credit-words", "cue", "damp", "damp-all", "dashes",
    "defaults", "degree", "degree-alter", "degree-type", "degree-value", "delayed-inverted-turn", "delayed-turn",
    "detached-legato", "diatonic", "direction", "direction-type", "directive", "display-octave", "display-step",
    "display-text", "distance", "divisions", "doit", "dot", "double", "double-tongue", "down-bow", "duration",
    "dynamics", "effect", "elevation", "elision", "encoder", "encoding", "encoding-date", "encoding-description",
    "end-line", "end-paragraph", "ending", "ensemble", "extend", "eyeglasses", "f", "falloff", "feature", "fermata",
    "ff", "fff", "ffff", "fffff", "ffffff", "fifths", "figure", "figure-number", "figured-bass", "fingering",
    "fingernails", "first-fret", "footnote", "forward", "fp", "frame", "frame-frets", "frame-note", "frame-strings",
    "fret", "function", "fz", "glass", "glissando", "grace", "group", "group-abbreviation",
    "group-abbreviation-display", "group-barline", "group-name", "group-name-display", "group-symbol", "group-time",
    "grouping", "hammer-on", "handbell", "harmonic", "harmony", "harp-pedals", "heel", "hole", "hole-closed",
    "hole-shape", "hole-type", "humming", "identification", "image", "instrument", "instrument-abbreviation",
    "instrument-name", "instrument-sound", "instruments", "interchangeable", "inversion", "inverted-mordent",
    "inverted-turn", "ipa", "key", "key-accidental", "key-alter", "key-octave", "key-step", "kind", "laughing",
    "left-divider", "left-margin", "level", "line", "line-width", "link", "lyric", "lyric-font", "lyric-language",
    "measure", "measure-distance", "measure-layout", "measure-numbering", "measure-repeat", "measure-style",
    "membrane", "metal", "metronome", "metronome-beam", "metronome-dot", "metronome-note", "metronome-relation",
    "metronome-tuplet", "metronome-type", "mf", "midi-bank", "midi-channel", "midi-device", "midi-instrument",
    "midi-name", "midi-program", "midi-unpitched", "millimeters", "miscellaneous", "miscellaneous-field", "mode",
    "mordent", "movement-number", "movement-title", "mp", "multiple-rest", "music-font", "mute", "natural",
    "non-arpeggiate", "normal-dot", "normal-notes", "normal-type", "notations", "note", "note-size", "notehead",
    "notehead-text", "octave", "octave-change", "octave-shift", "offset", "open-string", "opus", "ornaments",
    "other-appearance", "other-articulation", "other-direction", "other-dynamics", "other-notation",
    "other-ornament", "other-percussion", "other-play", "other-technical", "p", "page-height", "page-layout",
    "page-margins", "page-width", "pan", "part", "part-abbreviation", "part-abbreviation-display", "part-group",
    "part-list", "part-name", "part-name-display", "part-symbol", "pedal", "pedal-alter", "pedal-step",
    "pedal-tuning", "per-minute", "percussion", "pitch", "pitched", "play", "plop", "pluck", "pp", "ppp", "pppp",
    "ppppp", "pppppp", "pre-bend", "prefix", "principal-voice", "print", "pull-off", "rehearsal", "relation",
    "release", "repeat", "rest", "rf", "rfz", "right-divider", "right-margin", "rights", "root", "root-alter",
    "root-step", "scaling", "schleifer", "scoop", "scordatura", "score-instrument", "score-part", "score-partwise",
    "score-timewise", "segno", "semi-pitched", "senza-misura", "sf", "sffz", "sfp", "sfpp", "sfz", "shake", "sign",
    "slash", "slash-dot", "slash-type", "slide", "slur", "snap-pizzicato", "software", "solo", "sound",
    "sounding-pitch", "source", "spiccato", "staccatissimo", "staccato", "staff", "staff-details", "staff-distance",
    "staff-layout", "staff-lines", "staff-size", "staff-tuning", "staff-type", "staves", "stem", "step", "stick",
    "stick-location", "stick-material", "stick-type", "stopped", "stress", "string", "string-mute", "strong-accent",
    "suffix", "supports", "syllabic", "system-distance", "system-dividers", "system-layout", "system-margins",
    "tap", "technical", "tenths", "tenuto", "text", "thumb-position", "tie", "tied", "time", "time-modification",
    "time-relation", "timpani", "toe", "top-margin", "top-system-distance", "touching-pitch", "transpose",
    "tremolo", "trill-mark", "triple-tongue", "tuning-alter", "tuning-octave", "tuning-step", "tuplet",
    "tuplet-actual", "tuplet-dot", "tuplet-normal", "tuplet-number", "tuplet-type", "turn", "type", "unpitched",
    "unstress", "up-bow", "vertical-turn", "virtual-instrument", "virtual-library", "virtual-name", "voice",
    "volume", "wavy-line", "wedge", "with-bar", "wood", "word-font", "words", "work", "work-number", "work-title",
})

NEWER_ATTRIBUTES: dict[str, frozenset[str]] = {
    "accidental": frozenset({"smufl"}),
    "accidental-mark": frozenset({"bracket", "id", "parentheses", "size", "smufl"}),
    "accidental-text": frozenset({"smufl"}),
    "accordion-registration": frozenset({"id"}),
    "arpeggiate": frozenset({"id", "unbroken"}),
    "arrow": frozenset({"smufl"}),
    "articulations": frozenset({"id"}),
    "barline": frozenset({"id"}),
    "bass": frozenset({"arrangement"}),
    "beam": frozenset({"id"}),
    "bend": frozenset({"shape"}),
    "bracket": frozenset({"id"}),
    "clef": frozenset({"id"}),
    "coda": frozenset({"id", "smufl"}),
    "credit": frozenset({"id"}),
    "credit-image": frozenset({"height", "id", "width"}),
    "credit-words": frozenset({"id"}),
    "damp": frozenset({"id"}),
    "damp-all": frozenset({"id"}),
    "dashes": frozenset({"id"}),
    "direction": frozenset({"id", "system"}),
    "direction-type": frozenset({"id"}),
    "doit": frozenset({"line-length"}),
    "double": frozenset({"above"}),
    "dynamics": frozenset({"id"}),
    "elision": frozenset({"smufl"}),
    "ending": frozenset({"system"}),
    "eyeglasses": frozenset({"id"}),
    "falloff": frozenset({"line-length"}),
    "fermata": frozenset({"id"}),
    "figured-bass": frozenset({"halign", "id", "placement", "valign"}),
    "frame": frozenset({"id"}),
    "glissando": frozenset({"id"}),
    "grouping": frozenset({"id"}),
    "harmony": frozenset({"arrangement", "id", "system"}),
    "harp-pedals": frozenset({"id"}),
    "image": frozenset({"height", "id", "width"}),
    "inversion": frozenset({"text"}),
    "key": frozenset({"id"}),
    "level": frozenset({"type"}),
    "lyric": frozenset({"id", "time-only"}),
    "measure": frozenset({"text"}),
    "measure-numbering": frozenset({"multiple-rest-always", "multiple-rest-range", "staff", "system"}),
    "measure-style": frozenset({"id"}),
    "metronome": frozenset({"id", "print-object"}),
    "non-arpeggiate": frozenset({"id"}),
    "notations": frozenset({"id"}),
    "note": frozenset({"id", "print-leger"}),
    "notehead": frozenset({"smufl"}),
    "octave-shift": frozenset({"id"}),
    "ornaments": frozenset({"id"}),
    "other-articulation": frozenset({"smufl"}),
    "other-direction": frozenset({"id", "smufl"}),
    "other-notation": frozenset({"id", "smufl"}),
    "other-ornament": frozenset({"smufl"}),
    "other-technical": frozenset({"smufl"}),
    "part": frozenset({"text"}),
    "pedal": frozenset({"abbreviated", "id", "number"}),
    "percussion": frozenset({"id"}),
    "plop": frozenset({"line-length"}),
    "principal-voice": frozenset({"id"}),
    "print": frozenset({"id"}),
    "rehearsal": frozenset({"id"}),
    "release": frozenset({"offset"}),
    "repeat": frozenset({"after-jump"}),
    "scoop": frozenset({"line-length"}),
    "scordatura": frozenset({"id"}),
    "score-partwise": frozenset({"text"}),
    "score-timewise": frozenset({"text"}),
    "segno": frozenset({"id", "smufl"}),
    "slide": frozenset({"id"}),
    "slur": frozenset({"id"}),
    "sound": frozenset({"id"}),
    "stick": frozenset({"dashed-circle", "parentheses"}),
    "stopped": frozenset({"smufl"}),
    "string-mute": frozenset({"id"}),
    "tap": frozenset({"hand"}),
    "technical": frozenset({"id"}),
    "tied": frozenset({"id"}),
    "time": frozenset({"id"}),
    "timpani": frozenset({"smufl"}),
    "transpose": frozenset({"id"}),
    "tremolo": frozenset({"smufl"}),
    "tuplet": frozenset({"id"}),
    "wavy-line": frozenset({"smufl"}),
    "wedge": frozenset({"id"}),
    "words": frozenset({"id"}),
}
# A parent whose only content was removed goes too (the schema asks for at least one child).
REMOVE_WHEN_EMPTY = frozenset({"direction", "direction-type", "notations", "articulations", "technical", "ornaments"})
# A chord symbol needs its root (or its function): the 4.0 roman numeral has neither in 3.0.
HARMONY_ROOTS = ("root", "function")


def to_musicxml_3_0(musicxml: bytes) -> bytes:
    """The document as MusicXML 3.0: version and DOCTYPE declared, everything newer removed. Raises `ValueError` when
    it is not a MusicXML score."""
    try:
        root = ElementTree.fromstring(musicxml)
    except ElementTree.ParseError as error:
        raise ValueError(f"not a MusicXML document: {error}") from error
    if root.tag not in DOCTYPES:
        raise ValueError(f"not a MusicXML score: <{root.tag}>")
    _strip_newer(root)
    root.set("version", MUSICXML_VERSION)
    ElementTree.indent(root, space="  ")
    body = ElementTree.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{DOCTYPES[root.tag]}\n{body}\n'.encode()


def _strip_newer(element: ElementTree.Element) -> bool:
    """Removes what 3.0 does not have from `element`; True when that left it empty and the schema asks for content."""
    for name in NEWER_ATTRIBUTES.get(element.tag, ()):
        element.attrib.pop(name, None)
    has_removed = False
    for child in list(element):
        if child.tag not in ELEMENTS_3_0:
            is_removed = True
        else:
            is_removed = _strip_newer(child) or (
                child.tag == "harmony" and all(child.find(tag) is None for tag in HARMONY_ROOTS))
        if is_removed:
            element.remove(child)
            has_removed = True
    return has_removed and element.tag in REMOVE_WHEN_EMPTY and len(element) == 0


def musicxml_package(musicxml: bytes, root_file_name: str) -> bytes:
    """The compressed MusicXML (`.mxl`): a zip whose first entry is the stored `mimetype`, then `META-INF/container.xml`
    pointing at the root file, then the root file (`root_file_name`, deflated), as the MusicXML specification asks."""
    root_file = ElementTree.Element("rootfile", {"full-path": root_file_name, "media-type": MUSICXML_FILE_MEDIA_TYPE})
    container = ElementTree.Element("container")
    ElementTree.SubElement(container, "rootfiles").append(root_file)
    ElementTree.indent(container, space="  ")
    container_xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(container, encoding="unicode")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), MUSICXML_MEDIA_TYPE, zipfile.ZIP_STORED)
        archive.writestr(CONTAINER_PATH, container_xml, zipfile.ZIP_DEFLATED)
        archive.writestr(root_file_name, musicxml, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
