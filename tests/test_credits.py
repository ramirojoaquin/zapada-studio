"""Créditos de Acerca de (OSS-10): cada motor, dependencia y modelo de engines/ y cada fuente externa de las fichas
de instrumentos tiene que figurar en zapada.app.dialogs.credits."""
from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

from zapada.app.dialogs.credits import CREDITS, NO_LICENSE, SECTION_ALIGNMENT, SECTIONS, credits_in
from zapada.instruments.catalog import load_catalog
from zapada.lyrics.align_models import ALIGN_MODELS
from zapada.runtime.model_downloads import load_models

ENGINES_DIRECTORY = Path(__file__).resolve().parents[1] / "engines"
PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
NON_ENGINE_EXTRAS = {"cuda", "cpu", "rocm", "xpu", "engines"}
# Herramientas de desarrollo de los motores: no se distribuyen con la app.
DEVELOPMENT_PACKAGES = {"pytest"}
# Constantes de engines/ que nombran un modelo o sus pesos (MIX_MODEL, MODEL_NAME, MEGA_CHECKPOINT_NAME, CHECKPOINT).
MODEL_CONSTANT = re.compile(r"(MODEL|CHECKPOINT)(_NAME)?$")


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def credited_identifiers() -> set[str]:
    return {normalized(identifier) for credit in CREDITS for identifier in credit.identifiers}


def engine_python_files() -> list[Path]:
    """El código de los motores que está en el repo (sin entornos, programas instalados ni estado de corrida)."""
    ignored = {".venv", "vendor", "state", "__pycache__"}
    return [path for path in ENGINES_DIRECTORY.rglob("*.py") if not ignored & set(path.parts)]


def local_module_names() -> set[str]:
    """Módulos propios de los motores (archivos y paquetes dentro de engines/) y el paquete zapada."""
    names = {"zapada"}
    for path in engine_python_files():
        names.add(path.stem)
        names.update(path.relative_to(ENGINES_DIRECTORY).parts[1:-1])
    return names


def imported_third_party_modules() -> set[str]:
    stdlib, local = set(sys.stdlib_module_names), local_module_names()
    modules = set()
    for path in engine_python_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            modules.update(name.split(".")[0] for name in names)
    return {module for module in modules if module not in stdlib and module not in local}


def declared_engine_dependencies() -> set[str]:
    """Las dependencias de los extras de motores del pyproject raíz (todos menos los que eligen el PyTorch, cuda y cpu,
    y `engines`, que solo junta a los demás)."""
    with PYPROJECT.open("rb") as handle:
        extras = tomllib.load(handle)["project"]["optional-dependencies"]
    dependencies = set()
    for extra, requirements in extras.items():
        if extra in NON_ENGINE_EXTRAS:
            continue
        for requirement in requirements:
            dependencies.add(re.split(r"[<>=!~;\[ ]", requirement, maxsplit=1)[0])
    return dependencies - DEVELOPMENT_PACKAGES


def model_names_in_engines() -> set[str]:
    """Valores de las constantes de modelo de engines/ (un str, o el nombre de archivo de un Path("...")) y los pesos
    del manifiesto de separación (zapada/runtime/separation_models.json)."""
    names = {model.weights.name for model in load_models().values()}
    for path in engine_python_files():
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and MODEL_CONSTANT.search(node.targets[0].id)):
                continue
            value = node.value
            if isinstance(value, ast.Call) and value.args:
                value = value.args[0]
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                names.add(Path(value.value).name if value.value.startswith("/") else value.value)
    return names


def test_cada_modulo_que_importan_los_motores_figura_en_los_creditos():
    modules = imported_third_party_modules()
    assert {"audio_separator", "whisperx", "basic_pitch", "music21", "transformers"} <= modules
    missing = sorted(module for module in modules if normalized(module) not in credited_identifiers())
    assert missing == []


def test_cada_dependencia_de_los_motores_figura_en_los_creditos():
    dependencies = declared_engine_dependencies()
    assert {"transkun", "basic-pitch", "beat-this"} <= dependencies
    missing = sorted(name for name in dependencies if normalized(name) not in credited_identifiers())
    assert missing == []


def test_cada_modelo_de_los_motores_figura_en_los_creditos():
    names = model_names_in_engines()
    assert {"BS-Roformer-SW.ckpt", "bs_roformer_karaoke_frazer_becruily.ckpt", "MDX23C-DrumSep-aufr33-jarredou.ckpt",
            "mvsep_mega_model_bs_roformer_53_stems_v1.ckpt", "laion/larger_clap_general", "large-v3",
            "final0.ckpt"} <= names
    missing = sorted(name for name in names if normalized(name) not in credited_identifiers())
    assert missing == []


def test_un_modelo_nuevo_sin_credito_hace_fallar_la_prueba(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "credited_identifiers", lambda: set())
    with pytest.raises(AssertionError):
        test_cada_modelo_de_los_motores_figura_en_los_creditos()


def test_cada_fuente_externa_de_las_fichas_figura_en_los_creditos():
    urls = {source.url for instrument in load_catalog().instruments for source in instrument.sources
            if source.url.startswith("http")}
    assert urls
    assert urls <= {credit.url for credit in CREDITS}


def test_cada_credito_tiene_seccion_licencia_y_enlace_https():
    for credit in CREDITS:
        assert credit.section in SECTIONS, credit.name
        assert credit.license, credit.name
        assert credit.url == "" or credit.url.startswith(("https://", "http://")), credit.name
        assert not any(character in credit.name + credit.note for character in "—–"), credit.name
    assert len({credit.name for credit in CREDITS}) == len(CREDITS)


def test_cada_repositorio_de_alineacion_figura_en_los_creditos():
    credited = {identifier for credit in credits_in(SECTION_ALIGNMENT) for identifier in credit.identifiers}
    assert {model.repository for model in ALIGN_MODELS} <= credited


def test_ningun_credito_de_alineacion_nombra_un_repositorio_fuera_de_la_tabla():
    repositories = {model.repository for model in ALIGN_MODELS}
    credited = {identifier for credit in credits_in(SECTION_ALIGNMENT) for identifier in credit.identifiers}
    assert credited <= repositories


def test_los_modelos_sin_licencia_declarada_quedan_a_la_vista():
    without_license = {credit.name for credit in CREDITS if credit.license == NO_LICENSE}
    assert {"BS-Roformer-SW (jarredou)", "BS-RoFormer Karaoke (frazer, becruily)",
            "MDX23C DrumSep (aufr33, jarredou)"} <= without_license
