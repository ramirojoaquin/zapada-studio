"""Nothing widens the window or cuts a text, at 1600 x 1000 with the sidebar open, in English and in Spanish.

With real clicks on the whole window and the theme of the app (the widths depend on its style sheet): each family of
viewers from the Viewer menu (and the drums from the Part menu), Split, each panel of the sidebar, the jobs panel and
the Play along popover. On each screen the window stays at 1600 x 1000 and no visible label, combo or button asks for
more width (or height) than it has (tests/layout_checks.py).

The bars of the viewers compact by levels like the transport (compact_bar.py); what does not fit goes to the More
menu, which is also tested with clicks. The player of the mix is a double (tests/mix_player_double.py)."""
from __future__ import annotations

import functools
import itertools

import pytest
from curated_work import write_curation
from layout_checks import find_clipped_scroll_contents, find_cut_texts
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QRect, QSettings, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLayout, QPushButton, QWidget
from test_mix_ui_e2e import make_band_work
from test_stage_e2e import BASS_NOTES, click, click_in_popup, open_lane_part

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.audio.mix_state import MixState, PartMode, YourPart
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEWERS
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

WINDOW_SIZE = QSize(1600, 1000)
LANGUAGES = ("en", "es")
# The drum viewer only suits a part without pitches: it opens by choosing the drums in the Part menu.
PITCHED_VIEWERS = tuple(viewer for viewer in VIEWERS if viewer != "drum-kit")
HEADER_VIEWER_BUTTON = 1
HEADER_SPLIT_BUTTON = 2


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, dark_theme):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(WINDOW_SIZE)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    window.work_view.mix.popover.hide()
    window.jobs_dock.hide()
    window.work_view.shutdown()


@pytest.fixture
def band_work(tmp_path):
    """A band work: Others curated (Winds, Organ, the doubtful and discarded ones), some of Others folded into Guitar,
    the bass transcribed and the piano as my part muted (the longest subtitles of the rows)."""
    mix = MixState(is_your_part_enabled=True, your_part=YourPart("piano", PartMode.MUTED))
    root = make_band_work(tmp_path / "banda", mix=mix)
    paths = WorkPaths(root)
    write_curation(paths, 2.0)
    write_notes_file(paths.root / "Transcription" / "midi" / "track-bass.notes.json", "track-bass", BASS_NOTES, [])
    return root


def open_work(qtbot, window, root) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(100)


def settle(qtbot) -> None:
    """Lets the bars finish relaying (they compact again as soon as the event loop comes back)."""
    QApplication.processEvents()
    qtbot.wait(30)


def widest_minimums(window, count: int = 30) -> str:
    """The visible widgets that ask for the most width, to tell which one widened the window."""
    widgets = [widget for widget in window.findChildren(QWidget) if widget.isVisible()]
    widgets.sort(key=lambda widget: widget.minimumSizeHint().width(), reverse=True)
    return "\n".join(f"{type(widget).__name__} {widget.objectName()!r}: {widget.minimumSizeHint().width()}"
                     for widget in widgets[:count])


def assert_fits(qtbot, window, where: str, top=None) -> None:
    settle(qtbot)
    assert window.size() == WINDOW_SIZE, (
        f"{where}: the window grew to {window.width()} x {window.height()}\n{widest_minimums(window)}")
    cuts = find_cut_texts(top or window) + find_clipped_scroll_contents(top or window)
    assert not cuts, f"{where}: textos recortados:\n" + "\n".join(str(cut) for cut in cuts)


def choose_viewer(qtbot, window, viewer: str) -> None:
    click(window.header.part_buttons[HEADER_VIEWER_BUTTON])
    menu = window.work_view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    action = menu.action_for(viewer)
    assert action.isEnabled(), (viewer, action.text())
    click(menu, menu.actionGeometry(action).center())
    qtbot.waitUntil(lambda: window.work_view.stage.shown_viewers()[0] == viewer, timeout=5000)


