"""Installing an update by itself: where the app is installed, the download checked against the signed description and
the command each system runs after the app quits (built, never run)."""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from zapada.runtime import update_install, updates
from zapada.runtime.update_install import InstallTarget, UpdateError, UpdatePlan

CONTENT = b"installer bytes" * 100
URL = "https://example.invalid/releases/download/v1.2.0/Zapada-Studio-1.2.0-x86_64.AppImage"


def make_update(content: bytes = CONTENT, **changes) -> updates.Update:
    fields = {"version": "1.2.0", "page": "https://example.invalid/page", "download_url": URL, "size": len(content),
              "sha256": hashlib.sha256(content).hexdigest(), "is_authentic": True}
    return updates.Update(**{**fields, **changes})


def fake_download(content: bytes = CONTENT):
    def download(model_file, directory, on_bytes):
        path = directory / model_file.name
        path.write_bytes(content)
        return path
    return download


def test_a_linux_appimage_a_windows_msi_and_a_mac_app_are_installations_that_update(tmp_path):
    image = tmp_path / "Zapada-Studio-x86_64.AppImage"
    image.write_bytes(b"x")
    launcher_folder = tmp_path / "win"
    launcher_folder.mkdir()
    (launcher_folder / update_install.WINDOWS_EXECUTABLE).write_bytes(b"x")
    application = tmp_path / "Zapada Studio.app"
    resources = application / "Contents" / "Resources"
    resources.mkdir(parents=True)
    linux = {"ZAPADA_BUNDLE_DIR": str(tmp_path / "squashfs"), "APPIMAGE": str(image)}
    assert update_install.detect_target(linux, "linux") == InstallTarget("appimage", image)
    assert update_install.detect_target({"ZAPADA_BUNDLE_DIR": str(launcher_folder)}, "win32") == InstallTarget(
        "msi", launcher_folder / update_install.WINDOWS_EXECUTABLE)
    assert update_install.detect_target({"ZAPADA_BUNDLE_DIR": str(resources)}, "darwin") == InstallTarget(
        "dmg", application)


def test_a_checkout_a_distribution_package_or_a_disabled_check_stay_in_notify_mode(tmp_path):
    image = tmp_path / "z.AppImage"
    image.write_bytes(b"x")
    bundled = {"ZAPADA_BUNDLE_DIR": str(tmp_path), "APPIMAGE": str(image)}
    assert update_install.detect_target({"APPIMAGE": str(image)}, "linux") is None
    assert update_install.detect_target({"ZAPADA_BUNDLE_DIR": str(tmp_path)}, "linux") is None
    assert update_install.detect_target({**bundled, "APPIMAGE": str(tmp_path / "missing.AppImage")}, "linux") is None
    assert update_install.detect_target({**bundled, updates.NO_UPDATE_CHECK_ENV: "1"}, "linux") is None
    assert update_install.detect_target({"ZAPADA_BUNDLE_DIR": str(tmp_path)}, "win32") is None
    assert update_install.detect_target({"ZAPADA_BUNDLE_DIR": str(tmp_path)}, "darwin") is None


def test_a_deb_or_rpm_install_is_known_by_its_marker_and_is_never_replaced_by_the_app(tmp_path):
    image = tmp_path / "z.AppImage"
    image.write_bytes(b"x")
    environment = {"ZAPADA_BUNDLE_DIR": str(tmp_path), "APPIMAGE": str(image)}
    assert update_install.system_package_manager(environment) is None
    assert update_install.detect_target(environment, "linux") == InstallTarget("appimage", image)
    (tmp_path / update_install.SYSTEM_PACKAGE_MARKER).write_text("dnf\n", encoding="utf-8")
    assert update_install.system_package_manager(environment) == "dnf"
    assert update_install.detect_target(environment, "linux") is None
    assert update_install.system_package_manager({}) is None


def test_the_installer_is_downloaded_next_to_old_leftovers_which_are_deleted(tmp_path):
    (tmp_path / "Zapada-Studio-1.1.0-x86_64.AppImage").write_bytes(b"old")
    path = update_install.download_update(make_update(), directory=tmp_path, download=fake_download())
    assert path == tmp_path / "Zapada-Studio-1.2.0-x86_64.AppImage" and path.read_bytes() == CONTENT
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


@pytest.mark.parametrize("changes, reason", [
    ({"is_authentic": False}, "signature"), ({"sha256": ""}, "sha256"), ({"size": 0}, "sha256")])
def test_an_update_without_signature_hash_or_size_is_never_downloaded(tmp_path, changes, reason):
    calls = []
    with pytest.raises(UpdateError, match=reason):
        update_install.download_update(make_update(**changes), directory=tmp_path,
                                       download=lambda *arguments: calls.append(arguments))
    assert calls == []


