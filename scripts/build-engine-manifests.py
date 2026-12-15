"""Builds the AI engine manifests of the installed app: one JSON per system and variant (`linux-cuda.json`, ...) with
the exact wheels the first start downloads, taken from uv.lock.

Usage: uv run python scripts/build-engine-manifests.py <output-folder> [--platform linux|win32|darwin ...]
           [--built-wheels <folder> --built-wheels-url <url>] [--allow-missing]
       uv run python scripts/build-engine-manifests.py - --list-sources linux|win32|darwin

For each variant it runs `uv export --format pylock.toml` with `--extra engines` and the variant's PyTorch extra,
keeps the packages whose marker matches the system, leaves out the ones the app already brings (the same export
without extras) and picks the wheel of each package for the system (manylinux up to glibc 2.34, macOS 14 on Apple
Silicon, Windows x64). The PyTorch index does not publish sizes: they come from a HEAD request, which also proves the
URL exists. Packages published only as source (diffq, sox, ...) need the wheels CI builds (`--built-wheels`, served
from the release at `--built-wheels-url`); `--allow-missing` leaves them out with a warning (local builds only). The
ROCm wheels of each GPU family (or group of families) carry their `gfx` so the app downloads only its own. Format in
docs/formats.md.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from packaging.markers import Marker
from packaging.utils import parse_wheel_filename

REPOSITORY = Path(__file__).resolve().parent.parent
MANIFEST_FORMAT = 1
PYTHON_TAG = "cp312"
# Highest platform tag the wheels may need: manylinux 2_34 (the PySide6 wheel; the app itself needs glibc 2.35, the
# build image's), macOS 14 (the PySide6 wheel).
LINUX_GLIBC = (2, 34)
MACOS_VERSION = (14, 0)
PLATFORM_VARIANTS = {"linux": ("cpu", "cuda", "cuda13", "rocm", "xpu"),
                     "win32": ("cpu", "cuda", "cuda13", "rocm", "xpu"), "darwin": ("mps",)}
MARKER_ENVIRONMENTS = {
    "linux": {"sys_platform": "linux", "platform_machine": "x86_64", "platform_system": "Linux"},
    "win32": {"sys_platform": "win32", "platform_machine": "AMD64", "platform_system": "Windows"},
    "darwin": {"sys_platform": "darwin", "platform_machine": "arm64", "platform_system": "Darwin"},
}
# The packages with the code of one AMD GPU family (gfx1100) or of a group of them (gfx110x, gfx12-0): the ROCm SDK's
# and, on Windows, those of AMD's torch and torchvision.
ROCM_FAMILY_PATTERN = re.compile(r"^(?:rocm-sdk-device|amd-torch-device|amd-torchvision-device)-(gfx[0-9a-z-]+)$")
HEAD_CONNECTIONS = 16
HEAD_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class Wheel:
    name: str
    version: str
    filename: str
    url: str
    sha256: str
    size: int | None
    gfx: str = ""

    def to_payload(self) -> dict:
        payload = {"name": self.name, "version": self.version, "filename": self.filename, "url": self.url,
                   "sha256": self.sha256, "size": self.size}
        return {**payload, "gfx": self.gfx} if self.gfx else payload


def platform_score(tag_platform: str, platform: str) -> int | None:
    """How well a wheel's platform tag fits the system (higher is better), or None if it cannot run there."""
    if tag_platform == "any":
        return 0
    if platform == "win32":
        return 2 if tag_platform == "win_amd64" else None
    if platform == "darwin":
        match = re.fullmatch(r"macosx_(\d+)_(\d+)_(arm64|universal2)", tag_platform)
        if match is None or (int(match[1]), int(match[2])) > MACOS_VERSION:
            return None
        return 3 if match[3] == "arm64" else 2
    if tag_platform == "linux_x86_64":
        return 1
    match = re.fullmatch(r"manylinux_(\d+)_(\d+)_x86_64", tag_platform)
    legacy = {"manylinux1_x86_64": (2, 5), "manylinux2010_x86_64": (2, 12), "manylinux2014_x86_64": (2, 17)}
    glibc = (int(match[1]), int(match[2])) if match else legacy.get(tag_platform)
    if glibc is None or glibc > LINUX_GLIBC:
        return None
    return 2


