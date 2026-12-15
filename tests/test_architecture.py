"""The dependency graph between layers: what is not interface neither loads nor imports Qt or the app (not even inside
a function), the viewers do not depend on the work view and the base interface (`app/ui`) does not depend on the
player.

The layers without interface are every package and module of `src/zapada/` except `zapada.app`; they are found on
their own, so a new layer is covered without touching this test. The engines of `engines/` stay out: they run in their
own process and are not part of the package."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import zapada

APP_PACKAGE = "zapada.app"
PLAYER_PACKAGE = "zapada.app.player"
WORK_PACKAGE = "zapada.app.work"
QT_PACKAGE = "PySide6"
PACKAGE_DIR = Path(zapada.__file__).parent
VIEWERS_DIR = PACKAGE_DIR / "app" / "viewers"
UI_DIR = PACKAGE_DIR / "app" / "ui"
IMPORT_TIMEOUT_SECONDS = 120

# Runs in a clean process: imports every module without interface, one by one, and stops at the first one that leaves
# PySide6 or zapada.app in sys.modules. A module finder notes which zapada modules were being imported when the
# forbidden one was asked for, so the error says where it came in.
IMPORT_ALL_CODE = r"""
import importlib
import json
import pkgutil
import sys

FORBIDDEN = ("PySide6", "zapada.app")


class ForbiddenImportWatcher:
    def __init__(self):
        self.chains = {}

    def find_spec(self, name, path=None, target=None):
        if name in FORBIDDEN and name not in self.chains:
            frame, chain = sys._getframe(1), []
            while frame is not None:
                module = frame.f_globals.get("__name__", "")
                if module.startswith("zapada.") and (not chain or chain[-1] != module):
                    chain.append(module)
                frame = frame.f_back
            self.chains[name] = list(reversed(chain))
        return None


def fail_on_import_error(name):
    raise ImportError(f"could not walk the package {name}")


watcher = ForbiddenImportWatcher()
sys.meta_path.insert(0, watcher)
import zapada

names = []
for info in pkgutil.iter_modules(zapada.__path__, "zapada."):
    if info.name == "zapada.app":
        continue
    names.append(info.name)
    if info.ispkg:
        package = importlib.import_module(info.name)
        names += [module.name for module in pkgutil.walk_packages(package.__path__, info.name + ".",
                                                                    onerror=fail_on_import_error)]
offender = None
for name in names:
    importlib.import_module(name)
    loaded = [forbidden for forbidden in FORBIDDEN if forbidden in sys.modules]
    if loaded:
        offender = {"module": name, "loaded": loaded, "chains": watcher.chains}
        break
