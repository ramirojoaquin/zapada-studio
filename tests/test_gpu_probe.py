"""Choosing the AI engine to download without torch: NVIDIA (CUDA 12.6 or 13.0), AMD (one ROCm family, Linux and
Windows), Intel Arc, Apple and CPU, with the machine readings faked."""
from __future__ import annotations

import itertools
import json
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
    selection = gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path)
    assert (selection.variant, selection.fallback_reason) == ("cpu", "unsupported-intel")
    add_drm_card(tmp_path, 1, "0x8086", "0x56A0")
    assert gpu_probe.select_engine("linux", "x86_64", no_tools, tmp_path).variant == "xpu"


# The ROCm families of the Windows manifest (the consumer ones AMD builds for Windows).
WINDOWS_ROCM_FAMILIES = {"gfx1010", "gfx1011", "gfx1012", "gfx1030", "gfx1031", "gfx1032", "gfx1033", "gfx1034",
                         "gfx1035", "gfx1036", "gfx1100", "gfx1101", "gfx1102", "gfx1103", "gfx1150", "gfx1151",
                         "gfx1152", "gfx1153", "gfx1200", "gfx1201"}
NVIDIA_RTX_4070 = ("NVIDIA GeForce RTX 4070", "32.0.15.6094", "PCI\\VEN_10DE&DEV_2786&SUBSYS_51611462&REV_A1\\4&1")
AMD_RX_7900_XTX = ("AMD Radeon RX 7900 XTX", "32.0.21025.1024", "PCI\\VEN_1002&DEV_744C&SUBSYS_0E3B1002&REV_C8\\6&1")
AMD_RX_9070_XT = ("AMD Radeon RX 9070 XT", "32.0.21025.1024", "PCI\\VEN_1002&DEV_7550&SUBSYS_24121EAE&REV_C0\\6&2")
AMD_RX_6800 = ("AMD Radeon RX 6800", "32.0.21025.1024", "PCI\\VEN_1002&DEV_73BF&SUBSYS_0E3A1002&REV_C3\\6&3")
AMD_RADEON_780M = ("AMD Radeon 780M Graphics", "32.0.21025.1024", "PCI\\VEN_1002&DEV_15BF&SUBSYS_0B111025&REV_C1\\4&5")
AMD_RADEON_610M = ("AMD Radeon(TM) Graphics", "32.0.21025.1024", "PCI\\VEN_1002&DEV_164E&SUBSYS_88771043&REV_C1\\4&6")
AMD_FUTURE_CARD = ("AMD Radeon RX 10070", "33.0.1", "PCI\\VEN_1002&DEV_7FFF&SUBSYS_00000000&REV_00\\6&7")
AMD_VEGA_8 = ("AMD Radeon(TM) Vega 8 Graphics", "31.0.12027.9001", "PCI\\VEN_1002&DEV_15D8&SUBSYS_86331043&REV_C2\\3&8")
INTEL_ARC_A770 = ("Intel(R) Arc(TM) A770 Graphics", "32.0.101.6874", "PCI\\VEN_8086&DEV_56A0&SUBSYS_1020&REV_08")
INTEL_UHD_770 = ("Intel(R) UHD Graphics 770", "32.0.101.6874", "PCI\\VEN_8086&DEV_4680&SUBSYS_86941043&REV_0C\\3&10")


def windows(*controllers, nvidia_line: str | None = None):
    """The readings of a Windows machine: Win32_VideoController as PowerShell gives it (an object for one controller)
    and, with `nvidia_line`, nvidia-smi."""
    entries = [{"Name": name, "DriverVersion": driver, "PNPDeviceID": pnp} for name, driver, pnp in controllers]
    output = json.dumps(entries[0] if len(entries) == 1 else entries)

    def run(command):
        if command[0] == "powershell":
            return output
        return nvidia_line if command[0] == "nvidia-smi" else None
    return run


@pytest.mark.parametrize("controller, gfx", [
    (AMD_RX_7900_XTX, "gfx1100"), (AMD_RX_9070_XT, "gfx1201"), (AMD_RX_6800, "gfx1030"), (AMD_RADEON_780M, "gfx1103"),
    (AMD_RADEON_610M, "gfx1036"),
])
def test_amd_on_windows_downloads_the_rocm_of_its_family_by_the_pci_device_id(tmp_path, controller, gfx):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(controller), tmp_path, WINDOWS_ROCM_FAMILIES)
    assert (selection.variant, selection.backend, selection.gfx) == ("rocm", "rocm", gfx)
    assert (selection.gpu_name, selection.driver, selection.fallback_reason) == (controller[0], controller[1], "")


