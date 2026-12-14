"""Installs a downloaded update by itself: where this app was installed from, the download of the installer with its
size and sha256 checked, and the command that replaces the installation once the app has quit and starts it again.

Only an app run from an installed bundle updates itself (the AppImage, the per-user MSI or the macOS .app); a checkout,
an app installed by the system package manager (the .deb and .rpm, which `system_package_manager` detects: apt or dnf
updates those) and an app with ZAPADA_NO_UPDATE_CHECK set stay in "Notify only". Only an update whose
`latest.json` carries a valid signature (`Update.is_authentic`) is downloaded. What is replaced, per system:

- Linux: the running `$APPIMAGE` file, by an atomic rename of the new one (copied next to it) while the app still
  runs, then a shell waits for the app to end and starts it again.
- Windows: a PowerShell waits for the app to end, installs the new MSI with msiexec's own progress bar and no
  questions (`msiexec /i "<file>" /passive /norestart`, which upgrades the per-user install in place; it tries again
  while another installation runs, error 1618) and starts the app again.
- macOS: a shell waits for the app to end, shows a window that says what is happening, mounts the dmg read-only,
  copies its .app next to the installed one with `ditto`, swaps the two names, detaches the image and opens the app
  again.

An update is never silent: the app says what will happen before it closes (`dialogs/update_dialog.py`), the
installation shows its own progress, every step is written to `<logs>/update-<installer>.log` and a failure is
recorded in `<logs>/update-result.json`, which the next start reads and tells the person (`take_failure`); the old app
is started again.

The commands are built here and run by `launch`, detached from the app (on Windows outside its Job Object, which kills
the processes of the app when it ends). Standard library and the runtime modules only: no Qt.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from zapada.runtime import bundle, locations, model_downloads, updates
from zapada.runtime.model_downloads import ModelFile, ProgressCallback

logger = logging.getLogger(__name__)

APPIMAGE_VARIABLE = "APPIMAGE"
WINDOWS_EXECUTABLE = "Zapada Studio.exe"
# A file of the .deb and .rpm (packaging/linux/nfpm.yaml) in the install folder that holds the name of the package
# manager that owns the installation.
SYSTEM_PACKAGE_MARKER = "system-package"
UPDATES_FOLDER = "updates"
HASH_CHUNK_BYTES = 1 << 20
# CreateProcess flags: no window, a group of its own and out of the Job Object of the app (see
# processes.kill_children_with_app, which lets processes break away).
WINDOWS_BREAKAWAY_FLAG = 0x01000000
WINDOWS_DETACHED_FLAGS = 0x08000000 | 0x00000200 | WINDOWS_BREAKAWAY_FLAG

# Arguments: pid, what to start again, "1" to start it, log file.
LINUX_RELAUNCH_SCRIPT = (
    'exec >>"$4" 2>&1; echo "waiting for the app $1 to end"; while kill -0 "$1" 2>/dev/null; do sleep 0.3; done; '
    'if [ "$3" = 1 ]; then echo "starting $2"; exec "$2"; fi; exit 0')
# Arguments: pid, dmg, installed .app, log file, "1" to open it again, result file, version, window title and text. The
# installed app is replaced only after the new one was copied completely; a failure at any step leaves the old one in
# place (and opens it) and is written to the result file for the next start.
MACOS_APPLY_SCRIPT = """
exec >>"$4" 2>&1
echo "waiting for the app $1 to end"
while kill -0 "$1" 2>/dev/null; do sleep 0.3; done
notice_pid=
if command -v osascript >/dev/null 2>&1; then
  osascript -e 'on run argv' \\
    -e 'display dialog (item 2 of argv) with title (item 1 of argv) buttons {} giving up after 900' \\
    -e 'end run' "$8" "$9" >/dev/null 2>&1 &
  notice_pid=$!
fi
is_done=0
reason="the update could not be mounted"
mount_point=$(mktemp -d "${TMPDIR:-/tmp}/zapada-update.XXXXXX")
staged="$3.update"
echo "mounting $2"
if hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$mount_point" "$2"; then
  new_app=$(find "$mount_point" -maxdepth 1 -name '*.app' | head -n 1)
  rm -rf "$staged"
  reason="the new app could not be copied"
  echo "copying $new_app"
  if [ -n "$new_app" ] && ditto "$new_app" "$staged"; then
    rm -rf "$3.old"
    reason="the installed app could not be replaced"
    if mv "$3" "$3.old"; then
      if mv "$staged" "$3"; then rm -rf "$3.old"; is_done=1; else mv "$3.old" "$3"; fi
    fi
  fi
  rm -rf "$staged"
  hdiutil detach -quiet "$mount_point" || hdiutil detach -force -quiet "$mount_point"
