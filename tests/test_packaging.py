"""The packaging inputs: every pinned download names its sha256, size, license and systems, the self-test command
runs from a checkout, and the engine manifest builder accepts the wheels CPython 3.12 loads."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from zapada import project

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def load_script(name: str):
    specification = importlib.util.spec_from_file_location(name.replace("-", "_"), REPOSITORY_DIR / "scripts" / name)
    module = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = module
    specification.loader.exec_module(module)
    return module


def test_every_pinned_source_has_a_hash_a_size_a_license_and_its_systems():
    entries = json.loads((REPOSITORY_DIR / "packaging" / "sources.json").read_text(encoding="utf-8"))["files"]
    names = [entry["name"] for entry in entries]
    assert len(names) == len(set(names))
    for entry in entries:
        assert SHA256.match(entry["sha256"]), entry["name"]
        assert entry["size"] > 0 and entry["url"].startswith("https://") and entry["license"]
        assert set(entry["platforms"]) <= {"linux", "win32", "darwin"} and entry["platforms"]


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_each_system_gets_its_python_uv_and_soundfont(platform):
    fetch_sources = load_script("fetch-sources.py")
    build_bundle = load_script("build-bundle.py")
    names = {source.name for source in fetch_sources.load_sources(platform)}
    assert set(build_bundle.ARCHIVES[platform]) <= names
    assert {"MuseScore_General.sf3", "MuseScore_General_License.md"} <= names


@pytest.mark.parametrize(("interpreter", "abi", "loads"), [
    ("cp312", "cp312", True), ("py3", "none", True), ("cp39", "abi3", True), ("cp312", "abi3", True),
    ("cp313", "abi3", False), ("cp311", "cp311", False), ("cp313", "cp313", False),
])
def test_the_manifests_take_the_wheels_python_3_12_loads(interpreter, abi, loads):
    assert load_script("build-engine-manifests.py").runs_on_python(interpreter, abi) is loads


def test_windows_gets_a_rocm_manifest_whose_family_wheels_carry_their_gfx():
    manifests = load_script("build-engine-manifests.py")
    assert "rocm" in manifests.PLATFORM_VARIANTS["win32"]
    index = "https://stable.repo.amd.com/rocm/whl-next"

    def package(name: str, filename: str) -> dict:
        return {"name": name, "version": "1.0", "marker": "sys_platform == 'win32'",
                "wheels": [{"url": f"{index}/{name}/{filename}", "hashes": {"sha256": "0" * 64}, "size": 1}]}

    engine_lock = {"packages": [
        package("torch", "torch-2.14.0%2Brocm10.2.0-cp312-cp312-win_amd64.whl"),
        package("amd-torch-device-gfx1100", "amd_torch_device_gfx1100-2.14.0%2Brocm10.2.0-cp312-cp312-win_amd64.whl"),
        package("amd-torch-device-gfx12-0", "amd_torch_device_gfx12_0-2.14.0%2Brocm10.2.0-cp312-cp312-win_amd64.whl"),
        package("amd-torchvision-device-gfx1201", "amd_torchvision_device_gfx1201-0.29.0-cp312-cp312-win_amd64.whl"),
        package("rocm-sdk-device-gfx1151", "rocm_sdk_device_gfx1151-10.2.0-py3-none-win_amd64.whl"),
        package("rocm-sdk-core", "rocm_sdk_core-10.2.0-py3-none-win_amd64.whl"),
        package("rocm-sdk-device-gfx1100", "rocm_sdk_device_gfx1100-10.2.0-py3-none-linux_x86_64.whl"),
    ]}
    engine_lock["packages"][-1]["marker"] = "sys_platform == 'linux'"
    wheels = manifests.engine_wheels(engine_lock, {"packages": []}, "win32", None, "", False)
    assert {wheel.name: wheel.gfx for wheel in wheels} == {
        "amd-torch-device-gfx1100": "gfx1100", "amd-torch-device-gfx12-0": "gfx12-0",
        "amd-torchvision-device-gfx1201": "gfx1201", "rocm-sdk-core": "", "rocm-sdk-device-gfx1151": "gfx1151",
        "torch": ""}


def test_the_self_test_runs_its_checks_and_counts_the_failures(capsys):
    from zapada.app import self_test

    def broken() -> str:
        raise FileNotFoundError("not found")

    assert self_test.run_checks({"good": lambda: "fine", "bad": broken}) == 1
    output = capsys.readouterr().out
    assert "ok   good: fine" in output and "FAIL bad: FileNotFoundError: not found" in output


def test_an_installed_app_rejects_a_library_from_outside_it(tmp_path, monkeypatch):
    from zapada.app import self_test

    monkeypatch.setenv("ZAPADA_BUNDLE_DIR", str(tmp_path))
    assert self_test.inside_bundle(tmp_path / "lib" / "libmpv.so.2") == str(tmp_path / "lib" / "libmpv.so.2")
    with pytest.raises(RuntimeError, match="outside the installation"):
        self_test.inside_bundle("/usr/lib/libmpv.so.2")


def make_release_checkout(root: Path, version: str, changelog_version: str) -> Path:
    (root / "pyproject.toml").write_text(f'[project]\nname = "zapada-studio"\nversion = "{version}"\n')
    (root / "CHANGELOG.md").write_text(f"# Changelog\n\n## [Unreleased]\n\n## [{changelog_version}]\n\nFirst.\n")
    return root


def test_this_checkout_releases_its_own_version():
    from zapada import project
    version = project.read_pyproject_field("version")
    assert project.find_release_mismatches(f"v{version}") == []


def test_a_changelog_heading_with_a_date_counts_as_the_section_of_its_version(tmp_path):
    from zapada import project
    root = make_release_checkout(tmp_path, "1.0.0", "1.0.0")
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n\nFirst.\n")
    assert project.find_release_mismatches("v1.0.0", root) == []


@pytest.mark.parametrize(("version", "changelog_version", "tag", "expected"), [
    ("1.0.0", "1.0.0", "v1.0.0", 0),
    ("1.4.0", "1.0.0", "v1.0.0", 2),
    ("1.0.0", "0.9.0", "v1.0.0", 1),
    ("1.0.0", "1.0.0", "v1.0.1", 1),
])
def test_a_release_needs_the_tag_pyproject_and_changelog_to_agree(tmp_path, version, changelog_version, tag,
                                                                    expected):
    from zapada import project
    root = make_release_checkout(tmp_path, version, changelog_version)
    assert len(project.find_release_mismatches(tag, root)) == expected


def test_the_installer_builds_stop_on_a_tag_that_is_not_the_version(monkeypatch, capsys):
    check = load_script("check-release-version.py")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v0.0.1")
    assert check.main() == 1
    assert "v0.0.1" in capsys.readouterr().err
    monkeypatch.setenv("GITHUB_REF_TYPE", "branch")
    assert check.main() == 0
    assert capsys.readouterr().out.strip() == project.read_pyproject_field("version")


def test_latest_json_is_not_written_for_a_tag_that_is_not_the_version(monkeypatch, tmp_path):
    write_latest = load_script("write-latest-json.py")
    output = tmp_path / "latest.json"
    monkeypatch.setattr(sys, "argv", ["write-latest-json.py", str(output), "--version", "v0.0.1"])
    assert write_latest.main() == 1 and not output.exists()


def test_the_self_test_unpacks_a_synthetic_deb_and_compiles_the_engine_scripts():
    from zapada.app import self_test

    assert self_test.check_unpack_deb() == "ar and zstd"
    assert self_test.check_engine_scripts().endswith("scripts")


def test_the_self_test_imports_the_modules_of_every_step():
    from zapada.app import self_test

    names = self_test.step_module_names()
    assert "zapada.works.fetch" in names and "zapada.app.self_test" in names
    assert self_test.check_step_modules() == f"{len(names)} modules"


def test_the_self_test_has_a_check_for_every_external_program():
    from zapada.app import self_test

    assert {"ffmpeg", "ffprobe", "libmpv", "stretch", "sfizz", "sfizz_render", "fluidsynth", "uv", "deno",
            "yt-dlp-js-runtime", "unpack-deb"} <= set(self_test.CHECKS)


def test_the_self_test_sees_the_javascript_runtime_yt_dlp_is_given(monkeypatch, tmp_path):
    from zapada.app import self_test

    node = shutil.which("node")
    if node is None:
        pytest.skip("no Node.js on this machine")
    monkeypatch.delenv("ZAPADA_BUNDLE_DIR", raising=False)
    monkeypatch.setattr(self_test.media_download, "find_js_runtime", lambda: f"node:{node}")
    assert self_test.check_yt_dlp_runtime().startswith("node-")


@pytest.mark.parametrize(("reported", "is_accepted"), [
    ("deno-2.9.8, node-24.23.0", True),
    ("node-24.23.0, deno-2.9.8", True),
    ("deno-2.9.8", False),
    ("node-1.0.0 (unsupported)", False),
])
def test_the_self_test_accepts_the_given_runtime_among_those_yt_dlp_reports(monkeypatch, reported, is_accepted):
    import subprocess

    from zapada.app import self_test

    monkeypatch.delenv("ZAPADA_BUNDLE_DIR", raising=False)
    monkeypatch.setattr(self_test.media_download, "find_js_runtime", lambda: "node:/usr/bin/node")
    monkeypatch.setattr(self_test.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args, 0, stdout="", stderr=f"[debug] JS runtimes: {reported}"))
    if is_accepted:
        assert self_test.check_yt_dlp_runtime().startswith("node-")
    else:
        with pytest.raises(RuntimeError, match="yt-dlp was given"):
            self_test.check_yt_dlp_runtime()


def test_the_self_test_unpacks_the_installer_it_is_given(tmp_path, monkeypatch):
    from zapada.app import self_test

    installer = tmp_path / "Zapada-Studio-test-x64.msi"
    installer.write_bytes(b"sample")
    calls = []

    def fake_unpack(package, destination):
        calls.append(package.name)
        (destination / "nested").mkdir()
        (destination / "nested" / "Zapada Studio.exe").write_bytes(b"")

    monkeypatch.setitem(self_test.UNPACKERS, ".msi", (fake_unpack, "Zapada Studio.exe"))
    assert self_test.check_unpack_sample(installer).startswith("Zapada-Studio-test-x64.msi unpacked")
    assert calls == [installer.name]
    monkeypatch.setitem(self_test.UNPACKERS, ".msi", (lambda package, destination: None, "Zapada Studio.exe"))
    with pytest.raises(FileNotFoundError):
        self_test.check_unpack_sample(installer)


def write_tree(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def make_windows_python(root: Path) -> tuple[Path, Path]:
    """A Windows-shaped Python home: the standard library under Lib, the packages under Lib/site-packages."""
    write_tree(root, {
        "Lib/os.py": "NAME = 'os'\n",
        "Lib/colors/__init__.py": "NAME = 'colors'\n",
        "Lib/colors/__pycache__/__init__.cpython-312.pyc": "old",
        "Lib/lib-dynload/native.so": "binary",
        "Lib/site-packages/zapada-app.pth": "../../../app/src\n",
        "Lib/site-packages/purepkg/__init__.py": "from purepkg.inner import VALUE\n",
        "Lib/site-packages/purepkg/inner.py": "VALUE = 7\n",
        "Lib/site-packages/purepkg/tests/test_inner.py": "def test(): pass\n",
        "Lib/site-packages/purepkg-1.0.dist-info/METADATA": "Name: purepkg\n",
        "Lib/site-packages/withdata/__init__.py": "",
        "Lib/site-packages/withdata/table.json": "{}",
        "Lib/site-packages/numba/__init__.py": "",
        "Lib/site-packages/yt_dlp/__init__.py": "",
        "Lib/site-packages/yt_dlp/solver.js": "1;",
        "Lib/site-packages/pip/__init__.py": "",
        "Lib/site-packages/PySide6/QtCore.pyd": "x",
        "Lib/site-packages/PySide6/QtCore.pyi": "x",
        "Lib/site-packages/PySide6/QtQuick.pyd": "x",
        "Lib/site-packages/PySide6/Qt6Quick.dll": "x",
        "Lib/site-packages/PySide6/Qt6Core.dll": "x",
        "Lib/site-packages/PySide6/qml/Qt/Item.qml": "x",
        "Lib/site-packages/PySide6/plugins/platforms/qwindows.dll": "x",
        "Lib/site-packages/PySide6/plugins/designer/PySidePlugin.dll": "x",
        "Lib/site-packages/PySide6/translations/qtbase_es.qm": "x",
        "Lib/site-packages/PySide6/translations/assistant_es.qm": "x",
        "Lib/site-packages/numpy/_core/lib/npymath.lib": "x",
        "Lib/site-packages/verovio/data/Bravura/a.xml": "x",
        "Lib/site-packages/verovio/data/Leipzig/a.xml": "x",
        "Lib/site-packages/verovio/data/Petaluma/a.xml": "x",
        "Lib/site-packages/verovio/data/Petaluma.xml": "x",
        "tcl/tcl8.6/init.tcl": "x",
        "DLLs/_tkinter.pyd": "x",
    })
    return root / "Lib", root / "Lib" / "site-packages"


def test_the_windows_bundle_drops_what_the_app_never_runs(tmp_path):
    build_bundle = load_script("build-bundle.py")
    python_home = tmp_path / "python"
    _, site_packages = make_windows_python(python_home)
    build_bundle.prune_windows(python_home, site_packages)
    remaining = {path.relative_to(python_home).as_posix() for path in python_home.rglob("*") if path.is_file()}
    assert not [name for name in remaining if name.startswith(("tcl/", "DLLs/_tkinter"))]
    assert not [name for name in remaining if "/pip/" in name or "/tests/" in name or name.endswith((".pyi", ".lib"))]
    qt = "Lib/site-packages/PySide6/"
    assert {qt + "QtCore.pyd", qt + "Qt6Core.dll", qt + "plugins/platforms/qwindows.dll",
            qt + "translations/qtbase_es.qm"} <= remaining
    assert not [name for name in remaining if "Quick" in name or "/qml/" in name or "designer" in name
                or "assistant" in name]
    data = "Lib/site-packages/verovio/data/"
    assert {data + "Bravura/a.xml", data + "Leipzig/a.xml"} <= remaining
    assert not [name for name in remaining if "Petaluma" in name]
    assert "Lib/site-packages/purepkg-1.0.dist-info/METADATA" in remaining


def test_the_standard_library_and_the_pure_packages_go_into_archives_python_imports(tmp_path):
    build_bundle = load_script("build-bundle.py")
    python_home = tmp_path / "python"
    standard_library, site_packages = make_windows_python(python_home)
    build_bundle.zip_modules(standard_library, site_packages, python_home)
    with zipfile.ZipFile(python_home / "python312.zip") as archive:
        assert {"colors/__init__.py", "colors/__init__.pyc"} <= set(archive.namelist())
    with zipfile.ZipFile(site_packages / "zapada-packages.zip") as archive:
        names = set(archive.namelist())
    assert {"purepkg/inner.py", "purepkg/inner.pyc", "yt_dlp/solver.js"} <= names
    # Loose: the file that marks the standard library, the packages with data or extension files or on the deny
    # list, the dist-info (importlib.metadata) and the native modules.
    assert (standard_library / "os.py").is_file() and (standard_library / "lib-dynload" / "native.so").is_file()
    assert (site_packages / "withdata" / "table.json").is_file() and (site_packages / "numba").is_dir()
    assert (site_packages / "purepkg-1.0.dist-info" / "METADATA").is_file()
    assert not (site_packages / "purepkg").exists() and not (standard_library / "colors").exists()
    assert (site_packages / "zapada-app.pth").read_text(encoding="utf-8") == "../../../app/src\nzapada-packages.zip\n"
    program = ("import sys; sys.path[:0] = sys.argv[1:]; import colors, purepkg, yt_dlp; "
               "print(colors.NAME, purepkg.VALUE, purepkg.__loader__.__class__.__name__)")
    result = subprocess.run([sys.executable, "-I", "-c", program, str(python_home / "python312.zip"),
                             str(site_packages / "zapada-packages.zip")], capture_output=True, text=True, check=True)
    assert result.stdout.split() == ["colors", "7", "zipimporter"]


def test_the_windows_files_fragment_has_one_component_per_folder_with_stable_ids(tmp_path):
    from xml.etree import ElementTree

    generate = load_script("generate-windows-files.py")
    app = tmp_path / "app"
    for name in ("Zapada Studio.exe", "python/python.exe", "python/a.dll", "python/Lib/x.py", "python/Lib/y.py",
                 "python-extra/z.txt", "python/Lib/sub/deep.txt"):
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_text("x")
    (app / "empty").mkdir()
    fragment = generate.build_fragment(app)
    assert generate.build_fragment(app) == fragment
    namespace = {"w": "http://wixtoolset.org/schemas/v4/wxs"}
    root = ElementTree.fromstring(fragment)
    components = root.findall(".//w:Component", namespace)
    assert len(components) == 5
    assert len(root.findall(".//w:File", namespace)) == 7
    for component in components:
        assert len(component.findall("w:File[@KeyPath='yes']", namespace)) == 1
    directories = [element.get("Id") for element in root.findall(".//w:Directory", namespace)]
    assert len(directories) == len(set(directories)) == 4
    assert {element.get("Name") for element in root.findall(".//w:Directory", namespace)} == {
        "python", "python-extra", "Lib", "sub"}
    assert len({component.get("Guid") for component in components}) == 5


def test_the_msi_repairs_the_installer_folder_of_the_profile_before_installing_and_ignores_a_failure():
    from xml.etree import ElementTree

    namespace = {"w": "http://wixtoolset.org/schemas/v4/wxs"}
    root = ElementTree.parse(REPOSITORY_DIR / "packaging" / "windows" / "zapada.wxs").getroot()
    action = root.find(".//w:CustomAction[@Id='RepairInstallerFolder']", namespace)
    assert action is not None
    assert action.get("DllEntry") == "WixQuietExec"
    assert action.get("Execute") == "immediate"
    assert action.get("Return") == "ignore"
    command = root.find(".//w:SetProperty[@Id='WixQuietExecCmdLine']", namespace)
    assert command.get("Before") == "RepairInstallerFolder"
    assert command.get("Sequence") == "execute"
    value = command.get("Value")
    assert "[System64Folder]icacls.exe" in value and "[AppDataFolder]Microsoft\\Installer" in value
    assert "*S-1-5-18:(OI)(CI)F" in value and "*S-1-5-32-544:(OI)(CI)F" in value
    step = root.find(".//w:InstallExecuteSequence/w:Custom[@Action='RepairInstallerFolder']", namespace)
    assert step.get("Before") == "InstallInitialize"
    assert step.get("Condition") == command.get("Condition") == "NOT ALLUSERS"


def test_the_msi_builds_load_the_util_extension_the_repair_needs():
    build = (REPOSITORY_DIR / "scripts" / "build-windows.ps1").read_text(encoding="utf-8")
    workflow = (REPOSITORY_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "-ext WixToolset.Util.wixext" in build
    assert "wix extension add -g -acceptEula wix7 WixToolset.Util.wixext/7.0.1" in workflow


def test_the_msi_keeps_the_high_compression_that_measured_no_slower_to_install():
    from xml.etree import ElementTree

    namespace = {"w": "http://wixtoolset.org/schemas/v4/wxs"}
    root = ElementTree.parse(REPOSITORY_DIR / "packaging" / "windows" / "zapada.wxs").getroot()
    media = root.find(".//w:MediaTemplate", namespace)
    assert media.get("CompressionLevel") == "high"
    assert media.get("EmbedCab") == "yes"
