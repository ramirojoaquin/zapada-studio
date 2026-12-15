"""uv.lock resolves the PyTorch of each extra (cpu, cuda, cuda13, rocm, xpu) on the 3 platforms the app supports."""
from __future__ import annotations

import tomllib
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "uv.lock"

# The torch version the lock must bring per extra and platform.
EXPECTED_TORCH_WHEELS = {
    ("cuda", "manylinux_2_28_x86_64"): "2.14.1+cu126",
    ("cuda", "win_amd64"): "2.14.1+cu126",
    ("cuda13", "manylinux_2_28_x86_64"): "2.14.1+cu130",
    ("cuda13", "win_amd64"): "2.14.1+cu130",
    ("cpu", "manylinux_2_28_x86_64"): "2.14.1+cpu",
    ("cpu", "win_amd64"): "2.14.1+cpu",
    ("rocm", "manylinux_2_28_x86_64"): "2.14.1+rocm7.14",
    ("rocm", "win_amd64"): "2.14.0+rocm10.2.0",
    ("xpu", "manylinux_2_28_x86_64"): "2.14.1+xpu",
    ("xpu", "win_amd64"): "2.14.1+xpu",
}
# PyTorch's own ROCm build is only published for Linux (Windows takes AMD's, macOS none).
ROCM_ABSENT_PLATFORMS = ("win_amd64", "macosx_14_0_arm64")
AMD_WINDOWS_INDEX = "https://stable.repo.amd.com/rocm/whl-next"


@pytest.fixture(scope="module")
def packages() -> list[dict]:
    return tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]


def wheel_names(package: dict) -> list[str]:
    return [unquote(wheel["url"].rsplit("/", 1)[1]) for wheel in package.get("wheels", [])]


def torch_wheels(packages: list[dict]) -> dict[str, list[str]]:
    return {package["version"]: wheel_names(package) for package in packages if package["name"] == "torch"}


@pytest.mark.parametrize("extra, platform", sorted(EXPECTED_TORCH_WHEELS))
def test_the_lock_brings_the_torch_of_each_extra_on_each_platform(packages, extra, platform):
    version = EXPECTED_TORCH_WHEELS[(extra, platform)]
    wheels = torch_wheels(packages).get(version, [])
    assert any(platform in wheel for wheel in wheels), f"{extra} on {platform}: torch {version} is missing from uv.lock"


@pytest.mark.parametrize("platform", ROCM_ABSENT_PLATFORMS)
def test_rocm_torch_only_exists_for_linux(packages, platform):
    wheels = torch_wheels(packages)["2.14.1+rocm7.14"]
    assert not any(platform in wheel for wheel in wheels)


@pytest.mark.parametrize("name, index, platforms", [
    ("triton-rocm", "rocm7.14", ("linux_x86_64",)),
    ("triton-xpu", "xpu", ("manylinux_2_28_x86_64", "win_amd64")),
])
def test_the_triton_of_each_gpu_comes_from_the_pytorch_index(packages, name, index, platforms):
    matching = [package for package in packages if package["name"] == name]
    assert matching, f"{name} is not in uv.lock"
    assert matching[0]["source"]["registry"].endswith(f"/whl/{index}")
    assert all(any(platform in wheel for wheel in wheel_names(matching[0])) for platform in platforms)


@pytest.mark.parametrize("tag", ["+cpu", "+cu126", "+cu130", "+rocm7.14", "+rocm10.2.0", "+xpu"])
@pytest.mark.parametrize("name", ["torchaudio", "torchvision"])
def test_torchaudio_and_torchvision_of_each_extra_carry_the_tag_of_their_torch(packages, name, tag):
    assert any(package["name"] == name and package["version"].endswith(tag) for package in packages)


def test_amd_windows_packages_come_only_from_amd_index(packages):
    """Some names of AMD's Windows packages are taken on PyPI by other people: they must never resolve there."""
    amd = [package for package in packages
           if package["name"].startswith(("amd-torch-device-", "amd-torchvision-device-", "rocm-bootstrap"))
           or package["version"].endswith("+rocm10.2.0")]
    assert {package["name"] for package in amd} >= {"torch", "torchaudio", "torchvision", "amd-torch-device-gfx1100",
                                                    "amd-torch-device-gfx110x", "amd-torchvision-device-gfx1201"}
    assert all(package["source"].get("registry") == AMD_WINDOWS_INDEX for package in amd)


def test_amd_windows_torch_does_not_ask_for_the_linux_only_triton(packages):
    torch = next(package for package in packages if package["version"] == "2.14.0+rocm10.2.0")
    assert not any(dependency["name"].startswith("triton") for dependency in torch.get("dependencies", []))


def test_the_5_torch_extras_exclude_each_other_in_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    conflicts = project["tool"]["uv"]["conflicts"]
    assert [{"extra": "cpu"}, {"extra": "cuda"}, {"extra": "cuda13"}, {"extra": "rocm"}, {"extra": "xpu"}] in conflicts
    assert {"cpu", "cuda", "cuda13", "rocm", "xpu"} <= set(project["project"]["optional-dependencies"])


def test_the_base_dependencies_bring_only_the_essential_qt_modules(packages):
    names = {package["name"] for package in packages}
    assert "pyside6-essentials" in names
    assert not names & {"pyside6", "pyside6-addons", "pyside6-webengine"}