fi
rm -f "$2"
rmdir "$mount_point" 2>/dev/null
[ -n "$notice_pid" ] && kill "$notice_pid" 2>/dev/null
if [ "$is_done" = 1 ]; then
  echo "installed"
  rm -f "$6"
else
  echo "failed: $reason"
  printf '{"status": "failed", "version": "%s", "reason": "%s", "log": "%s"}\n' "$7" "$reason" "$4" >"$6"
fi
[ "$5" = 1 ] && echo "opening $3" && open "$3"
exit 0
"""
# Run with `-EncodedCommand`, so no quoting of the script or of any path can go wrong, and with the values in the
# ZAPADA_UPDATE_* environment variables. msiexec shows its own progress bar (/passive) and asks nothing; 1618 means
# another installation is running, so it waits and tries again; 0 and 3010 (restart needed, not done: /norestart) are
# success.
WINDOWS_APPLY_SCRIPT = """
$log = $env:ZAPADA_UPDATE_LOG
function Write-Step($text) {
  Add-Content -LiteralPath $log -Value ((Get-Date -Format 's') + ' ' + $text) -Encoding UTF8 `
    -ErrorAction SilentlyContinue
}
function Save-Failure($code, $reason) {
  Write-Step ('failed: ' + $reason)
  $record = [ordered]@{ status = 'failed'; version = $env:ZAPADA_UPDATE_VERSION; exit_code = $code; reason = $reason;
                        log = $env:ZAPADA_UPDATE_INSTALLER_LOG }
  ConvertTo-Json -InputObject $record | Set-Content -LiteralPath $env:ZAPADA_UPDATE_RESULT -Encoding UTF8 `
    -ErrorAction SilentlyContinue
}
$executable = $env:ZAPADA_UPDATE_EXECUTABLE
Write-Step ('waiting for the app ' + $env:ZAPADA_UPDATE_PID + ' to end')
$app = Get-Process -Id ([int]$env:ZAPADA_UPDATE_PID) -ErrorAction SilentlyContinue
if ($app -and -not $app.WaitForExit(120000)) { Write-Step 'the app did not end in 120 seconds' }
$q = [char]34
$arguments = '/i ' + $q + $env:ZAPADA_UPDATE_PACKAGE + $q + ' /passive /norestart /L*v ' + $q +
  $env:ZAPADA_UPDATE_INSTALLER_LOG + $q
$code = -1
for ($attempt = 1; $attempt -le 12; $attempt++) {
  Write-Step ('msiexec ' + $arguments + ' (attempt ' + $attempt + ')')
  $process = Start-Process -FilePath msiexec -ArgumentList $arguments -Wait -PassThru -ErrorAction SilentlyContinue
  if ($null -eq $process) { $code = -1; Write-Step 'msiexec could not start'; break }
  $code = $process.ExitCode
  Write-Step ('msiexec exited with ' + $code)
  if ($code -ne 1618) { break }
  Start-Sleep -Seconds 10
}
$isInstalled = ($code -eq 0 -or $code -eq 3010)
if ($isInstalled) {
  Write-Step 'installed'
  Remove-Item -LiteralPath $env:ZAPADA_UPDATE_PACKAGE, $env:ZAPADA_UPDATE_RESULT -ErrorAction SilentlyContinue
} else {
  Save-Failure $code ('msiexec exit code ' + $code)
}
if ($env:ZAPADA_UPDATE_RELAUNCH -eq '1') {
  if (Test-Path -LiteralPath $executable) {
    Write-Step ('starting ' + $executable)
    Start-Process -FilePath $executable -WorkingDirectory (Split-Path -Parent $executable) -ErrorAction SilentlyContinue
  } else {
    Save-Failure $code ('the app was not found at ' + $executable)
  }
}
"""
RESULT_FILE = "update-result.json"
UPDATE_ENV_PREFIX = "ZAPADA_UPDATE_"


class UpdateError(RuntimeError):
    """An update that cannot be installed; the app logs it and stays in "Notify only" for it."""


@dataclass(frozen=True)
class InstallTarget:
    """What an update replaces: the AppImage file, the install folder's launcher (Windows) or the .app folder."""

    kind: str
    path: Path


@dataclass(frozen=True)
class UpdatePlan:
    """What to install and where it is written down: `log` holds every step, `installer_log` is what msiexec says and
    `result` is where a failure is recorded for the next start (they share the logs folder)."""

    target: InstallTarget
    package: Path
    log: Path
    version: str = "unknown"

    @property
    def installer_log(self) -> Path:
        return self.log.with_name(f"{self.log.stem}-installer.log")

    @property
    def result(self) -> Path:
        return self.log.with_name(RESULT_FILE)


@dataclass(frozen=True)
class UpdateFailure:
    """An update that did not install, as the last run recorded it."""

    version: str
    reason: str
    log: Path | None


