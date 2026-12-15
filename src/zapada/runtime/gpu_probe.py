"""Which AI engine to download, decided without torch (it is not installed yet): a look at the machine on the first
start of an installed app. `zapada.runtime.device` decides at run time with the torch that is installed.

In order, the first match wins:
1. macOS on Apple Silicon: `mps` (the PyPI torch).
2. `nvidia-smi` answers: `cuda` (CUDA 12.6, every card from Maxwell to Hopper), or `cuda13` (CUDA 13.0) for compute
   capability 10 or more (Blackwell: RTX 50), which CUDA 12.6 does not build for. A driver older than the one the
   CUDA version needs, or a card older than Maxwell, falls to CPU with its reason.
3. An AMD GPU whose family has a ROCm wheel in the system's manifest: `rocm`, with only that family's wheels. Linux
   reads the family from the kfd topology (`gfx_target_version`); without read and write access to /dev/kfd (the user
   is not in the `render` group) it falls to CPU with its reason. Windows reads the PCI device id of each video
   controller and maps it to its family (`AMD_DEVICE_FAMILIES`), preferring a card over the processor's graphics.
   A card of a family without a wheel, or one the table does not know, falls to CPU with its reason.
4. An Intel Arc GPU (or a Core Ultra with Arc graphics): `xpu`. Linux by PCI vendor and device id, Windows by the
   name of the video controller. Other Intel graphics (UHD, Iris Xe), which PyTorch does not support, fall to CPU
   with their reason.
5. Otherwise `cpu`.

Every reading (commands, sysfs, the system) is injectable for the tests. Standard library only.
"""
from __future__ import annotations

import json
import os
import platform as platform_module
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from zapada.runtime.processes import hidden_window_options

CPU = "cpu"
CUDA = "cuda"
CUDA13 = "cuda13"
ROCM = "rocm"
XPU = "xpu"
MPS = "mps"
VARIANTS = (CUDA, CUDA13, ROCM, XPU, MPS, CPU)
QUERY_TIMEOUT_SECONDS = 5

# CUDA 12.6 wheels are built for compute capability 5.0 to 9.0 and CUDA 13.0 ones for 7.5 to 12.0 (PyTorch 2.14,
# .ci/wheel/linux/build_env_setup.py). The minimum drivers are NVIDIA's for each CUDA major version (CUDA toolkit
# release notes: 12.x from 525.60.13 on Linux and 527.41 on Windows, 13.x from the R580 branch).
MINIMUM_COMPUTE_CAPABILITY = 5.0
CUDA13_COMPUTE_CAPABILITY = 10.0
MINIMUM_DRIVER = {CUDA: {"linux": (525, 60), "win32": (527, 41)}, CUDA13: {"linux": (580, 0), "win32": (580, 0)}}

