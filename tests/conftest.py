"""Common test configuration."""
import faulthandler
import logging
import os
import shutil
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path

import pytest
from filelock import FileLock


def load_environment_file(path: Path) -> None:
    """Loads the KEY=VALUE variables of a `.env` without overriding the ones the environment already has; empty ones
    are ignored. That is where the paths to the machine's real sounds and models go (see `.env.example`)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip().strip("\"'")
        if value:
            os.environ.setdefault(name.strip(), value)


load_environment_file(Path(__file__).resolve().parent.parent / ".env")


def install_mpv_stub_without_libmpv() -> None:
    """python-mpv loads libmpv when imported, so a module that imports the player aborts the whole pytest collection
    when the library is missing. Without it, the `mpv` module becomes a replacement whose objects fail when used:
    tests that play nothing are collected and run, and those that need the real mpv are marked `needs_media`."""
    try:
        import mpv  # noqa: F401
    except OSError:
        pass
    else:
        return

    class ShutdownError(Exception):
        pass

    def unavailable(name: str) -> type:
        if name.startswith("__"):
            raise AttributeError(name)

        def refuse(self, *args, **kwargs):
            raise OSError(f"libmpv is not installed: mpv.{name} is unavailable")

        return type(name, (), {"__init__": refuse})

    stub = types.ModuleType("mpv")
    stub.ShutdownError = ShutdownError
    stub.__getattr__ = unavailable
    sys.modules["mpv"] = stub


install_mpv_stub_without_libmpv()

# The collection evaluates the skipif conditions (is there a piano? are there engines?) before any fixture: without
# this it would read the machine's real config.toml and decide differently from the test, which runs isolated. Each
# xdist worker inherits the variable from the controller, so only the process that creates the folder removes it.
tests_config_dir: str | None = None
if "ZAPADA_CONFIG_DIR" not in os.environ:
    tests_config_dir = tempfile.mkdtemp(prefix="zapada-tests-config-")
    os.environ["ZAPADA_CONFIG_DIR"] = tests_config_dir


@pytest.hookimpl(trylast=True)
def pytest_configure(config: pytest.Config) -> None:
    """On Windows, faulthandler also dumps every thread on each exception that libmpv's LuaJIT raises and handles
    itself, and that dump, taken while the other threads run, crashes the worker. Its crash handler is turned off
    there (the app does not enable it); the dump of a hung test (`faulthandler_timeout`) does not depend on it."""
    if sys.platform == "win32":
        faulthandler.disable()


def pytest_unconfigure(config: pytest.Config) -> None:
    if tests_config_dir is not None:
        shutil.rmtree(tests_config_dir, ignore_errors=True)

import psutil
from child_processes import stop_left_children
from PySide6.QtCore import QLocale

from zapada.app import i18n
from zapada.app.ui.main_thread_gc import install_main_thread_collector
from zapada.audio.audio_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE
from zapada.runtime import locations
from zapada.runtime.resource_budget import GPU_LOCK_VARIABLE

OBSERVED_COSTS_ENV = locations.LOCATIONS_BY_KEY[locations.OBSERVED_COSTS].variable
CHILDREN_BEFORE = pytest.StashKey[set[int]]()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item: pytest.Item):
    item.stash[CHILDREN_BEFORE] = {child.pid for child in psutil.Process().children()}
    return (yield)


# A cancelled job gets its kill after CANCEL_KILL_MILLISECONDS; the wait for the jobs of an open window allows that and
# the process to end.
WINDOW_JOBS_CANCEL_TIMEOUT_MILLISECONDS = 15_000


def cancel_jobs_of_open_windows() -> None:
    """Cancels the jobs of every main window still open and waits for them to end. pytest-qt closes the windows its
    fixtures registered before any fixture is torn down, and a window with jobs in progress would then ask whether to
    quit and block the test forever; this runs before that close, for every window fixture."""
    from PySide6.QtCore import QDeadlineTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from zapada.app.main_window import MainWindow

    windows = [widget for widget in QApplication.topLevelWidgets() if isinstance(widget, MainWindow)]
    for window in windows:
        window.queue.cancel_all()
    deadline = QDeadlineTimer(WINDOW_JOBS_CANCEL_TIMEOUT_MILLISECONDS)
    while any(window.queue.has_active_jobs() for window in windows) and not deadline.hasExpired():
        QTest.qWait(20)
    left = [f"{job.stage} ({job.status.name})" for window in windows for job in window.queue.jobs if job.is_active]
    if left:
        raise RuntimeError("Jobs still active after cancelling them at teardown: " + ", ".join(left))


@contextmanager
def quitting_when_asked():
    """Answers Yes when a main window asks whether to quit with jobs in progress, as the user closing it would.
    pytest-qt processes the pending events before it closes the windows, after the jobs were cancelled: a step queued
    there made the close ask, and the question, a modal no one answered, blocked the test until the job's timeout."""
    from PySide6.QtWidgets import QMessageBox

    from zapada.app.main_window import MainWindow

    original = QMessageBox.question

    def answer(parent, *arguments, **keywords):
        if isinstance(parent, MainWindow):
            return QMessageBox.StandardButton.Yes
        return original(parent, *arguments, **keywords)

    QMessageBox.question = answer
    try:
        yield
    finally:
        # A test that replaced the question itself had monkeypatch put the real one back meanwhile.
        if QMessageBox.question is answer:
            QMessageBox.question = original