def system_package_manager(environ: Mapping[str, str] | None = None) -> str | None:
    """The package manager ("apt" or "dnf") that installed this app from its .deb or .rpm, which is also the only
    thing that may replace it, or None for any other installation."""
    install = bundle.bundle_dir(os.environ if environ is None else environ)
    if install is None:
        return None
    try:
        manager = (install / SYSTEM_PACKAGE_MARKER).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.warning("Cannot read %s: %s", install / SYSTEM_PACKAGE_MARKER, error)
        return None
    return manager or None


def detect_target(environ: Mapping[str, str] | None = None, platform: str | None = None) -> InstallTarget | None:
    """Where this app is installed and can be replaced, or None: a checkout, a distribution package, an app that
    ZAPADA_NO_UPDATE_CHECK keeps still, or an installation the person cannot write to."""
    environ = os.environ if environ is None else environ
    install = bundle.bundle_dir(environ)
    if install is None or environ.get(updates.NO_UPDATE_CHECK_ENV) or system_package_manager(environ):
        return None
    system = bundle.platform_key(platform)
    if system == "linux":
        value = environ.get(APPIMAGE_VARIABLE)
        image = Path(value) if value else None
        if image is not None and image.is_file() and os.access(image.parent, os.W_OK):
            return InstallTarget("appimage", image)
    elif system == "win32":
        launcher = install / WINDOWS_EXECUTABLE
        if launcher.is_file():
            return InstallTarget("msi", launcher)
    elif system == "darwin":
        application = install.parent.parent
        if application.suffix == ".app" and os.access(application.parent, os.W_OK):
            return InstallTarget("dmg", application)
    return None


def package_name(update: updates.Update) -> str:
    """The file name of the installer in the update's address."""
    name = Path(unquote(urlparse(update.download_url).path)).name
    if not name or name in (".", ".."):
        raise UpdateError(f"no file name in {update.download_url}")
    return name


def updates_dir(environ: Mapping[str, str] | None = None) -> Path:
    return locations.resolve(locations.CACHE, environ) / UPDATES_FOLDER


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def verify_package(path: Path, update: updates.Update) -> None:
    """The installer is exactly what the signed `latest.json` describes: its size and its sha256."""
    if not path.is_file():
        raise UpdateError(f"{path} does not exist")
    if path.stat().st_size != update.size:
        raise UpdateError(f"{path.name} has {path.stat().st_size} bytes, the release says {update.size}")
    if file_sha256(path) != update.sha256:
        raise UpdateError(f"{path.name} does not match the sha256 of the release")


def download_update(update: updates.Update, on_bytes: ProgressCallback = lambda done, total: None,
                    directory: Path | None = None,
                    download: Callable[..., Path] = model_downloads.download_model_file) -> Path:
    """Downloads the installer of an authentic update to the updates folder and verifies it; other installers left
    there by earlier updates are deleted. Raises UpdateError for an update that must not be installed by the app."""
    if not update.is_authentic:
        raise UpdateError(f"the release description of {update.version} has no valid signature")
    if len(update.sha256) != 64 or update.size <= 0:
        raise UpdateError(f"the release description of {update.version} has no size and sha256 for its installer")
    directory = updates_dir() if directory is None else directory
    name = package_name(update)
    directory.mkdir(parents=True, exist_ok=True)
    for stale in directory.iterdir():
        if stale.is_file() and not stale.name.startswith(name):
            stale.unlink(missing_ok=True)
    path = download(ModelFile(name, update.sha256, update.size, (update.download_url,)), directory, on_bytes)
    verify_package(path, update)
    return path


def build_command(plan: UpdatePlan, pid: int, is_restart: bool, platform: str | None = None,
                  notice: tuple[str, str] = ("Zapada Studio", "Installing the update")) -> list[str] | None:
    """The command that runs after the app (process `pid`) ended, or None when nothing is left to do (Linux, when the
    app is only quitting: the file was already replaced). Values go as arguments of the script (Windows: as
    environment variables, see `build_environment`), never inside it, so no path needs quoting. `notice` is the title
    and text of the window macOS shows while it replaces the app."""
    flag = "1" if is_restart else "0"
    target, package, log = str(plan.target.path), str(plan.package), str(plan.log)
    system = bundle.platform_key(platform)
    if system == "linux":
        return ["sh", "-c", LINUX_RELAUNCH_SCRIPT, "zapada-update", str(pid), target, flag, log] if is_restart else None
    if system == "win32":
        encoded = base64.b64encode(WINDOWS_APPLY_SCRIPT.encode("utf-16-le")).decode("ascii")
        return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                "-EncodedCommand", encoded]
    if system == "darwin":
        return ["sh", "-c", MACOS_APPLY_SCRIPT, "zapada-update", str(pid), package, target, log, flag,
                str(plan.result), plan.version, *notice]
    raise UpdateError(f"no way to update on {system}")