INTEL_VENDOR = "0x8086"
# PCI device id prefixes of Intel GPUs with XPU support: Alchemist (56xx), Battlemage (E2xx), Meteor Lake and Arrow
# Lake Arc graphics (7Dxx), Lunar Lake (64xx) and Panther Lake (B0xx).
INTEL_ARC_DEVICE_PREFIXES = ("0x56", "0xe2", "0x7d", "0x64", "0xb0")
AMD_PCI_VENDOR = 0x1002
# PCI device id (or a range of them) of each AMD GPU and its LLVM family: the chip of each id from the PCI ID Repository
# (pci-ids.ucw.cz, 2026-12-14) and the Linux amdgpu driver (amdgpu_drv.c), the family of each chip from the kfd
# (kfd_device.c, gfx_target_version) and LLVM's processor table (AMDGPUUsage). Only families with a ROCm wheel.
AMD_DEVICE_FAMILIES: tuple[tuple[int, int, str], ...] = (
    (0x7310, 0x731F, "gfx1010"),  # Navi 10: Radeon RX 5600 and 5700
    (0x7360, 0x7362, "gfx1011"),  # Navi 12: Radeon Pro 5600M and V520
    (0x7340, 0x734F, "gfx1012"),  # Navi 14: Radeon RX 5500
    (0x73A0, 0x73BF, "gfx1030"),  # Navi 21: Radeon RX 6800 to 6950 XT, PRO W6800
    (0x73C0, 0x73DF, "gfx1031"),  # Navi 22: Radeon RX 6700 and 6750 XT
    (0x73E0, 0x73EF, "gfx1032"),  # Navi 23: Radeon RX 6600 and 6650 XT
    (0x73FF, 0x73FF, "gfx1032"),
    (0x7420, 0x743F, "gfx1034"),  # Navi 24: Radeon RX 6400 and 6500 XT
    (0x163F, 0x163F, "gfx1033"),  # Van Gogh (Steam Deck)
    (0x1435, 0x1435, "gfx1033"),
    (0x164D, 0x164D, "gfx1035"),  # Rembrandt: Radeon 660M and 680M
    (0x1681, 0x1681, "gfx1035"),
    (0x164E, 0x164E, "gfx1036"),  # Raphael, Granite Ridge and Mendocino: Radeon 610M
    (0x13C0, 0x13C0, "gfx1036"),
    (0x1506, 0x1506, "gfx1036"),
    (0x7440, 0x745F, "gfx1100"),  # Navi 31: Radeon RX 7900 XT, XTX and GRE, PRO W7800 and W7900
    (0x7460, 0x747F, "gfx1101"),  # Navi 32: Radeon RX 7700 XT and 7800 XT
    (0x7480, 0x749F, "gfx1102"),  # Navi 33: Radeon RX 7600 and 7600 XT
    (0x73F0, 0x73F0, "gfx1102"),
    (0x15BF, 0x15BF, "gfx1103"),  # Phoenix and Hawk Point: Radeon 740M, 760M and 780M
    (0x15C8, 0x15C8, "gfx1103"),
    (0x164F, 0x164F, "gfx1103"),
    (0x1900, 0x1901, "gfx1103"),
    (0x150E, 0x150E, "gfx1150"),  # Strix Point: Radeon 880M and 890M
    (0x1586, 0x1586, "gfx1151"),  # Strix Halo: Radeon 8050S and 8060S
    (0x1114, 0x1114, "gfx1152"),  # Krackan Point: Radeon 840M and 860M
    (0x7590, 0x759F, "gfx1200"),  # Navi 44: Radeon RX 9060 XT
    (0x7550, 0x755F, "gfx1201"),  # Navi 48: Radeon RX 9070, 9070 XT and AI PRO R9700
)
# Families of the graphics inside AMD processors: a machine with a card and one of these uses the card.
AMD_INTEGRATED_FAMILIES = frozenset({"gfx1033", "gfx1035", "gfx1036", "gfx1103", "gfx1150", "gfx1151", "gfx1152",
                                     "gfx1153"})
PCI_IDS_PATTERN = re.compile(r"VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})", re.IGNORECASE)
WINDOWS_CONTROLLERS_QUERY = ("Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, PNPDeviceID | "
                             "ConvertTo-Json")
KFD_TOPOLOGY = Path("sys/class/kfd/kfd/topology/nodes")
DRM_CARDS = Path("sys/class/drm")
KFD_DEVICE = Path("dev/kfd")

Runner = Callable[[Sequence[str]], str | None]


@dataclass(frozen=True)
class Selection:
    """The engine to download: `variant` names its manifest (`cuda`, `cuda13`, `rocm`, `xpu`, `mps` or `cpu`) and
    `backend` the device family (`cuda` for both CUDA variants). `fallback_reason` says why a GPU was found but CPU
    was chosen (a code: `old-driver`, `old-gpu`, `no-kfd-access`, `unsupported-gfx`, `unsupported-intel`)."""

    variant: str
    gpu_name: str = ""
    driver: str = ""
    gfx: str = ""
    fallback_reason: str = ""

    @property
    def backend(self) -> str:
        return CUDA if self.variant == CUDA13 else self.variant

    def to_payload(self) -> dict[str, str]:
        return {**asdict(self), "backend": self.backend}


