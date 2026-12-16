"""Real startup of the app through its entry point (`python -m zapada app`), without a window: all the packages are
imported, the main window is built, the event loop runs and the live piano finishes loading (or reports that it is
not there), with no error along the way."""
import os
import subprocess
import sys
import time
from pathlib import Path

from zapada.audio.audio_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE

STARTUP_LIMIT_SECONDS = 60
POLL_SECONDS = 0.2
# The live piano starts loading only after the window is shown; either of its 2 notices says the app
# reached the event loop.
READY_MARKERS = ("Live piano ready", "Live piano not available")
ERROR_MARKERS = ("Traceback", " ERROR ", " CRITICAL ")


def test_the_app_starts_through_its_entry_point_without_errors(tmp_path: Path):
    environment = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        # QSettings (app preferences) and the Zapada Studio locations, in the test's folders.
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "ZAPADA_CONFIG_DIR": str(tmp_path / "config"),
        "ZAPADA_CACHE_DIR": str(tmp_path / "cache"),
        "ZAPADA_LIBRARY_DIR": str(tmp_path / "library"),
        AUDIO_DEVICE_ENV: NULL_AUDIO_DEVICE,
    }
    log_path = tmp_path / "stderr.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "zapada", "app"], cwd=tmp_path, env=environment,
                                   stdout=subprocess.DEVNULL, stderr=log)
        try:
            deadline = time.monotonic() + STARTUP_LIMIT_SECONDS
            output = ""
            while time.monotonic() < deadline and process.poll() is None:
                output = log_path.read_text(encoding="utf-8", errors="replace")
                if any(marker in output for marker in READY_MARKERS):
                    break
                time.sleep(POLL_SECONDS)
            is_running = process.poll() is None
        finally:
            process.terminate()
            process.wait(timeout=30)
    output = log_path.read_text(encoding="utf-8", errors="replace")
    assert is_running, f"the app ended on its own while starting:\n{output}"
    assert any(marker in output for marker in READY_MARKERS), f"the app never showed the window:\n{output}"
    # Without the piano installed, its notice comes out as an error and that is expected: it does not count.
    errors = [line for line in output.splitlines()
              if any(marker in line for marker in ERROR_MARKERS) and not any(ready in line for ready in READY_MARKERS)]
    assert not errors, output
