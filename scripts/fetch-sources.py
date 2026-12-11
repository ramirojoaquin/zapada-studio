"""Downloads what the installer of one system is built from (packaging/sources.json) into a cache folder, all files at
once and each one over several connections, and checks every file's sha256 and size. A file already in the cache with
the right sha256 is kept; a cut download resumes.

    python scripts/fetch-sources.py <cache> --platform linux|win32|darwin [--name NAME ...]
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_DIR / "src"))

from zapada.runtime import model_downloads
from zapada.runtime.model_downloads import ModelFile

SOURCES_FILE = REPOSITORY_DIR / "packaging" / "sources.json"
PARALLEL_FILES = 8


def load_sources(platform: str, names: list[str] | None = None) -> list[ModelFile]:
    entries = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))["files"]
    return [ModelFile(entry["name"], entry["sha256"], entry["size"], (entry["url"],)) for entry in entries
            if platform in entry["platforms"] and (not names or entry["name"] in names)]


def fetch(cache: Path, files: list[ModelFile]) -> list[Path]:
    missing = model_downloads.missing_model_files(cache, files)
    print(f"{len(files) - len(missing)} of {len(files)} files already in {cache}", flush=True)

    def download(model_file: ModelFile) -> Path:
        path = model_downloads.download_model_file(model_file, cache, lambda done, total: None)
        print(f"ok {model_file.name} ({model_file.size / 1e6:.1f} MB, sha256 checked)", flush=True)
        return path

    with ThreadPoolExecutor(PARALLEL_FILES) as pool:
        list(pool.map(download, missing))
    return [cache / model_file.name for model_file in files]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cache", type=Path)
    parser.add_argument("--platform", required=True, choices=("linux", "win32", "darwin"))
    parser.add_argument("--name", action="append", help="only these files (repeatable)")
    arguments = parser.parse_args()
    fetch(arguments.cache, load_sources(arguments.platform, arguments.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
