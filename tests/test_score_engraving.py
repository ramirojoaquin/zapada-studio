"""Score engraving with Verovio: pages, continuous strip, position of the notes and transposition."""
from pathlib import Path

import pytest

from zapada.app.viewers.score.score_engraving import LAYOUT_PAGES, LAYOUT_STRIP, EngravingError, engrave

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"
INK = "#e5e7eb"


def test_the_pages_bring_notes_measures_and_the_time_map():
    engraved = engrave(FIXTURE, LAYOUT_PAGES, 0, INK)
    page = engraved.pages[0]
    assert page.notes and page.measure_ids and page.system_ids
    assert b"currentColor" not in page.svg and INK.encode() in page.svg
    assert b'class="definition-scale"' not in page.svg
    assert {glyph.staff for glyph in page.notes.values()} == {0, 1}
    timed = {note_id for entry in engraved.timemap for note_id in entry.get("on", ())}
    assert timed == set(page.notes)


def test_the_strip_is_a_single_wide_page():
    strip = engrave(FIXTURE, LAYOUT_STRIP, 0, INK)
    assert len(strip.pages) == 1
    assert strip.pages[0].width > strip.pages[0].height


def test_each_system_says_where_its_staves_are_for_their_names():
    for layout in (LAYOUT_PAGES, LAYOUT_STRIP):
        page = engrave(FIXTURE, layout, 0, INK).pages[0]
        assert len(page.system_staves) == len(page.system_ids)
        for system in page.system_staves:
            # The 2 staves of the hands, from the top, each 4 staff spaces high, and their lines start inside the page.
            assert len(system.lines) == 2
            (top, bottom), (lower_top, _) = system.lines
            assert bottom - top == pytest.approx(4 * page.staff_space, rel=0.05) and lower_top > bottom
            assert 0 < system.left < page.width / 2


def test_transposing_changes_the_drawing_and_keeps_the_timings():
    original = engrave(FIXTURE, LAYOUT_PAGES, 0, INK)
    raised = engrave(FIXTURE, LAYOUT_PAGES, 2, INK)
    assert raised.transpose == 2
    assert raised.pages[0].svg != original.pages[0].svg
    assert [entry["qstamp"] for entry in raised.timemap] == [entry["qstamp"] for entry in original.timemap]


def test_an_unreadable_file_gives_a_coded_error(tmp_path):
    broken = tmp_path / "broken.musicxml"
    broken.write_text("not musicxml")
    with pytest.raises(EngravingError) as error:
        engrave(broken, LAYOUT_PAGES, 0, INK)
    assert error.value.info.code == "score-render-failed"
    assert error.value.info.params["name"] == "broken.musicxml"


def test_recording_from_a_background_thread_is_possible():
    import threading
    result = []
    thread = threading.Thread(target=lambda: result.append(engrave(FIXTURE, LAYOUT_PAGES, 0, INK)))
    thread.start()
    thread.join()
    assert result and result[0].pages[0].notes