@pytest.mark.parametrize("controller, gfx", [(AMD_FUTURE_CARD, ""), (AMD_VEGA_8, "")])
def test_an_amd_card_windows_rocm_does_not_know_falls_to_cpu_with_its_reason(tmp_path, controller, gfx):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(controller), tmp_path, WINDOWS_ROCM_FAMILIES)
    assert (selection.variant, selection.gfx, selection.fallback_reason) == ("cpu", gfx, "unsupported-gfx")
    assert selection.gpu_name == controller[0]


def test_an_amd_family_without_a_windows_wheel_falls_to_cpu_with_its_family(tmp_path):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(AMD_RX_6800), tmp_path, {"gfx1100", "gfx1201"})
    assert (selection.variant, selection.gfx, selection.fallback_reason) == ("cpu", "gfx1030", "unsupported-gfx")


def test_without_a_windows_rocm_manifest_amd_runs_on_the_cpu(tmp_path):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(AMD_RX_7900_XTX), tmp_path)
    assert (selection.variant, selection.fallback_reason) == ("cpu", "unsupported-gfx")


def test_an_amd_card_wins_over_the_amd_graphics_of_the_processor(tmp_path):
    run = windows(AMD_RADEON_610M, AMD_RX_9070_XT)
    selection = gpu_probe.select_engine("win32", "AMD64", run, tmp_path, WINDOWS_ROCM_FAMILIES)
    assert (selection.gpu_name, selection.gfx) == ("AMD Radeon RX 9070 XT", "gfx1201")


def test_a_supported_amd_card_wins_over_intel_graphics_on_windows(tmp_path):
    run = windows(INTEL_UHD_770, AMD_RX_7900_XTX)
    assert gpu_probe.select_engine("win32", "AMD64", run, tmp_path, WINDOWS_ROCM_FAMILIES).variant == "rocm"


def test_nvidia_wins_over_amd_graphics_on_windows(tmp_path):
    run = windows(AMD_RADEON_780M, NVIDIA_RTX_4070, nvidia_line="NVIDIA GeForce RTX 4070, 560.94, 8.9")
    assert gpu_probe.select_engine("win32", "AMD64", run, tmp_path, WINDOWS_ROCM_FAMILIES).variant == "cuda"


def test_an_nvidia_card_without_nvidia_smi_is_not_taken_for_amd(tmp_path):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(NVIDIA_RTX_4070), tmp_path, WINDOWS_ROCM_FAMILIES)
    assert selection == gpu_probe.Selection("cpu")


def test_intel_arc_on_windows_by_the_video_controller_name(tmp_path):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(AMD_VEGA_8, INTEL_ARC_A770), tmp_path,
                                        WINDOWS_ROCM_FAMILIES)
    assert (selection.variant, selection.driver) == ("xpu", "32.0.101.6874")


def test_intel_graphics_that_are_not_arc_fall_to_cpu_with_their_reason(tmp_path):
    selection = gpu_probe.select_engine("win32", "AMD64", windows(INTEL_UHD_770), tmp_path, WINDOWS_ROCM_FAMILIES)
    assert (selection.variant, selection.gpu_name, selection.fallback_reason) == (
        "cpu", "Intel(R) UHD Graphics 770", "unsupported-intel")


def test_an_unreadable_controller_list_is_no_gpu(tmp_path):
    def run(command):
        return "not json" if command[0] == "powershell" else None
    assert gpu_probe.select_engine("win32", "AMD64", run, tmp_path, WINDOWS_ROCM_FAMILIES) == gpu_probe.Selection("cpu")


def test_every_mapped_amd_family_has_a_windows_wheel_and_the_ranges_do_not_overlap():
    families = {family for _first, _last, family in gpu_probe.AMD_DEVICE_FAMILIES}
    assert families <= WINDOWS_ROCM_FAMILIES
    ranges = sorted((first, last) for first, last, _family in gpu_probe.AMD_DEVICE_FAMILIES)
    assert all(first <= last for first, last in ranges)
    assert all(previous[1] < current[0] for previous, current in itertools.pairwise(ranges))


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