def test_a_download_of_the_wrong_size_or_hash_is_refused(tmp_path):
    with pytest.raises(UpdateError, match="bytes"):
        update_install.download_update(make_update(), directory=tmp_path, download=fake_download(CONTENT + b"x"))
    other = b"y" * len(CONTENT)
    with pytest.raises(UpdateError, match="sha256"):
        update_install.download_update(make_update(), directory=tmp_path, download=fake_download(other))


def test_verifying_a_missing_file_fails(tmp_path):
    with pytest.raises(UpdateError, match="does not exist"):
        update_install.verify_package(tmp_path / "gone", make_update())


def test_the_package_name_is_the_last_part_of_the_address():
    assert update_install.package_name(make_update()) == "Zapada-Studio-1.2.0-x86_64.AppImage"
    with pytest.raises(UpdateError):
        update_install.package_name(make_update(download_url="https://example.invalid/"))


def plan(tmp_path: Path, kind: str, target: Path) -> UpdatePlan:
    package = tmp_path / "Zapada Studio 1.2.0.msi"
    return update_install.plan_for(InstallTarget(kind, target), package, "1.2.0", tmp_path / "logs")


def decoded_windows_script(command: list[str]) -> str:
    return base64.b64decode(command[command.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_windows_runs_a_script_that_waits_installs_with_a_progress_bar_and_starts_the_app_again(tmp_path):
    target = Path("C:/Users/a b/AppData/Local/Programs/Zapada Studio/Zapada Studio.exe")
    command = update_install.build_command(plan(tmp_path, "msi", target), 4242, True, "win32")
    assert command[:7] == ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle",
                           "Hidden"]
    assert len(command) == 9 and "4242" not in command and "Zapada Studio" not in " ".join(command)
    script = decoded_windows_script(command)
    assert script == update_install.WINDOWS_APPLY_SCRIPT
    # msiexec's command line: only the values are quoted, with the progress bar and without questions or a restart.
    assert "' /passive /norestart /L*v '" in script and "/qn" not in script
    assert "$q + $env:ZAPADA_UPDATE_PACKAGE + $q" in script
    assert "WaitForExit" in script and "Start-Process -FilePath msiexec" in script and "1618" in script
    assert "3010" in script and "Start-Process -FilePath $executable -WorkingDirectory" in script


def test_windows_passes_every_path_in_the_environment_so_spaces_need_no_quoting(tmp_path):
    target = Path("C:/Users/a b/AppData/Local/Programs/Zapada Studio/Zapada Studio.exe")
    update_plan = plan(tmp_path, "msi", target)
    environment = update_install.build_environment(update_plan, 4242, True, {"PATH": "x"})
    assert environment["PATH"] == "x"
    assert environment["ZAPADA_UPDATE_PID"] == "4242" and environment["ZAPADA_UPDATE_RELAUNCH"] == "1"
    assert environment["ZAPADA_UPDATE_PACKAGE"] == str(tmp_path / "Zapada Studio 1.2.0.msi")
    assert environment["ZAPADA_UPDATE_EXECUTABLE"] == str(target) and environment["ZAPADA_UPDATE_VERSION"] == "1.2.0"
    assert environment["ZAPADA_UPDATE_LOG"] == str(tmp_path / "logs" / "update-Zapada Studio 1.2.0.log")
    assert environment["ZAPADA_UPDATE_INSTALLER_LOG"].endswith("update-Zapada Studio 1.2.0-installer.log")
    assert environment["ZAPADA_UPDATE_RESULT"] == str(tmp_path / "logs" / update_install.RESULT_FILE)
    quitting = update_install.build_environment(update_plan, 7, False, {})
    assert quitting["ZAPADA_UPDATE_RELAUNCH"] == "0"


def test_macos_mounts_the_dmg_read_only_copies_with_ditto_swaps_and_opens(tmp_path):
    application = Path("/Applications/Zapada Studio.app")
    command = update_install.build_command(plan(tmp_path, "dmg", application), 99, True, "darwin")
    script = command[2]
    assert command[:2] == ["sh", "-c"] and command[3:] == [
        "zapada-update", "99", str(tmp_path / "Zapada Studio 1.2.0.msi"), str(application),
        str(tmp_path / "logs" / "update-Zapada Studio 1.2.0.log"), "1", str(tmp_path / "logs" / "update-result.json"),
        "1.2.0", "Zapada Studio", "Installing the update"]
    for step in ("kill -0", "hdiutil attach -readonly", 'ditto "$new_app" "$staged"', 'mv "$3" "$3.old"',
                 'mv "$staged" "$3"', "hdiutil detach", 'open "$3"', "osascript", "display dialog",
                 '"status": "failed"'):
        assert step in script
    assert script.index("ditto") < script.index('mv "$3" "$3.old"') < script.index("hdiutil detach")


def test_linux_only_starts_the_app_again_when_restarting(tmp_path):
    image = Path("/home/a b/Applications/Zapada-Studio-x86_64.AppImage")
    command = update_install.build_command(plan(tmp_path, "appimage", image), 5, True, "linux")
    assert command[:2] == ["sh", "-c"] and command[3:] == [
        "zapada-update", "5", str(image), "1", str(tmp_path / "logs" / "update-Zapada Studio 1.2.0.log")]
    assert "exec" in command[2]
    assert update_install.build_command(plan(tmp_path, "appimage", image), 5, False, "linux") is None


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
@pytest.mark.parametrize("script", [update_install.LINUX_RELAUNCH_SCRIPT, update_install.MACOS_APPLY_SCRIPT])
def test_the_shell_scripts_are_valid_shell(script):
    assert subprocess.run(["sh", "-n", "-c", script], check=False).returncode == 0


def test_the_appimage_is_replaced_atomically_keeping_it_executable(tmp_path):
    target = tmp_path / "Zapada-Studio-x86_64.AppImage"
    target.write_bytes(b"old")
    package = tmp_path / "new.AppImage"
    package.write_bytes(b"new version")
    update_install.replace_appimage(package, target)
    assert target.read_bytes() == b"new version"
    if sys.platform != "win32":
        assert target.stat().st_mode & 0o111
    assert not package.exists() and [entry.name for entry in tmp_path.iterdir()] == [target.name]


def test_launching_on_linux_replaces_the_file_and_spawns_the_detached_relaunch(tmp_path):
    target = tmp_path / "Zapada-Studio-x86_64.AppImage"
    target.write_bytes(b"old")
    package = tmp_path / "new.AppImage"
    package.write_bytes(b"new")
    spawned = []
    update_install.launch(UpdatePlan(InstallTarget("appimage", target), package, tmp_path / "u.log"), True, "linux",
                          lambda command, **options: spawned.append((command, options)))
    assert target.read_bytes() == b"new"
    (command, options), = spawned
    assert command[0] == "sh" and options["start_new_session"] is True


def test_launching_on_windows_detaches_from_the_job_of_the_app(tmp_path):
    spawned = []
    update_install.launch(plan(tmp_path, "msi", Path("Zapada Studio.exe")), True, "win32",
                          lambda command, **options: spawned.append((command, options)))
    (command, options), = spawned
    assert command[0] == "powershell" and options["creationflags"] & 0x01000000 and "start_new_session" not in options
    assert options["env"]["ZAPADA_UPDATE_RELAUNCH"] == "1"
    log = (tmp_path / "logs" / "update-Zapada Studio 1.2.0.log").read_text(encoding="utf-8")
    assert "update to 1.2.0 on win32" in log and "started powershell" in log


def test_windows_starts_inside_the_job_when_the_job_does_not_let_the_script_break_away(tmp_path):
    calls = []

    def spawn(command, **options):
        calls.append(options["creationflags"])
        if len(calls) == 1:
            raise PermissionError("access denied")

    update_install.launch(plan(tmp_path, "msi", Path("Zapada Studio.exe")), True, "win32", spawn)
    assert calls[0] & 0x01000000 and not calls[1] & 0x01000000 and calls[1] & 0x08000000


def test_a_script_that_cannot_start_is_recorded_for_the_next_start(tmp_path):
    def spawn(command, **options):
        raise PermissionError("access denied")

    update_plan = plan(tmp_path, "msi", Path("Zapada Studio.exe"))
    with pytest.raises(PermissionError):
        update_install.launch(update_plan, True, "win32", spawn)
    failure = update_install.take_failure(tmp_path / "logs")
    assert failure is not None and failure.version == "1.2.0" and "access denied" in failure.reason
    assert failure.log == update_plan.log
    assert update_install.take_failure(tmp_path / "logs") is None


def test_the_failure_a_script_wrote_is_read_once_and_a_broken_file_is_dropped(tmp_path):
    result = tmp_path / update_install.RESULT_FILE
    assert update_install.take_failure(tmp_path) is None
    record = {"status": "failed", "version": "2.0.0", "exit_code": 1603, "reason": "msiexec exit code 1603",
              "log": "C:\\logs\\x.log"}
    result.write_text("\ufeff" + json.dumps(record), encoding="utf-8")
    failure = update_install.take_failure(tmp_path)
    assert failure is not None and failure.reason == "msiexec exit code 1603" and failure.version == "2.0.0"
    assert not result.exists()
    result.write_text("not json", encoding="utf-8")
    assert update_install.take_failure(tmp_path) is None and not result.exists()


def test_quitting_on_linux_replaces_the_file_and_spawns_nothing(tmp_path):
    target = tmp_path / "z.AppImage"
    target.write_bytes(b"old")
    package = tmp_path / "new.AppImage"
    package.write_bytes(b"new")
    spawned = []
    update_install.launch(UpdatePlan(InstallTarget("appimage", target), package, tmp_path / "u.log"), False, "linux",
                          lambda *arguments, **options: spawned.append(arguments))
    assert target.read_bytes() == b"new" and spawned == []