def delete_closed_widgets() -> None:
    """Carries out the pending deleteLater calls, as returning to the event loop would."""
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent

    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    """A test ends with every child process it started already ended: one still alive after a short grace is killed
    with its descendants and the test fails. Checked after every fixture is torn down (the ones that cancel jobs and
    close windows, and monkeypatch, which some tests use on psutil itself). Before that, the jobs of the windows still
    open are cancelled, and a step queued after that is cancelled by the close itself, which never waits for an
    answer. Last, the widgets the test closed are deleted: pytest-qt asks for it with deleteLater, which only an event
    loop carries out, so a whole main window (4000 widgets) stayed alive into the next test and every theme change of
    that test polished it again (15 s each)."""
    if "zapada.app.main_window" in sys.modules:
        cancel_jobs_of_open_windows()
        with quitting_when_asked():
            result = yield
    else:
        result = yield
    delete_closed_widgets()
    left = stop_left_children(psutil.Process(), item.stash.get(CHILDREN_BEFORE, set()))
    if left:
        pytest.fail("The test left child processes alive (now killed): " + "; ".join(left), pytrace=False)
    return result


@pytest.fixture(autouse=True)
def release_kept_objects():
    """Deletes, in reverse order, the Qt objects a test registered with `qt_lifetimes.keep_alive` (see that module)."""
    yield
    if "PySide6.QtWidgets" in sys.modules:
        from qt_lifetimes import release_kept_objects as release

        release()


@pytest.fixture
def isolated_environment(monkeypatch):
    """A copy of `os.environ` for the test: code under test that sets variables (the CLI sets the CUDA allocator, the
    separation hides the GPUs from torch) changes the copy and not the process, where the next test would read them."""
    environment = os.environ.copy()
    monkeypatch.setattr(os, "environ", environment)
    return environment


def read_top_level_modules() -> set[str]:
    return {name.partition(".")[0] for name in sys.modules}


def describe_changes(label: str, before: dict, after: dict) -> list[str]:
    """One line per key of `before` and `after` that differs: what a test left changed."""
    return [f"{label} {key!r}: {before.get(key)!r} -> {after.get(key)!r}"
            for key in sorted(before.keys() | after.keys(), key=str) if before.get(key) != after.get(key)]


def read_environment() -> dict[str, str]:
    """`os.environ` without what pytest sets for each phase and what the main window publishes by design on every start
    (`AppSettings.publish_grouping`, for the readers of the track tree); those are put back by the guard without
    counting as a violation."""
    from zapada.separation.grouping import SPLIT_MODE_ENV, SPLIT_THRESHOLD_ENV

    ignored = {"PYTEST_CURRENT_TEST", SPLIT_MODE_ENV, SPLIT_THRESHOLD_ENV}
    return {name: value for name, value in os.environ.items() if name not in ignored}


def read_logging_state() -> dict:
    """The root logger's level and handlers; pytest's own capture handlers change with each phase and are left out."""
    root = logging.getLogger()
    own = {"LogCaptureHandler", "_LiveLoggingNullHandler", "_FileHandler", "_LiveLoggingStreamHandler"}
    handlers = [type(handler).__name__ + f"@{id(handler):x}" for handler in root.handlers
                if type(handler).__name__ not in own]
    return {"level": root.level, "handlers": handlers}