def open_tracks(window) -> None:
    sidebar = window.work_view.sidebar
    if sidebar.is_collapsed() or sidebar.current_page() != "tracks":
        click(sidebar._buttons["tracks"])
    assert sidebar.current_page() == "tracks" and not sidebar.is_collapsed()


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_viewer_or_panel_widens_the_window_or_cuts_texts(qtbot, window, band_work, language):
    open_work(qtbot, window, band_work)
    install_language(language)
    view = window.work_view
    open_tracks(window)
    panel = view.mix.panel
    if not panel.rows["other"].is_expanded():
        click(panel.rows["other"].expand_button)
    for track in ("vocals", "drums"):
        if not panel.rows[track].is_expanded():
            click(panel.rows[track].expand_button)
    assert_fits(qtbot, window, "Tracks panel")
    click(panel.curation_section.discarded_toggle)
    assert_fits(qtbot, window, "descartadas")

    # The multitrack and, with Open on the piano lane, the stage with its viewers.
    assert_fits(qtbot, window, "multipista")
    open_lane_part(qtbot, window, "piano")
    assert_fits(qtbot, window, "parte abierta")

    for viewer in PITCHED_VIEWERS:
        choose_viewer(qtbot, window, viewer)
        assert_fits(qtbot, window, f"visor {viewer}")
    choose_viewer(qtbot, window, "piano")
    click(view.stage.panes["piano"].bar.part_button)
    click_in_popup(view.stage_slots.part_menu.rows["drums"])
    qtbot.waitUntil(lambda: view.stage.shown_viewers() == ("drum-kit",), timeout=5000)
    assert_fits(qtbot, window, "drum-kit viewer")

    click(view.stage.panes["drum-kit"].bar.part_button)
    click_in_popup(view.stage_slots.part_menu.rows["piano"])
    qtbot.waitUntil(lambda: view.stage.shown_viewers() == ("piano",), timeout=5000)
    click(window.header.part_buttons[HEADER_SPLIT_BUTTON])
    assert view.stage.shown_viewers() == ("piano", "staff")
    assert_fits(qtbot, window, "dividido")

    sidebar = view.sidebar
    for page in sidebar.pages():
        if sidebar.is_page_available(page) and page != sidebar.current_page():
            click(sidebar._buttons[page])
        assert_fits(qtbot, window, f"panel {page}")
    open_tracks(window)

    window.jobs_dock.show()
    assert_fits(qtbot, window, "Jobs panel")
    window.jobs_dock.hide()

    click(view.mix.control.part_button)
    popover = view.mix.popover
    assert popover.isVisible()
    assert_fits(qtbot, window, "Yo toco", popover)


def test_changing_the_language_relays_the_bars_at_once(qtbot, window, band_work):
    """The foot of the roll, the header chips and Scroll or Falling were cut in half until Qt finished relaying, one
    level per turn of the event loop: they must fit as soon as the language changes."""
    open_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "piano")
    open_tracks(window)
    choose_viewer(qtbot, window, "piano")
    click(window.header.part_buttons[HEADER_SPLIT_BUTTON])
    assert_fits(qtbot, window, "English")
    install_language("es")
    cuts = find_cut_texts(window)
    assert not cuts, "right after switching to Spanish:\n" + "\n".join(str(cut) for cut in cuts)
    assert_fits(qtbot, window, "en castellano")
    assert window.work_view.stage.roll_toolbar.view_mode.button("scroll").text() == "Desplazar"


def test_what_does_not_fit_in_the_viewer_bar_goes_to_the_more_menu(qtbot, window, band_work):
    """The ukulele has more options than fit with the sidebar open: the last ones go to the More menu, read whole and
    work with clicks as in the bar; with the sidebar closed they go back to the bar."""
    open_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "piano")
    open_tracks(window)
    choose_viewer(qtbot, window, "ukulele")
    view = window.work_view
    bar = view.stage.panes["ukulele"].bar
    options = view.stage.strings.option_widgets["ukulele"]
    settle(qtbot)
    assert bar.more_button.isVisible()
    assert options.compact_button.parentWidget() is bar.overflow_menu
    assert options.instrument_combo.parentWidget() is options
    assert bar.minimumWidth() <= bar.width()
    click(bar.more_button)
    assert bar.overflow_menu.isVisible()
    assert not find_cut_texts(bar.overflow_menu)
    in_menu = [slot.control for slot in bar.overflow_menu.slots if slot.control.parentWidget() is bar.overflow_menu]
    assert options.compact_button in in_menu[-2:], \
        "el chip Compacto es de las últimas opciones; la última es Notas"
    click_in_popup(options.compact_button)
    qtbot.waitUntil(lambda: view.stage.strings.settings_of("ukulele").is_compact, timeout=3000)
    bar.overflow_menu.hide()
    window.resize(2000, WINDOW_SIZE.height())  # with the Notes option the ukulele bar asks for more width
    click(window.work_view.sidebar.close_button)
    qtbot.waitUntil(lambda: not bar.more_button.isVisible(), timeout=3000)
    assert options.compact_button.parentWidget() is options and options.compact_button.isVisible()
    assert options.compact_button.isChecked()


