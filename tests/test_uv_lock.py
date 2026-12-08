"""El uv.lock resuelve el PyTorch de cada extra (cpu, cuda, rocm, xpu) en las 3 plataformas que soporta la app."""
from __future__ import annotations

import tomllib
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "uv.lock"

# Versión de torch que el lock tiene que traer por extra y plataforma.
EXPECTED_TORCH_WHEELS = {
    ("cuda", "manylinux_2_28_x86_64"): "2.14.1+cu126",
    ("cuda", "win_amd64"): "2.14.1+cu126",
    ("cpu", "manylinux_2_28_x86_64"): "2.14.1+cpu",
    ("cpu", "win_amd64"): "2.14.1+cpu",
    ("rocm", "manylinux_2_28_x86_64"): "2.14.1+rocm7.14",
    ("xpu", "manylinux_2_28_x86_64"): "2.14.1+xpu",
    ("xpu", "win_amd64"): "2.14.1+xpu",
}
# ROCm para PyTorch solo se publica para Linux: en Windows y en Mac el extra no trae torch propio.
ROCM_ABSENT_PLATFORMS = ("win_amd64", "macosx_14_0_arm64")


@pytest.fixture(scope="module")
def packages() -> list[dict]:
    return tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]


def wheel_names(package: dict) -> list[str]:
    return [unquote(wheel["url"].rsplit("/", 1)[1]) for wheel in package.get("wheels", [])]


def torch_wheels(packages: list[dict]) -> dict[str, list[str]]:
    return {package["version"]: wheel_names(package) for package in packages if package["name"] == "torch"}


@pytest.mark.parametrize("extra, platform", sorted(EXPECTED_TORCH_WHEELS))
def test_el_lock_trae_el_torch_de_cada_extra_en_cada_plataforma(packages, extra, platform):
    version = EXPECTED_TORCH_WHEELS[(extra, platform)]
    wheels = torch_wheels(packages).get(version, [])
    assert any(platform in wheel for wheel in wheels), f"{extra} en {platform}: falta torch {version} en uv.lock"


@pytest.mark.parametrize("platform", ROCM_ABSENT_PLATFORMS)
def test_torch_de_rocm_solo_existe_para_linux(packages, platform):
    wheels = torch_wheels(packages)["2.14.1+rocm7.14"]
    assert not any(platform in wheel for wheel in wheels)


@pytest.mark.parametrize("name, index, platforms", [
    ("triton-rocm", "rocm7.14", ("linux_x86_64",)),
    ("triton-xpu", "xpu", ("manylinux_2_28_x86_64", "win_amd64")),
])
def test_el_triton_de_cada_gpu_sale_del_indice_de_pytorch(packages, name, index, platforms):
    matching = [package for package in packages if package["name"] == name]
    assert matching, f"{name} no figura en uv.lock"
    assert matching[0]["source"]["registry"].endswith(f"/whl/{index}")
    assert all(any(platform in wheel for wheel in wheel_names(matching[0])) for platform in platforms)


@pytest.mark.parametrize("tag", ["+cpu", "+cu126", "+rocm7.14", "+xpu"])
@pytest.mark.parametrize("name", ["torchaudio", "torchvision"])
def test_torchaudio_y_torchvision_de_cada_extra_tienen_la_etiqueta_de_su_torch(packages, name, tag):
    assert any(package["name"] == name and package["version"].endswith(tag) for package in packages)


def test_los_4_extras_de_torch_son_excluyentes_en_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    conflicts = project["tool"]["uv"]["conflicts"]
    assert [{"extra": "cpu"}, {"extra": "cuda"}, {"extra": "rocm"}, {"extra": "xpu"}] in conflicts
    assert {"cpu", "cuda", "rocm", "xpu"} <= set(project["project"]["optional-dependencies"])
