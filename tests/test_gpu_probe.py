"""Choosing the AI engine to download without torch: NVIDIA (CUDA 12.6 or 13.0), AMD (one ROCm family), Intel Arc,
Apple and CPU, with the machine readings faked."""
from __future__ import annotations

from pathlib import Path

import pytest

from zapada.runtime import gpu_probe


def nvidia(line: str | None):
    def run(command):
        return line if command[0] == "nvidia-smi" else None
    return run


def no_tools(command):
    return None


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def add_amd_node(root: Path, node: int, target_version: int) -> None:
    write(root / gpu_probe.KFD_TOPOLOGY / str(node) / "properties",
          f"cpu_cores_count 0\ngfx_target_version {target_version}\nsimd_count 96\n")


def add_drm_card(root: Path, card: int, vendor: str, device: str) -> None:
    write(root / gpu_probe.DRM_CARDS / f"card{card}" / "device" / "vendor", vendor + "\n")
    write(root / gpu_probe.DRM_CARDS / f"card{card}" / "device" / "device", device + "\n")


@pytest.mark.parametrize("line, variant, reason", [
    ("NVIDIA GeForce RTX 3070, 620.73.04, 8.6", "cuda", ""),
    ("NVIDIA GeForce GTX 1060, 535.183.01, 6.1", "cuda", ""),
    ("NVIDIA GeForce RTX 5090, 590.12, 12.0", "cuda13", ""),
    ("NVIDIA GeForce RTX 5070, 575.51.02, 12.0", "cpu", "old-driver"),
    ("NVIDIA GeForce RTX 3070, 515.65.01, 8.6", "cpu", "old-driver"),
    ("NVIDIA GeForce GTX 780, 470.256.02, 3.5", "cpu", "old-gpu"),
])
def test_nvidia_picks_the_cuda_that_runs_the_card(tmp_path, line, variant, reason):
    selection = gpu_probe.select_engine("linux", "x86_64", nvidia(line), tmp_path)
    assert (selection.variant, selection.fallback_reason) == (variant, reason)
    assert selection.gpu_name == line.split(",")[0]


def test_cuda13_is_the_cuda_backend():
    assert gpu_probe.Selection("cuda13").backend == "cuda"
    assert gpu_probe.Selection("cuda13").to_payload()["backend"] == "cuda"


def test_a_windows_driver_is_checked_against_the_windows_minimum(tmp_path):
    line = "NVIDIA GeForce RTX 3060, 527.56, 8.6"
    assert gpu_probe.select_engine("win32", "AMD64", nvidia(line), tmp_path).variant == "cuda"


def test_an_unreadable_answer_from_nvidia_smi_is_no_nvidia(tmp_path):
    assert gpu_probe.select_engine("linux", "x86_64", nvidia("garbage"), tmp_path).variant == "cpu"


@pytest.mark.parametrize("version, name", [(110000, "gfx1100"), (90010, "gfx90a"), (100302, "gfx1032"),
                                           (120001, "gfx1201"), (110501, "gfx1151"), (90402, "gfx942")])
def test_the_kfd_target_version_gives_the_gfx_family(version, name):
    assert gpu_probe.gfx_name(version) == name


def test_amd_downloads_only_its_family_when_rocm_has_it(tmp_path):
    add_amd_node(tmp_path, 0, 0)
    add_amd_node(tmp_path, 1, 110000)
    selection = gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path, {"gfx1100", "gfx1201"},
                                        lambda path: True)
    assert (selection.variant, selection.gfx) == ("rocm", "gfx1100")


def test_amd_without_access_to_kfd_or_without_a_wheel_falls_to_cpu_with_its_reason(tmp_path):
    add_amd_node(tmp_path, 1, 110000)
    denied = gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path, {"gfx1100"}, lambda path: False)
    assert (denied.variant, denied.fallback_reason) == ("cpu", "no-kfd-access")
    unknown = gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path, {"gfx1201"}, lambda path: True)
    assert (unknown.variant, unknown.fallback_reason) == ("cpu", "unsupported-gfx")


def test_intel_arc_on_linux_by_pci_ids(tmp_path):
    add_drm_card(tmp_path, 0, "0x8086", "0x4680")
    assert gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path).variant == "cpu"
    add_drm_card(tmp_path, 1, "0x8086", "0x56A0")
    assert gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path).variant == "xpu"


def test_intel_arc_on_windows_by_the_video_controller_name(tmp_path):
    def run(command):
        if command[0] == "powershell":
            return '[{"Name": "AMD Radeon RX 7900 XT", "DriverVersion": "31.0"}, ' \
                   '{"Name": "Intel(R) Arc(TM) A770 Graphics", "DriverVersion": "32.0.101"}]'
        return None
    selection = gpu_probe.select_engine("win32", "AMD64", run, tmp_path)
    assert (selection.variant, selection.driver) == ("xpu", "32.0.101")


def test_amd_on_windows_runs_on_the_cpu(tmp_path):
    def run(command):
        return '{"Name": "AMD Radeon RX 7900 XT", "DriverVersion": "31.0"}' if command[0] == "powershell" else None
    assert gpu_probe.select_engine("win32", "AMD64", run, tmp_path).variant == "cpu"


def test_nvidia_wins_over_the_others(tmp_path):
    add_amd_node(tmp_path, 1, 110000)
    add_drm_card(tmp_path, 0, "0x8086", "0x56a0")
    line = "NVIDIA GeForce RTX 4090, 560.35.03, 8.9"
    assert gpu_probe.select_engine("linux", "x86_64", nvidia(line), tmp_path, {"gfx1100"}).variant == "cuda"


def test_apple_silicon_uses_mps_and_an_intel_mac_the_cpu(tmp_path):
    assert gpu_probe.select_engine("darwin", "arm64", no_tools, tmp_path).variant == "mps"
    assert gpu_probe.select_engine("darwin", "x86_64", no_tools, tmp_path).variant == "cpu"


def test_a_machine_without_a_gpu_runs_on_the_cpu(tmp_path):
    assert gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path) == gpu_probe.Selection("cpu")