def test_a_compact_chip_shows_its_text_in_the_tooltip(qtbot, window, band_work):
    """With the bar compact, "Back to my part" and the viewer keep only their icon and the text goes to the tooltip."""
    open_work(qtbot, window, band_work)
    open_tracks(window)
    choose_viewer(qtbot, window, "ukulele")
    bar = window.work_view.stage.panes["ukulele"].bar
    settle(qtbot)
    assert bar.compact_level >= 3
    assert bar.viewer_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert bar.viewer_button.shown_tooltip().startswith(bar.viewer_button.text() + "\n")
    assert not bar.in_label.isVisible()


def window_rect(window, widget) -> QRect:
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


def test_the_notices_do_not_cover_optimize_the_transport_or_the_jobs(qtbot, window, band_work):
    """The notices go at the bottom right of the stage, above the transport (not over Optimize and its state at the
    bottom of the Tracks panel), also with the jobs panel open and in full screen (above the transport floating over
    the video). The button of a notice still works with a click."""
    open_work(qtbot, window, band_work)
    open_lane_part(qtbot, window, "piano")
    open_tracks(window)
    view = window.work_view
    panel = view.mix.panel
    window.jobs_dock.show()
    settle(qtbot)
    actions = []
    for index in range(3):
        window.toasts.show_message(f"Aviso {index}", "error", "Ver", lambda: actions.append("ver"))
    settle(qtbot)
    host = window_rect(window, window.toasts)
    # With a part open the notices go on the work area: the strip of lanes and the stage.
    assert window_rect(window, view.stage).united(window_rect(window, view.multitrack.view)).contains(host)
    for widget in (panel.optimize_button, panel.optimize_status, view.sidebar, view.transport, window.jobs_dock):
        if widget.isVisible():
            assert not host.intersects(window_rect(window, widget)), type(widget).__name__
    assert window.size() == WINDOW_SIZE

    window.jobs_dock.hide()
    click(view.sidebar.close_button)
    # With the sidebar closed (the rail of icons stays) the notices follow the stage up to the edge.
    qtbot.waitUntil(lambda: window_rect(window, window.toasts).right() > window.width() - 100, timeout=3000)
    assert window_rect(window, view.stage).contains(window_rect(window, window.toasts))

    window.set_fullscreen(True)
    qtbot.waitUntil(lambda: view.is_fullscreen, timeout=3000)
    settle(qtbot)
    host = window_rect(window, window.toasts)
    assert not host.intersects(window_rect(window, view.transport))
    assert host.bottom() < window_rect(window, view.transport).top()
    button = window.toasts.toasts()[-1].findChildren(QPushButton)[0]
    click(button)
    assert actions == ["ver"]
    window.set_fullscreen(False)
    qtbot.waitUntil(lambda: not view.is_fullscreen, timeout=3000)


def overlapping_widgets(container) -> list[tuple[str, str]]:
    """Pairs of visible widgets of the layout of `container` that overlap (the layout squeezed them)."""
    layout = container.layout()
    # Widgets and nested layouts as QObject children: `itemAt` would leave stale QWidgetItem wrappers in the worker
    # (see compact_bar.invalidate_nested).
    direct = Qt.FindChildOption.FindDirectChildrenOnly
    shown = [widget for widget in container.findChildren(QWidget, options=direct)
             if layout.indexOf(widget) >= 0 and widget.isVisible()]
    nested = [child for child in layout.findChildren(QLayout, options=direct) if not child.geometry().isEmpty()]
    widgets = sorted([*shown, *nested], key=layout.indexOf)
    found = []
    for first, second in itertools.pairwise(widgets):
        if first.geometry().intersects(second.geometry()):
            found.append((type(first).__name__, type(second).__name__))
    return found


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_play_along_popover_does_not_squeeze_the_list_against_my_part_sounds(qtbot, window, band_work, language):
    """With the subtitle on 2 lines the layout squeezed the list and its header "Any instrument (75)" peeked below
    "MY PART SOUNDS": the panel takes the height its content asks for when it opens and when the language changes."""
    open_work(qtbot, window, band_work)
    install_language(language)
    view = window.work_view
    open_tracks(window)
    click(view.mix.control.part_button)
    popover = view.mix.popover
    settle(qtbot)
    assert popover.isVisible()
    assert overlapping_widgets(popover) == []
    assert popover.scroll.geometry().bottom() < popover.mode_label.geometry().top()
    assert popover.height() >= popover.layout().heightForWidth(popover.width())
    install_language("es" if language == "en" else "en")
    settle(qtbot)
    assert overlapping_widgets(popover) == []
    assert popover.height() >= popover.layout().heightForWidth(popover.width())
    click_in_popup(popover.option("track:bass"))
    qtbot.waitUntil(lambda: view.mix.player.mix_state().your_part.track == "bass", timeout=3000)
    assert overlapping_widgets(popover) == []