def run_command(command: Sequence[str]) -> str | None:
    """The output of a vendor tool; None if it is not there, fails or hangs."""
    try:
        return subprocess.run(list(command), capture_output=True, text=True, check=True,
                              timeout=QUERY_TIMEOUT_SECONDS, **hidden_window_options()).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def parse_version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split(".") if part.isdigit())


def probe_nvidia(run: Runner, system: str) -> Selection | None:
    output = run(["nvidia-smi", "--query-gpu=name,driver_version,compute_cap", "--format=csv,noheader"])
    lines = [line for line in (output or "").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        name, driver, capability = (field.strip() for field in lines[0].rsplit(",", 2))
        compute_capability = float(capability)
    except ValueError:
        return None
    if compute_capability < MINIMUM_COMPUTE_CAPABILITY:
        return Selection(CPU, name, driver, fallback_reason="old-gpu")
    variant = CUDA13 if compute_capability >= CUDA13_COMPUTE_CAPABILITY else CUDA
    minimum = MINIMUM_DRIVER[variant].get(system, MINIMUM_DRIVER[variant]["linux"])
    if parse_version(driver)[:2] < minimum:
        return Selection(CPU, name, driver, fallback_reason="old-driver")
    return Selection(variant, name, driver)


def gfx_name(target_version: int) -> str:
    """The LLVM name of an AMD GPU family from its kfd `gfx_target_version` (110000 is gfx1100, 90010 is gfx90a)."""
    major, minor, stepping = target_version // 10000, target_version // 100 % 100, target_version % 100
    return f"gfx{major}{minor:x}{stepping:x}"


def read_amd_families(root: Path) -> list[str]:
    """The gfx families of the AMD GPUs the kernel driver exposes (the CPU node has version 0 and is skipped)."""
    families = []
    for properties in sorted((root / KFD_TOPOLOGY).glob("*/properties")):
        for line in properties.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition(" ")
            if key == "gfx_target_version" and value.strip().isdigit() and int(value):
                families.append(gfx_name(int(value)))
    return families


def probe_amd(root: Path, rocm_families: Collection[str], can_use_kfd: Callable[[Path], bool]) -> Selection | None:
    families = read_amd_families(root)
    if not families:
        return None
    supported = [family for family in families if family in rocm_families]
    if not supported:
        return Selection(CPU, families[0], gfx=families[0], fallback_reason="unsupported-gfx")
    if not can_use_kfd(root / KFD_DEVICE):
        return Selection(CPU, supported[0], gfx=supported[0], fallback_reason="no-kfd-access")
    return Selection(ROCM, f"AMD {supported[0]}", gfx=supported[0])


@dataclass(frozen=True)
class VideoController:
    """A video controller as Windows reports it (Win32_VideoController)."""

    name: str
    driver: str = ""
    vendor_id: int = 0
    device_id: int = 0


def parse_video_controllers(output: str | None) -> list[VideoController]:
    """The controllers of the PowerShell JSON (an object for one, a list for several); [] if it is unreadable."""
    try:
        document = json.loads(output or "[]")
    except ValueError:
        return []
    controllers = []
    for entry in document if isinstance(document, list) else [document]:
        if not isinstance(entry, dict):
            continue
        ids = PCI_IDS_PATTERN.search(str(entry.get("PNPDeviceID") or ""))
        vendor_id, device_id = (int(ids[1], 16), int(ids[2], 16)) if ids else (0, 0)
        controllers.append(VideoController(str(entry.get("Name") or ""), str(entry.get("DriverVersion") or ""),
                                           vendor_id, device_id))
    return controllers


def read_windows_controllers(run: Runner) -> list[VideoController]:
    return parse_video_controllers(run(["powershell", "-NoProfile", "-Command", WINDOWS_CONTROLLERS_QUERY]))


def amd_family(device_id: int) -> str:
    """The LLVM family of an AMD GPU by its PCI device id; "" if the table does not know it."""
    return next((family for first, last, family in AMD_DEVICE_FAMILIES if first <= device_id <= last), "")


def probe_amd_windows(controllers: Sequence[VideoController], rocm_families: Collection[str]) -> Selection | None:
    """The AMD controller to use on Windows: one whose family has a wheel, a card before the processor's graphics."""
    amd = [(controller, amd_family(controller.device_id)) for controller in controllers
           if controller.vendor_id == AMD_PCI_VENDOR]
    if not amd:
        return None
    supported = sorted(((controller, family) for controller, family in amd if family in rocm_families),
                       key=lambda pair: pair[1] in AMD_INTEGRATED_FAMILIES)
    if not supported:
        controller, family = amd[0]
        return Selection(CPU, controller.name, controller.driver, family, fallback_reason="unsupported-gfx")
    controller, family = supported[0]
    return Selection(ROCM, controller.name, controller.driver, family)


def can_read_and_write(path: Path) -> bool:
    return os.access(path, os.R_OK | os.W_OK)


def probe_intel_linux(root: Path) -> Selection | None:
    """An Intel Arc card: `xpu`; other Intel graphics: CPU with its reason; None without Intel graphics."""
    unsupported = None
    for card in sorted((root / DRM_CARDS).glob("card[0-9]*")):
        vendor, device = card / "device" / "vendor", card / "device" / "device"
        if not (vendor.is_file() and device.is_file()) or \
                vendor.read_text(encoding="utf-8").strip().lower() != INTEL_VENDOR:
            continue
        device_id = device.read_text(encoding="utf-8").strip().lower()
        if device_id.startswith(INTEL_ARC_DEVICE_PREFIXES):
            return Selection(XPU, f"Intel {device_id}")
        unsupported = unsupported or Selection(CPU, f"Intel {device_id}", fallback_reason="unsupported-intel")
    return unsupported


def probe_intel_windows(controllers: Sequence[VideoController]) -> Selection | None:
    """Like `probe_intel_linux`, by the name of the video controller (Arc graphics carry it in the name)."""
    unsupported = None
    for controller in controllers:
        name = controller.name.lower()
        if "intel" not in name:
            continue
        if "arc" in name:
            return Selection(XPU, controller.name, controller.driver)
        unsupported = unsupported or Selection(CPU, controller.name, controller.driver,
                                               fallback_reason="unsupported-intel")
    return unsupported


def select_engine(system: str | None = None, machine: str | None = None, run: Runner = run_command,
                  root: Path = Path("/"), rocm_families: Collection[str] = (),
                  can_use_kfd: Callable[[Path], bool] = can_read_and_write) -> Selection:
    """The engine to download for this machine (see the module docstring). `rocm_families` are the gfx families the
    system's ROCm manifest has a wheel for."""
    system = sys.platform if system is None else system
    system = "linux" if system.startswith("linux") else system
    machine = platform_module.machine() if machine is None else machine
    if system == "darwin":
        return Selection(MPS, "Apple Silicon") if machine == "arm64" else Selection(CPU)
    nvidia = probe_nvidia(run, system)
    if nvidia is not None and nvidia.variant != CPU:
        return nvidia
    controllers = read_windows_controllers(run) if system == "win32" else []
    if system == "linux":
        amd, intel = probe_amd(root, rocm_families, can_use_kfd), probe_intel_linux(root)
    else:
        amd, intel = probe_amd_windows(controllers, rocm_families), probe_intel_windows(controllers)
    for selection in (amd, intel):
        if selection is not None and selection.variant != CPU:
            return selection
    return nvidia or amd or intel or Selection(CPU)