@pytest.fixture(autouse=True)
def guard_global_state():
    """Fails a test that leaves global state changed for the ones that follow (random order, parallel workers): the
    root logger (level and handlers), `os.environ` (change it with monkeypatch.setenv), the working directory
    (monkeypatch.chdir), a visible top-level widget (give it to qtbot.addWidget) and a thread that is not a daemon.
    The state is put back first, so a violation fails only the test that caused it. Being autouse and instantiated
    before the fixtures a test asks for, it is torn down after them, monkeypatch and qtbot included."""
    import threading

    logging_before = read_logging_state()
    environment_before = dict(os.environ)
    checked_before = read_environment()
    modules_before = read_top_level_modules()
    directory_before = os.getcwd()
    threads_before = set(threading.enumerate())
    yield
    problems: list[str] = []
    logging_after = read_logging_state()
    if logging_after != logging_before:
        root = logging.getLogger()
        problems += describe_changes("root logger", logging_before, logging_after)
        root.setLevel(logging_before["level"])
    checked_after = read_environment()
    if read_top_level_modules() - modules_before - {"zapada"}:
        # The first import of a library in the process sets its own variables (OpenMP, the torch cache folder, the
        # library path of OpenCV): once per process and not a test's doing. Only additions are let through.
        checked_after = {name: value for name, value in checked_after.items() if name in checked_before}
    if checked_after != checked_before:
        problems += describe_changes("os.environ", checked_before, checked_after)
    if dict(os.environ) != environment_before:
        os.environ.clear()
        os.environ.update(environment_before)
    if os.getcwd() != directory_before:
        problems.append(f"working directory: {directory_before} -> {os.getcwd()}")
        os.chdir(directory_before)
    if "PySide6.QtWidgets" in sys.modules:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QWidget

        # A button, label, combo or plain container without a parent is a control of a viewer bar that the test did not
        # put in a bar (the score view builds its Sync chip, caption and header controls for the bar to host); a
        # window, dialog or viewer is not. A widget the
        # offscreen export draws with WA_DontShowOnScreen never reaches a screen either.
        def is_bar_control(widget) -> bool:
            return isinstance(widget, QAbstractButton | QLabel | QComboBox) or type(widget) is QWidget

        visible = [widget for widget in QApplication.topLevelWidgets()
                   if widget.isVisible() and not is_bar_control(widget)
                   and not widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)]
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() and is_bar_control(widget):
                widget.hide()
        for widget in visible:
            problems.append(f"a top-level widget is still visible: {type(widget).__name__} "
                            f"{widget.objectName()!r} (hand it to qtbot.addWidget)")
            widget.hide()
    # The work loader's process pool keeps its management thread for the whole module (`process_pool` ends it).
    left = [thread for thread in threading.enumerate()
            if thread not in threads_before and not thread.daemon and type(thread).__name__ != "_ExecutorManagerThread"]
    for thread in left:
        thread.join(timeout=2)
    left = [thread.name for thread in left if thread.is_alive()]
    if left:
        problems.append("non-daemon threads still running: " + ", ".join(left))
    if problems:
        pytest.fail("The test left global state changed:\n  " + "\n  ".join(problems), pytrace=False)


class CountingStretchLibrary:
    """The native stretch library seen through a counter of the instances created and not yet destroyed."""

    def __init__(self, library) -> None:
        self._library = library
        self.open_count = 0

    def zapada_stretch_create(self, *arguments):
        handle = self._library.zapada_stretch_create(*arguments)
        if handle:
            self.open_count += 1
        return handle

    def zapada_stretch_destroy(self, handle) -> None:
        self._library.zapada_stretch_destroy(handle)
        self.open_count -= 1

    def __getattr__(self, name: str):
        return getattr(self._library, name)


@pytest.fixture
def open_stretcher_count(monkeypatch: pytest.MonkeyPatch):
    """Function that returns how many stretchers are open in this process since the test began."""
    from zapada.audio import stretch

    counting = CountingStretchLibrary(stretch.load_library())
    monkeypatch.setattr(stretch, "load_library", lambda: counting)
    return lambda: counting.open_count


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test sends audio to the sound card: the mixer output goes to the null device (also in child processes,
    which inherit the environment)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)


