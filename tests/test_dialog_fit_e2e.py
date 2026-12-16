"""Every dialog and popup of the app shows its texts whole: with the longest texts it can hold (progress details, error
messages, long paths), at the Windows scales 100 %, 125 % and 150 % and in English, Spanish, German and Russian, each
visible label, button and check box fits its geometry and nothing lies outside the window.

The cases live in `dialog_fit_cases.py`. Each scale runs once, in a subprocess of its own (QT_SCALE_FACTOR is read when
the application starts), on a 1920 x 1080 laptop screen; with xdist the first worker that needs a scale runs it under a
file lock and the rest read its result."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from dialog_fit_cases import CASES, LANGUAGES, SCALES
from filelock import FileLock

from zapada.runtime import locations

TESTS_DIR = Path(__file__).parent
LAPTOP_SCREEN = {"screens": [{"name": "laptop", "x": 0, "y": 0, "width": 1920, "height": 1080, "logicalDpi": 96,
                              "logicalBaseDpi": 96, "dpr": 1}]}
AUDIT_SECONDS = 600


def run_audit(scale: float, folder: Path) -> dict[str, dict[str, list[str]]]:
    # The platform argument is split at its colons, so it names the screen file relative to the folder the audit runs
    # in (`cwd`): a Windows path with a drive letter would cut it.
    screen = folder / "screen.json"
    screen.write_text(json.dumps(LAPTOP_SCREEN), encoding="utf-8")
    environment = {name: value for name, value in os.environ.items()
                   if name not in {location.variable for location in locations.LOCATIONS}}
    environment |= {"QT_SCALE_FACTOR": str(scale), "QT_QPA_PLATFORM": f"offscreen:configfile={screen.name}",
                    locations.CONFIG_DIR_VARIABLE: str(folder / "config"),
                    "PYTHONPATH": os.pathsep.join([str(TESTS_DIR.parent / "src"), str(TESTS_DIR)])}
    result = subprocess.run([sys.executable, str(TESTS_DIR / "dialog_fit_cases.py")], cwd=folder, env=environment,
                            capture_output=True, text=True, timeout=AUDIT_SECONDS, check=False)
    assert result.returncode == 0, f"the audit at scale {scale} failed:\n{result.stderr[-4000:]}"
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="session")
def audit_results(tmp_path_factory, worker_id):
    """The misfits of every case and language per scale, computed once for the whole run."""
    shared = tmp_path_factory.getbasetemp() if worker_id == "master" else tmp_path_factory.getbasetemp().parent
    results: dict[float, dict[str, dict[str, list[str]]]] = {}

    def read(scale: float) -> dict[str, dict[str, list[str]]]:
        if scale not in results:
            folder = shared / f"dialog-fit-{scale}"
            cached = folder / "result.json"
            with FileLock(f"{folder}.lock"):
                if not cached.exists():
                    folder.mkdir(exist_ok=True)
                    cached.write_text(json.dumps(run_audit(scale, folder)), encoding="utf-8")
            results[scale] = json.loads(cached.read_text(encoding="utf-8"))
        return results[scale]

    return read


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("case", list(CASES))
def test_every_text_of_the_dialog_shows_whole(audit_results, case, scale, language):
    misfits = audit_results(scale)[case][language]
    assert not misfits, f"{case} at {scale:.0%} in {language}:\n" + "\n".join(misfits)