print(json.dumps({"modules": names, "offender": offender}))
"""


def import_all_layers() -> dict:
    completed = subprocess.run([sys.executable, "-c", IMPORT_ALL_CODE], capture_output=True, text=True,
                               timeout=IMPORT_TIMEOUT_SECONDS, check=False)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def import_statements(path: Path, package: str) -> list[tuple[int, list[str]]]:
    """Every import of the file, also the ones inside functions: its line and the modules it can bring (in
    `from a import b`, `a` and `a.b`, because `b` can be a submodule), with relative ones resolved against its
    package."""
    statements: list[tuple[int, list[str]]] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            statements += [(node.lineno, [alias.name]) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                base = f"{parent}.{base}" if base else parent
            statements.append((node.lineno, [base, *(f"{base}.{alias.name}" for alias in node.names)]))
    return statements


def is_inside(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def module_package(path: Path) -> str:
    """The package a module file belongs to, as relative imports resolve it."""
    return ".".join(path.relative_to(PACKAGE_DIR.parent).with_suffix("").parts[:-1])


def test_the_layers_without_interface_do_not_load_qt_or_the_app():
    result = import_all_layers()
    assert len(result["modules"]) > 100 and not any(is_inside(name, APP_PACKAGE) for name in result["modules"])
    assert result["offender"] is None, (
        f"{result['offender']['module']} loads {', '.join(result['offender']['loaded'])}; "
        f"import chain: {result['offender']['chains']}")


def imports_of_package(directory: Path, forbidden_package: str) -> list[str]:
    """The imports under `directory` that bring in something of `forbidden_package`, as `file:line imports module`."""
    violations = []
    for path in sorted(directory.rglob("*.py")):
        for line, modules in import_statements(path, module_package(path)):
            inside = [module for module in modules if is_inside(module, forbidden_package)]
            if inside:
                violations.append(f"{path.relative_to(directory)}:{line} imports {inside[0]}")
    return violations


def test_the_layers_without_interface_do_not_import_qt_or_the_app_even_inside_a_function():
    """A deferred import passes the loading test but still ties the layer to the interface."""
    violations = []
    paths = [path for path in sorted(PACKAGE_DIR.rglob("*.py"))
             if not is_inside(module_package(path) + "." + path.stem, APP_PACKAGE)]
    assert len(paths) > 100
    for path in paths:
        for line, modules in import_statements(path, module_package(path)):
            inside = [module for module in modules if is_inside(module, APP_PACKAGE) or is_inside(module, QT_PACKAGE)]
            if inside:
                violations.append(f"{path.relative_to(PACKAGE_DIR)}:{line} imports {inside[0]}")
    assert not violations, "\n".join(violations)


def test_the_viewers_do_not_import_the_work_view():
    violations = imports_of_package(VIEWERS_DIR, WORK_PACKAGE)
    assert not violations, "\n".join(violations)


def test_the_base_interface_does_not_import_the_player():
    violations = imports_of_package(UI_DIR, PLAYER_PACKAGE)
    assert not violations, "\n".join(violations)


# The Qt modules of the `pyside6-essentials` wheel the app depends on (the add-ons and WebEngine are not installed).
ESSENTIAL_QT_MODULES = frozenset({
    "QtConcurrent", "QtCore", "QtDBus", "QtDesigner", "QtGui", "QtHelp", "QtNetwork", "QtOpenGL", "QtOpenGLWidgets",
    "QtPrintSupport", "QtQml", "QtQuick", "QtQuickControls2", "QtQuickTest", "QtQuickWidgets", "QtSql", "QtSvg",
    "QtSvgWidgets", "QtTest", "QtUiTools", "QtWidgets", "QtXml",
})
SOURCE_ROOTS = (PACKAGE_DIR, PACKAGE_DIR.parents[1] / "engines", PACKAGE_DIR.parents[1] / "tests")


def test_every_qt_import_is_an_essential_module():
    """Code and tests only use Qt modules of pyside6-essentials: one from the add-ons would fail in the installed
    app."""
    violations = []
    for root in SOURCE_ROOTS:
        for path in sorted(root.rglob("*.py")):
            for line, modules in import_statements(path, ""):
                qt_modules = {module.split(".")[1] for module in modules
                              if is_inside(module, QT_PACKAGE) and module.count(".") >= 1}
                outside = sorted(name for name in qt_modules
                                 if name.startswith("Qt") and name not in ESSENTIAL_QT_MODULES)
                if outside:
                    violations.append(f"{path}:{line} imports PySide6.{outside[0]}")
    assert not violations, "\n".join(violations)


SUBPROCESS_LAUNCHERS = frozenset({"run", "Popen", "check_output", "check_call", "call"})
HIDDEN_WINDOW_HELPER = "hidden_window_options"


def is_subprocess_launch(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in SUBPROCESS_LAUNCHERS
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess")


def mentions_hidden_window_helper(node: ast.AST) -> bool:
    return any(isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
               and child.func.id == HIDDEN_WINDOW_HELPER for child in ast.walk(node))


def hides_its_window(call: ast.Call) -> bool:
    """The call unpacks `**hidden_window_options()` or builds its `creationflags` from that function."""
    return any(keyword.arg in (None, "creationflags") and mentions_hidden_window_helper(keyword.value)
               for keyword in call.keywords)


def test_every_subprocess_launch_hides_its_console_window():
    """The Windows app has no console, so each console program it runs (ffprobe, ffmpeg, nvidia-smi) would open a
    visible black window: every subprocess call passes `**hidden_window_options()` (zapada.runtime.processes) or a
    `creationflags` built from it."""
    launches = [(path, node) for path in sorted(PACKAGE_DIR.rglob("*.py"))
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if is_subprocess_launch(node)]
    violations = [f"{path}:{node.lineno} subprocess.{node.func.attr}() must pass **{HIDDEN_WINDOW_HELPER}() so "
                  "Windows opens no console window" for path, node in launches if not hides_its_window(node)]
    assert not violations, "\n".join(violations)


# The ports of NNLS Chroma and Chordino (GPL-2.0-or-later) and the analysis that runs them only run in the chords
# process (`zapada-studio chords`); the app process never imports them.
CHORD_ENGINE_MODULES = ("zapada.chords.analyze", "zapada.chords.chordino", "zapada.chords.nnls_chroma")


def modules_reachable_from(package: str) -> dict[str, str]:
    """Every `zapada` module the modules of `package` import, directly or through others (also deferred imports), each
    with one module that imports it."""
    files = {".".join(path.relative_to(PACKAGE_DIR.parent).with_suffix("").parts): path
             for path in PACKAGE_DIR.rglob("*.py")}
    files.update({module.removesuffix(".__init__"): path for module, path in list(files.items())
                  if module.endswith(".__init__")})
    pending = [module for module in files if is_inside(module, package)]
    reached: dict[str, str] = {module: "" for module in pending}
    while pending:
        module = pending.pop()
        path = files[module]
        for _, imported in import_statements(path, module_package(path)):
            for name in imported:
                if name in files and name not in reached:
                    reached[name] = module
                    pending.append(name)
    return reached


def test_the_app_does_not_reach_the_chord_analysis_engine():
    reached = modules_reachable_from(APP_PACKAGE)
    assert len(reached) > 100 and "zapada.chords.document" in reached
    violations = [f"{module} is imported by {reached[module]}" for module in CHORD_ENGINE_MODULES if module in reached]
    assert not violations, "\n".join(violations)


def test_the_app_window_does_not_load_the_chord_analysis_engine():
    code = ("import sys, zapada.app.main_window; "
            f"print([name for name in sys.modules if name in {CHORD_ENGINE_MODULES!r}])")
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               timeout=IMPORT_TIMEOUT_SECONDS, check=False,
                               env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]"


# Packages of the AI engine with native libraries: a process that loads one holds its files open, and Windows then
# refuses to rename the engine folder when an update swaps it in (zapada.runtime.engine_delta).
ENGINE_NATIVE_PACKAGES = ("torch", "torchaudio", "onnxruntime", "ctranslate2", "transformers", "tensorflow")
LONG_LIVED_PROCESS_MODULES = ("zapada.app.main_window", "zapada.audio.live_piano_host", "zapada.audio.live_voices_host",
                              "zapada.audio.mix_host", "zapada.app.work.work_loader", "zapada.app.dialogs.tuner_dialog",
                              "zapada.app.export.video_export")


def test_the_app_and_its_own_processes_never_load_the_engine_native_packages():
    """Only the queue's steps load the engine, and the queue runs an engine update alone."""
    code = (f"import importlib, sys\nfor module in {LONG_LIVED_PROCESS_MODULES!r}: importlib.import_module(module)\n"
            f"print([name for name in sys.modules if name.split('.')[0] in {ENGINE_NATIVE_PACKAGES!r}])")
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               timeout=IMPORT_TIMEOUT_SECONDS, check=False,
                               env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]"