@pytest.fixture(autouse=True)
def isolate_locations(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """No test reads or writes the real config.toml or folders of the machine: the configuration and the cache go to
    temporary folders, and a test that needs other locations sets them with its ZAPADA_* variable. The data (models
    and sounds) is read from wherever it is, so the real-media tests find it."""
    isolated = tmp_path_factory.mktemp("locations")
    monkeypatch.setenv("ZAPADA_CONFIG_DIR", str(isolated / "config"))
    monkeypatch.setenv("ZAPADA_CACHE_DIR", str(isolated / "cache"))
    monkeypatch.setenv("ZAPADA_LOGS_DIR", str(isolated / "logs"))


@pytest.fixture(autouse=True)
def isolate_observed_costs(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """No test reads or writes the real observed costs of the machine (app cache)."""
    monkeypatch.setenv(OBSERVED_COSTS_ENV, str(tmp_path_factory.mktemp("observed") / "observed-costs.json"))


@pytest.fixture(autouse=True)
def restore_upcoming_notes():
    """Every test gives back the shared state of the Upcoming cue (its style and its window): a test that turned it
    off would leave the instruments without cues for the tests that run after it in the same worker."""
    from zapada.app.viewers.approach_cues import UPCOMING, UpcomingNotes

    defaults = UpcomingNotes()
    yield
    UPCOMING.cue, UPCOMING.last_style, UPCOMING.seconds = defaults.cue, defaults.last_style, defaults.seconds


@pytest.fixture(autouse=True)
def restore_application_style_sheet(qapp):
    """Every test gives back the style sheet of the shared QApplication: a theme applied by one test would otherwise
    change the size of every widget measured later in the same worker, and the result would depend on test order."""
    previous = qapp.styleSheet()
    yield
    if qapp.styleSheet() != previous:
        qapp.setStyleSheet(previous)


@pytest.fixture(scope="module", autouse=True)
def restore_module_style_sheet(qapp):
    """The same for what a module's own fixtures leave when they end (a theme module restores the dark theme, which
    sets the style sheet again): the next module in the worker would start with wider controls, and the part chips of
    a bar would not fit."""
    previous = qapp.styleSheet()
    yield
    if qapp.styleSheet() != previous:
        qapp.setStyleSheet(previous)


@pytest.fixture(autouse=True)
def park_the_pointer(qapp):
    """Every test starts with the pointer away from every window: the pointer is shared by the tests of a worker, and
    one left where a previous test moved it would hover (and show what shows on hover) whatever opens under it."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    QCursor.setPos(QPoint(-10000, -10000))


@pytest.fixture(autouse=True)
def restore_default_language(qapp):
    """Every test ends in English with the English locale: a language one test installed (or the settings dialog
    applied) and did not take back would translate, and format the numbers of, the texts asserted by the tests that
    run after it in the same worker, which change from run to run with the xdist distribution."""
    yield
    if i18n.installed_language != i18n.DEFAULT_LANGUAGE or QLocale().language() != QLocale.Language.English:
        i18n.install_language(i18n.DEFAULT_LANGUAGE)


@pytest.fixture(autouse=True)
def restore_root_log_level():
    """Every test starts with the default root log level (WARNING) and ends with it: importing an engine library
    (basic-pitch and its TensorFlow raise the root logger to ERROR) would otherwise hide the warnings that `caplog`
    reads in the tests that run after it in the same worker, which change from run to run with the xdist
    distribution."""
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    yield
    root.setLevel(logging.WARNING)


@pytest.fixture
def dark_theme(qapp):
    """The theme of the app (Fusion, dark palette, its font and style sheet) while the test lasts, as in
    main_window.run: without it the controls measure something else than in the app."""
    style_name, palette, font, style_sheet = qapp.style().name(), qapp.palette(), qapp.font(), qapp.styleSheet()
    from zapada.app.ui import theme

    theme.apply_theme(theme.DARK, qapp)
    yield
    qapp.setStyleSheet(style_sheet)
    qapp.setStyle(style_name)
    qapp.setPalette(palette)
    qapp.setFont(font)


@pytest.fixture(scope="session", autouse=True)
def main_thread_collector(qapp):
    """The same collection policy as the app (main_window.run): cyclic garbage holding Qt objects is collected only
    on the main thread, when a test waits for events. The worker also starts in English with the English locale, as
    every test ends (restore_default_language), whatever the language of the machine."""
    i18n.install_language(i18n.DEFAULT_LANGUAGE)
    return install_main_thread_collector(qapp)


@pytest.fixture(scope="session", autouse=True)
def application_look_of_the_app(qapp):
    """The shared QApplication has the style and the typeface the app sets at start (theme.apply_theme: Fusion and the
    bundled Inter): without them every control is measured and clicked with what the platform has as its default (the
    Windows style, whatever font the machine has), and a label that fits on a developer's machine is cut or wrapped on
    a runner, or a popup behaves otherwise."""
    from zapada.app.ui import theme

    qapp.setStyle("Fusion")
    qapp.setFont(theme.ui_font())


# Modules that run against what a CI server lacks: installed engines, GPU, mpv, sfizz or Audiveris. They are marked
# here, in a single place, and `pytest -m "not needs_media"` skips them.
MEDIA_MODULES = frozenset({
    "test_app_player", "test_installed_sounds", "test_live_piano_e2e", "test_live_piano_host", "test_pitch_tracking",
    "test_playback_open_e2e", "test_score_tempo_e2e", "test_score_works", "test_video_export", "test_viewers_sweep_e2e",
})


GPU_LOCK_TIMEOUT_SECONDS = 3600


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    collected_modules = set()
    for item in items:
        module_name = item.module.__name__.rpartition(".")[2]
        collected_modules.add(module_name)
        if module_name in MEDIA_MODULES:
            item.add_marker(pytest.mark.needs_media)
    # A misspelled or removed name would silently run a media module on CI. Only checked on a full collection:
    # running a single file legitimately leaves the others out.
    if not config.args or all(Path(argument).is_dir() for argument in config.args):
        unknown = sorted(MEDIA_MODULES - collected_modules)
        if unknown:
            raise pytest.UsageError(f"MEDIA_MODULES names modules that do not exist: {', '.join(unknown)}")


@pytest.fixture(scope="session")
def gpu_lock_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The GPU lock: the one in ZAPADA_GPU_LOCK if set (shared with other runs and the `flock` command), otherwise
    one in the pytest base folder that all xdist workers share."""
    configured = os.environ.get(GPU_LOCK_VARIABLE)
    if configured:
        return Path(configured)
    return tmp_path_factory.getbasetemp().parent / "gpu.lock"


@pytest.fixture(autouse=True)
def exclusive_gpu(request: pytest.FixtureRequest):
    """Tests marked `gpu` take the GPU lock while they run: with xdist, 2 workers never load models at the same
    time. The others do not look at it."""
    if request.node.get_closest_marker("gpu") is None:
        yield
        return
    lock_path = request.getfixturevalue("gpu_lock_path")
    with FileLock(lock_path, timeout=GPU_LOCK_TIMEOUT_SECONDS):
        yield



@pytest.fixture
def work_view_factory(qtbot, tmp_path):
    """Builds a `WorkView` with its own settings in `tmp_path`, optionally sized and shown; every view built is shut
    down when the test ends. Extra keyword arguments go to `WorkView` (live_piano_factory, audio_input, ...)."""
    from PySide6.QtCore import QSettings

    from zapada.app.settings import AppSettings
    from zapada.app.tasks.jobs import JobQueue
    from zapada.app.work.work_view import WorkView

    views = []

    def make(size: tuple[int, int] | None = None, is_shown: bool = False, **options) -> WorkView:
        settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
        view = WorkView(JobQueue(), settings, **options)
        qtbot.addWidget(view)
        if size is not None:
            view.resize(*size)
        if is_shown:
            view.show()
        views.append(view)
        return view

    yield make
    for view in views:
        view.shutdown()


@pytest.fixture(scope="module")
def process_pool():
    """Shuts down the work loader's process pool when a module that opens works finishes."""
    yield
    from zapada.app.work import work_loader
    work_loader.shutdown_process_pool()


@pytest.fixture
def english():
    """The interface in English for the test, and back to it afterwards."""
    from zapada.app.i18n import install_language
    install_language("en")
    yield
    install_language("en")