def runs_on_python(interpreter: str, abi: str) -> bool:
    """Whether a wheel's interpreter and ABI tags load on CPython 3.12: its own build, a pure Python wheel or a stable
    ABI (abi3) build for 3.12 or older."""
    if abi == "abi3":
        return interpreter.startswith("cp") and interpreter[2:].isdigit() and int(interpreter[2:]) <= 312
    return interpreter in (PYTHON_TAG, "py3", "py312") and abi in (PYTHON_TAG, "none")


def wheel_score(filename: str, platform: str) -> int | None:
    """The best fit among the tags of a wheel for CPython 3.12 on the system, or None if none fits."""
    _name, _version, _build, tags = parse_wheel_filename(filename)
    scores = [platform_score(tag.platform, platform) for tag in tags if runs_on_python(tag.interpreter, tag.abi)]
    fitting = [score for score in scores if score is not None]
    return max(fitting) if fitting else None


def pick_wheel(package: dict, platform: str) -> dict | None:
    candidates = [(wheel_score(unquote(wheel["url"].rsplit("/", 1)[1]), platform), wheel)
                  for wheel in package.get("wheels", [])]
    fitting = [(score, wheel) for score, wheel in candidates if score is not None]
    return max(fitting, key=lambda pair: pair[0])[1] if fitting else None


def applies(package: dict, platform: str) -> bool:
    marker = package.get("marker")
    return marker is None or Marker(marker).evaluate(MARKER_ENVIRONMENTS[platform])


def platform_packages(lock: dict, platform: str) -> list[dict]:
    return [package for package in lock.get("packages", []) if applies(package, platform)]


@functools.cache
def export_lock(extras: tuple[str, ...]) -> dict:
    """The pylock.toml of uv.lock with these extras and without the development groups, as a dictionary. Each set of
    extras is exported once: uv downloads every wheel the lock has no hash for (the ROCm ones) to hash it, and the
    ROCm extra serves both Linux and Windows."""
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "pylock.toml"
        options = [option for extra in extras for option in ("--extra", extra)]
        subprocess.run(["uv", "export", "--format", "pylock.toml", "--frozen", "--no-dev", "--no-emit-project",
                        "--quiet", *options, "-o", str(output)], cwd=REPOSITORY, check=True)
        return tomllib.loads(output.read_text(encoding="utf-8"))


def engine_extras(variant: str) -> tuple[str, ...]:
    """The extras of a variant's engine: the engines and the variant's PyTorch (macOS takes PyPI's)."""
    return ("engines",) if variant == "mps" else ("engines", variant)


def find_built_wheel(folder: Path | None, name: str, version: str, platform: str) -> Path | None:
    if folder is None:
        return None
    for path in sorted(folder.glob("*.whl")):
        wheel_name, wheel_version, _build, _tags = parse_wheel_filename(path.name)
        if wheel_name == name and str(wheel_version) == version and wheel_score(path.name, platform) is not None:
            return path
    return None


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def engine_wheels(engine_lock: dict, base_lock: dict, platform: str, built_wheels: Path | None,
                  built_wheels_url: str, allow_missing: bool) -> list[Wheel]:
    """The wheels the engine adds to the app on the system. Raises SystemExit listing the packages without a wheel."""
    base_names = {package["name"] for package in platform_packages(base_lock, platform)}
    wheels: list[Wheel] = []
    missing: list[str] = []
    for package in platform_packages(engine_lock, platform):
        name, version = package["name"], package["version"]
        if name in base_names:
            continue
        family = ROCM_FAMILY_PATTERN.match(name)
        gfx = family[1] if family else ""
        chosen = pick_wheel(package, platform)
        if chosen is not None:
            filename = unquote(chosen["url"].rsplit("/", 1)[1])
            wheels.append(Wheel(name, version, filename, chosen["url"], chosen["hashes"]["sha256"],
                                chosen.get("size"), gfx))
            continue
        built = find_built_wheel(built_wheels, name, version, platform)
        if built is not None:
            wheels.append(Wheel(name, version, built.name, f"{built_wheels_url.rstrip('/')}/{built.name}",
                                sha256_of(built), built.stat().st_size, gfx))
        elif allow_missing:
            print(f"warning: {platform}: {name} {version} has no wheel and was left out", file=sys.stderr)
        else:
            missing.append(f"{name} {version}")
    if missing:
        raise SystemExit(f"{platform}: no wheel for {', '.join(missing)} (build them and pass --built-wheels)")
    return sorted(wheels, key=lambda wheel: wheel.name)