def build_environment(plan: UpdatePlan, pid: int, is_restart: bool,
                      environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment of the Windows script: its values, which it reads instead of taking arguments (a command line
    through PowerShell loses the quotes around paths with spaces, as in "Zapada Studio")."""
    values = {"PID": str(pid), "PACKAGE": str(plan.package), "LOG": str(plan.log),
              "INSTALLER_LOG": str(plan.installer_log), "RESULT": str(plan.result),
              "EXECUTABLE": str(plan.target.path), "VERSION": plan.version, "RELAUNCH": "1" if is_restart else "0"}
    return {**(os.environ if environ is None else environ),
            **{UPDATE_ENV_PREFIX + name: value for name, value in values.items()}}


def append_log(path: Path, text: str) -> None:
    """One line of the update's log, with the time. A log that cannot be written does not stop the update."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {text}\n")
    except OSError as error:
        logger.warning("The update log %s cannot be written: %s", path, error)


def record_failure(plan: UpdatePlan, reason: str) -> None:
    """Writes down that the update did not install, for the next start to tell."""
    append_log(plan.log, f"failed: {reason}")
    record = {"status": "failed", "version": plan.version, "reason": reason, "log": str(plan.log)}
    try:
        plan.result.parent.mkdir(parents=True, exist_ok=True)
        plan.result.write_text(json.dumps(record), encoding="utf-8")
    except OSError as error:
        logger.error("The result of the update cannot be written to %s: %s", plan.result, error)


def take_failure(directory: Path | None = None) -> UpdateFailure | None:
    """The failure the last update left (the script reports it in `update-result.json`), which is deleted so it is told
    once; None when the last update went well."""
    path = (locations.logs_dir() if directory is None else directory) / RESULT_FILE
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        logger.warning("The result of the last update (%s) cannot be read: %s", path, error)
        path.unlink(missing_ok=True)
        return None
    path.unlink(missing_ok=True)
    if not isinstance(record, dict) or record.get("status") != "failed":
        return None
    log = record.get("log")
    return UpdateFailure(str(record.get("version", "")), str(record.get("reason", "")), Path(log) if log else None)


def replace_appimage(package: Path, target: Path) -> None:
    """Puts the new AppImage in place of the running one with a rename, which is atomic: the copy is made next to it
    (the same file system) and the running app keeps the old file open until it ends."""
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".new", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as destination, package.open("rb") as source:
            shutil.copyfileobj(source, destination, HASH_CHUNK_BYTES)
        os.chmod(temporary, 0o755)
        os.replace(temporary, target)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise
    package.unlink(missing_ok=True)


def launch(plan: UpdatePlan, is_restart: bool, platform: str | None = None,
           spawn: Callable[..., object] = subprocess.Popen,
           notice: tuple[str, str] = ("Zapada Studio", "Installing the update")) -> None:
    """Applies the update as the app quits: on Linux replaces the file now, then starts the command that waits for the
    app to end (detached, so it outlives it). Every step goes to the update's log; a step that fails is recorded for
    the next start."""
    system = bundle.platform_key(platform)
    append_log(plan.log, f"update to {plan.version} on {system}, restart {is_restart}, installer {plan.package}")
    try:
        if system == "linux":
            replace_appimage(plan.package, plan.target.path)
            append_log(plan.log, f"replaced {plan.target.path}")
        command = build_command(plan, os.getpid(), is_restart, system, notice)
        if command is None:
            return
        options: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                         "close_fds": True}
        if system == "win32":
            options["env"] = build_environment(plan, os.getpid(), is_restart)
            spawn_windows(command, options, spawn, plan)
        else:
            options["start_new_session"] = True
            spawn(command, **options)
    except (OSError, UpdateError) as error:
        record_failure(plan, str(error))
        raise
    logger.info("Applying the update with %s", command[0])
    append_log(plan.log, f"started {command[0]}, the app can quit")


def spawn_windows(command: list[str], options: dict, spawn: Callable[..., object], plan: UpdatePlan) -> None:
    """Starts the script outside the Job Object of the app. When the job does not allow to break away (the app was
    started inside another job), it starts without that flag instead of not starting at all."""
    try:
        spawn(command, creationflags=WINDOWS_DETACHED_FLAGS, **options)
    except OSError as error:
        append_log(plan.log, f"cannot break away from the job of the app ({error}), starting inside it")
        spawn(command, creationflags=WINDOWS_DETACHED_FLAGS & ~WINDOWS_BREAKAWAY_FLAG, **options)


def plan_for(target: InstallTarget, package: Path, version: str = "unknown",
             logs: Path | None = None) -> UpdatePlan:
    """The plan for a downloaded installer; its log is `<logs>/update-<installer name>.log`."""
    directory = locations.logs_dir() if logs is None else logs
    return UpdatePlan(target, package, directory / f"update-{package.stem}.log", version)
