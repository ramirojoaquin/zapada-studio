"""Which AI engine to download, decided without torch (it is not installed yet): a look at the machine on the first
start of an installed app. `zapada.runtime.device` decides at run time with the torch that is installed.

In order, the first match wins:
1. macOS on Apple Silicon: `mps` (the PyPI torch).
2. `nvidia-smi` answers: `cuda` (CUDA 12.6, every card from Maxwell to Hopper), or `cuda13` (CUDA 13.0) for compute
   capability 10 or more (Blackwell: RTX 50), which CUDA 12.6 does not build for. A driver older than the one the
   CUDA version needs, or a card older than Maxwell, falls to CPU with its reason.
3. Linux with an AMD GPU whose family (`gfx_target_version` in the kfd topology) has a ROCm wheel: `rocm`, with only
   that family's wheel. Without read and write access to /dev/kfd (the user is not in the `render` group) it falls to
   CPU with its reason.
4. An Intel Arc GPU (or a Core Ultra with Arc graphics): `xpu`. Linux by PCI vendor and device id, Windows by the
   name of the video controller.
5. Otherwise `cpu` (also Windows with AMD, which has no PyTorch wheel).

Every reading (commands, sysfs, the system) is injectable for the tests. Standard library only.
"""
from __future__ import annotations

import json
import os
import platform as platform_module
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
KFD_TOPOLOGY = Path("sys/class/kfd/kfd/topology/nodes")
DRM_CARDS = Path("sys/class/drm")
KFD_DEVICE = Path("dev/kfd")

Runner = Callable[[Sequence[str]], str | None]


@dataclass(frozen=True)
class Selection:
    """The engine to download: `variant` names its manifest (`cuda`, `cuda13`, `rocm`, `xpu`, `mps` or `cpu`) and
    `backend` the device family (`cuda` for both CUDA variants). `fallback_reason` says why a GPU was found but CPU
    was chosen (a code: `old-driver`, `old-gpu`, `no-kfd-access`, `unsupported-gfx`)."""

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


def can_read_and_write(path: Path) -> bool:
    return os.access(path, os.R_OK | os.W_OK)


def probe_intel_linux(root: Path) -> Selection | None:
    for card in sorted((root / DRM_CARDS).glob("card[0-9]*")):
        vendor, device = card / "device" / "vendor", card / "device" / "device"
        if not (vendor.is_file() and device.is_file()):
            continue
        device_id = device.read_text(encoding="utf-8").strip().lower()
        if vendor.read_text(encoding="utf-8").strip().lower() == INTEL_VENDOR and \
                device_id.startswith(INTEL_ARC_DEVICE_PREFIXES):
            return Selection(XPU, f"Intel {device_id}")
    return None


def probe_intel_windows(run: Runner) -> Selection | None:
    output = run(["powershell", "-NoProfile", "-Command",
                  "Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion | ConvertTo-Json"])
    try:
        controllers = json.loads(output or "[]")
    except ValueError:
        return None
    for controller in controllers if isinstance(controllers, list) else [controllers]:
        name = str((controller or {}).get("Name", ""))
        if "intel" in name.lower() and "arc" in name.lower():
            return Selection(XPU, name, str(controller.get("DriverVersion", "")))
    return None


def select_engine(system: str | None = None, machine: str | None = None, run: Runner = run_command,
                  root: Path = Path("/"), rocm_families: Collection[str] = (),
                  can_use_kfd: Callable[[Path], bool] = can_read_and_write) -> Selection:
    """The engine to download for this machine (see the module docstring). `rocm_families` are the gfx families the
    ROCm manifest has a wheel for."""
    system = sys.platform if system is None else system
    system = "linux" if system.startswith("linux") else system
    machine = platform_module.machine() if machine is None else machine
    if system == "darwin":
        return Selection(MPS, "Apple Silicon") if machine == "arm64" else Selection(CPU)
    nvidia = probe_nvidia(run, system)
    if nvidia is not None and nvidia.variant != CPU:
        return nvidia
    amd = probe_amd(root, rocm_families, can_use_kfd) if system == "linux" else None
    if amd is not None and amd.variant != CPU:
        return amd
    intel = probe_intel_linux(root) if system == "linux" else probe_intel_windows(run) if system == "win32" else None
    if intel is not None:
        return intel
    return nvidia or amd or Selection(CPU)