def read_size(url: str) -> int:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "zapada-engine-manifest"})
    with urllib.request.urlopen(request, timeout=HEAD_TIMEOUT_SECONDS) as response:
        return int(response.headers["Content-Length"])


def fill_sizes(wheels: list[Wheel]) -> list[Wheel]:
    """Wheels without a size in the lock (the PyTorch index) get it from a HEAD request, all at once."""
    unknown = [wheel for wheel in wheels if wheel.size is None]
    with ThreadPoolExecutor(HEAD_CONNECTIONS) as pool:
        sizes = dict(zip((wheel.url for wheel in unknown), pool.map(read_size, (wheel.url for wheel in unknown)),
                         strict=True))
    return [wheel if wheel.size is not None else Wheel(**{**wheel.__dict__, "size": sizes[wheel.url]})
            for wheel in wheels]


def build_manifest(platform: str, variant: str, wheels: list[Wheel], lock_sha256: str) -> dict:
    return {"format": MANIFEST_FORMAT, "platform": platform, "variant": variant, "python": "3.12",
            "lock_sha256": lock_sha256, "download_size": sum(wheel.size or 0 for wheel in wheels),
            "wheels": [wheel.to_payload() for wheel in wheels]}


def source_requirements(platform: str) -> list[str]:
    """The packages of any variant that have no wheel for the system, as pip requirement lines with their sdist URL
    and sha256 from the lock (what CI builds with `pip wheel --require-hashes`)."""
    base_names = {package["name"] for package in platform_packages(export_lock(()), platform)}
    lines: set[str] = set()
    for variant in PLATFORM_VARIANTS[platform]:
        for package in platform_packages(export_lock(engine_extras(variant)), platform):
            if package["name"] in base_names or pick_wheel(package, platform) is not None or "sdist" not in package:
                continue
            sdist = package["sdist"]
            lines.add(f"{package['name']} @ {sdist['url']} --hash=sha256:{sdist['hashes']['sha256']}")
    return sorted(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--platform", action="append", choices=sorted(PLATFORM_VARIANTS))
    parser.add_argument("--built-wheels", type=Path)
    parser.add_argument("--built-wheels-url", default="")
    parser.add_argument("--allow-missing", action="store_true")
    parser.add_argument("--list-sources", metavar="PLATFORM", choices=sorted(PLATFORM_VARIANTS),
                        help="print the packages without a wheel for PLATFORM as hashed requirements, and exit")
    arguments = parser.parse_args()
    if arguments.list_sources:
        print("\n".join(source_requirements(arguments.list_sources)))
        return 0
    arguments.output.mkdir(parents=True, exist_ok=True)
    lock_sha256 = sha256_of(REPOSITORY / "uv.lock")
    base_lock = export_lock(())
    for platform in arguments.platform or sorted(PLATFORM_VARIANTS):
        for variant in PLATFORM_VARIANTS[platform]:
            engine_lock = export_lock(engine_extras(variant))
            wheels = fill_sizes(engine_wheels(engine_lock, base_lock, platform, arguments.built_wheels,
                                              arguments.built_wheels_url, arguments.allow_missing))
            manifest = build_manifest(platform, variant, wheels, lock_sha256)
            target = arguments.output / f"{platform}-{variant}.json"
            target.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
            print(f"{target.name}: {len(wheels)} wheels, {manifest['download_size'] / 1e9:.2f} GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
