"""El grafo de dependencias entre capas: lo que no es interfaz no carga Qt ni la app, y los visores no dependen de la
vista de obra, y la interfaz base (`app/ui`) no depende del reproductor.

Las capas sin interfaz son todos los paquetes y módulos de `src/zapada/` menos `zapada.app`; se descubren solos, así
que una capa nueva queda cubierta sin tocar esta prueba. Los motores de `engines/` quedan fuera: corren en su propio
proceso y no son parte del paquete."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import zapada

APP_PACKAGE = "zapada.app"
WORK_PACKAGE = "zapada.app.work"
PLAYER_PACKAGE = "zapada.app.player"
APP_DIR = Path(zapada.__file__).parent / "app"
VIEWERS_DIR = APP_DIR / "viewers"
UI_DIR = APP_DIR / "ui"
IMPORT_TIMEOUT_SECONDS = 120

# Corre en un proceso limpio: importa todos los módulos sin interfaz, uno por uno, y se detiene en el primero que deja
# PySide6 o zapada.app en sys.modules. Un buscador de módulos anota qué módulos de zapada estaban importándose cuando
# se pidió el prohibido, para que el error diga por dónde entró.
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
    raise ImportError(f"no se pudo recorrer el paquete {name}")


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
    """Cada import del archivo: su línea y los módulos que puede traer (en `from a import b`, `a` y `a.b`, porque `b`
    puede ser un submódulo), con los relativos resueltos contra su paquete."""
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


def test_las_capas_sin_interfaz_no_cargan_qt_ni_la_app():
    result = import_all_layers()
    assert len(result["modules"]) > 100 and not any(is_inside(name, APP_PACKAGE) for name in result["modules"])
    assert result["offender"] is None, (
        f"{result['offender']['module']} carga {', '.join(result['offender']['loaded'])}; "
        f"cadena de importación: {result['offender']['chains']}")


def imports_of_package(directory: Path, forbidden_package: str) -> list[str]:
    """Los imports de `directory` (recursivo) que traen algo de `forbidden_package`, como `archivo:línea importa módulo`."""
    violations = []
    for path in sorted(directory.rglob("*.py")):
        relative = path.relative_to(APP_DIR.parent).with_suffix("")
        package = ".".join(("zapada", *relative.parts[:-1]))
        for line, modules in import_statements(path, package):
            inside = [module for module in modules if is_inside(module, forbidden_package)]
            if inside:
                violations.append(f"{path.relative_to(directory)}:{line} importa {inside[0]}")
    return violations


def test_los_visores_no_importan_la_vista_de_obra():
    violations = imports_of_package(VIEWERS_DIR, WORK_PACKAGE)
    assert not violations, "\n".join(violations)


def test_la_interfaz_base_no_importa_el_reproductor():
    violations = imports_of_package(UI_DIR, PLAYER_PACKAGE)
    assert not violations, "\n".join(violations)
