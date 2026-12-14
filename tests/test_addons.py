"""One-click add-ons (Audiveris and MuseScore): the release files, unpacking a .deb, the install with its addon.json,
and how the score engine finds the programs."""
from __future__ import annotations

import hashlib
import io
import json
import lzma
import stat
import sys
import tarfile
from pathlib import Path

import pytest

from zapada.errors import CodedError
from zapada.progress import PREFIX
from zapada.runtime import addons
from zapada.runtime.model_downloads import ModelFile


def tar_bytes(files: dict[str, tuple[bytes, int]], links: dict[str, str] | None = None) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, (content, mode) in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), mode
            tar.addfile(info, io.BytesIO(content))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return stream.getvalue()


def ar_member(name: str, content: bytes) -> bytes:
    header = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(content):<10}`\n".encode("ascii")
    return header + content + (b"\n" if len(content) % 2 else b"")


def compressor(kind: str):
    if kind == "zst":
        return pytest.importorskip("zstandard").ZstdCompressor().compress
    return lzma.compress


def make_deb(path: Path, compression: str = "xz") -> Path:
    """A .deb like Audiveris's: the program under ./opt/audiveris, a file outside it, compressed tarballs (Audiveris
    uses zstd; xz is the default so the tests also run where zstandard is not installed)."""
    data = tar_bytes({"./opt/audiveris/bin/Audiveris": (b"#!/bin/sh\n", 0o755),
                      "./opt/audiveris/lib/app/audiveris.jar": (b"jar", 0o644),
                      "./usr/share/doc/audiveris/copyright": (b"AGPL", 0o644)},
                     {"./opt/audiveris/lib/current.jar": "app/audiveris.jar"})
    compress = compressor(compression)
    path.write_bytes(b"!<arch>\n" + ar_member("debian-binary", b"2.0\n")
                     + ar_member(f"control.tar.{compression}",
                                 compress(tar_bytes({"./control": (b"Package: x", 0o644)})))
                     + ar_member(f"data.tar.{compression}", compress(data)))
    return path


@pytest.fixture
def vendor(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "vendor"
    monkeypatch.setenv("ZAPADA_VENDOR_DIR", str(folder))
    monkeypatch.setattr(addons, "DEVELOPMENT_VENDOR_DIR", tmp_path / "checkout-vendor")
    monkeypatch.setattr(addons, "DEVELOPMENT_EXECUTABLES", {})
    return folder


def test_every_addon_has_an_official_package_for_each_system():
    for addon in addons.ADDONS:
        for platform in (addons.LINUX, addons.WINDOWS, addons.MACOS):
            package = addons.package_for(addon, platform)
            assert package.file.urls[0].startswith("https://github.com/")
            assert package.file.urls[0].endswith(package.file.name)
            assert len(package.file.sha256) == 64 and package.file.size > 10_000_000
    assert addons.package_for(addons.AUDIVERIS, "linux2").kind == "deb"


def test_an_unknown_system_is_reported_with_its_code():
    with pytest.raises(CodedError) as error:
        addons.package_for(addons.MUSESCORE, "freebsd")
    assert error.value.info.code == "addon-unsupported"


@pytest.mark.parametrize("name, expected", [
    ("./opt/audiveris/bin/Audiveris", "bin/Audiveris"),
    ("opt/audiveris/lib", "lib"),
    ("./opt/audiveris", None),
    ("./opt/audiveris/", None),
    ("./usr/share/doc", None),
    ("./opt/other/bin", None),
])
def test_only_the_members_under_the_archive_root_are_kept(name, expected):
    assert addons.strip_root(name, "opt/audiveris") == expected


@pytest.mark.skipif(sys.platform == "win32", reason="a .deb add-on exists only on Linux (Windows installs the .msi), "
                    "and Windows has no executable bit")
@pytest.mark.parametrize("compression", ["zst", "xz"])
def test_a_deb_is_unpacked_without_its_root_and_keeps_executables_and_links(tmp_path, compression):
    destination = tmp_path / "audiveris"
    destination.mkdir()
    addons.unpack_deb(make_deb(tmp_path / "audiveris.deb", compression), destination, "opt/audiveris")
    program = destination / "bin" / "Audiveris"
    assert program.read_bytes() == b"#!/bin/sh\n"
    assert program.stat().st_mode & stat.S_IXUSR
    assert (destination / "lib" / "current.jar").resolve() == (destination / "lib" / "app" / "audiveris.jar").resolve()
    assert not (destination / "usr").exists()


def test_a_file_that_is_not_a_deb_is_rejected(tmp_path):
    bogus = tmp_path / "bogus.deb"
    bogus.write_bytes(b"not an archive")
    with pytest.raises(CodedError) as error:
        addons.unpack_deb(bogus, tmp_path, "opt/audiveris")
    assert error.value.info.code == "addon-unpack-failed"


def test_an_msi_executable_is_found_by_name_wherever_it_was_unpacked(tmp_path):
    package = addons.package_for(addons.MUSESCORE, addons.WINDOWS)
    executable = tmp_path / "PFiles64" / "MuseScore Studio 4" / "bin" / "MuseScore4.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"exe")
    assert addons.locate_executable(tmp_path, package) == executable
    with pytest.raises(CodedError):
        addons.locate_executable(tmp_path, addons.package_for(addons.AUDIVERIS, addons.WINDOWS))


def install_with_fake_downloads(monkeypatch, tmp_path, deb: Path) -> list[str]:
    tessdata = b"full model"
    monkeypatch.setattr(addons, "TESSDATA_FILE", ModelFile(
        "eng.traineddata", hashlib.sha256(tessdata).hexdigest(), len(tessdata), ("https://example.invalid/t",)))
    package = addons.ADDON_PACKAGES[(addons.AUDIVERIS, addons.LINUX)]
    monkeypatch.setitem(addons.ADDON_PACKAGES, (addons.AUDIVERIS, addons.LINUX), addons.AddonPackage(
        package.addon, package.version, package.kind,
        ModelFile(deb.name, hashlib.sha256(deb.read_bytes()).hexdigest(), deb.stat().st_size, ("https://x/a.deb",)),
        package.executable, package.archive_root))
    downloads: list[str] = []

    def fake_download(model_file, directory, on_bytes, connections):
        downloads.append(model_file.name)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / model_file.name
        target.write_bytes(deb.read_bytes() if model_file.name == deb.name else tessdata)
        on_bytes(model_file.size, model_file.size)
        return target

    monkeypatch.setattr(addons, "download_model_file", fake_download)
    return downloads


def test_audiveris_installs_with_its_tessdata_and_the_engine_finds_it(tmp_path, vendor, monkeypatch, capsys):
    deb = make_deb(tmp_path / "Audiveris.deb")
    downloads = install_with_fake_downloads(monkeypatch, tmp_path, deb)
    assert addons.find_executable(addons.AUDIVERIS) is None and addons.find_tessdata() is None
    executable = addons.install_addon(addons.AUDIVERIS, platform="linux")
    assert executable == vendor / "audiveris" / "bin" / "Audiveris"
    assert addons.find_executable(addons.AUDIVERIS) == executable
    assert addons.find_tessdata() == vendor / "tessdata"
    record = json.loads((vendor / "audiveris" / "addon.json").read_text(encoding="utf-8"))
    assert record == {"addon": "audiveris", "version": addons.AUDIVERIS_VERSION, "executable": "bin/Audiveris"}
    assert not (vendor / "audiveris.partial").exists() and not (vendor / ".downloads" / deb.name).exists()
    events = [json.loads(line.removeprefix(PREFIX)) for line in capsys.readouterr().out.splitlines()
              if line.startswith(PREFIX)]
    assert [event["event"] for event in events if event["event"] != "progress"] == [
        "plan", "start", "done", "start", "done"]
    assert events[-1]["step"] == addons.INSTALL_STEP
    addons.install_addon(addons.AUDIVERIS, platform="linux")
    assert downloads == [deb.name, "eng.traineddata"]


def test_the_pending_bytes_are_what_is_left_to_download_and_follow_the_install(tmp_path, vendor, monkeypatch):
    deb = make_deb(tmp_path / "Audiveris.deb")
    install_with_fake_downloads(monkeypatch, tmp_path, deb)
    package = addons.package_for(addons.AUDIVERIS, "linux")
    assert addons.pending_bytes(addons.AUDIVERIS, "linux") == package.file.size + addons.TESSDATA_FILE.size
    reported = []
    addons.install_addon(addons.AUDIVERIS, platform="linux", on_bytes=lambda *counts: reported.append(counts))
    assert reported[-1] == (package.file.size + addons.TESSDATA_FILE.size,) * 2
    assert addons.pending_bytes(addons.AUDIVERIS, "linux") == 0
    with pytest.raises(CodedError) as error:
        addons.pending_bytes(addons.MUSESCORE, "plan9")
    assert error.value.info.code == "addon-unsupported"


def test_a_failed_unpack_keeps_the_previous_install(tmp_path, vendor, monkeypatch):
    bogus = tmp_path / "Audiveris.deb"
    bogus.write_bytes(b"broken download")
    install_with_fake_downloads(monkeypatch, tmp_path, bogus)
    previous = vendor / "audiveris" / "bin" / "Audiveris"
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"old")
    (vendor / "audiveris" / "addon.json").write_text(json.dumps({"version": "5.10", "executable": "bin/Audiveris"}),
                                                    encoding="utf-8")
    with pytest.raises(CodedError):
        addons.install_addon(addons.AUDIVERIS, platform="linux")
    assert addons.find_executable(addons.AUDIVERIS) == previous


def test_a_development_checkout_is_read_after_the_vendor_location(tmp_path, vendor, monkeypatch):
    checkout = tmp_path / "checkout-vendor"
    (checkout / "tessdata").mkdir(parents=True)
    (checkout / "tessdata" / "eng.traineddata").write_bytes(b"x")
    program = checkout / "audiveris" / "bin" / "Audiveris"
    program.parent.mkdir(parents=True)
    program.write_bytes(b"x")
    monkeypatch.setattr(addons, "DEVELOPMENT_EXECUTABLES", {addons.AUDIVERIS: program})
    assert addons.find_tessdata() == checkout / "tessdata"
    assert addons.find_executable(addons.AUDIVERIS) == program
    assert addons.find_executable(addons.MUSESCORE) is None


def test_the_command_checks_its_argument(capsys):
    assert addons.run_install_addon([]) == 1
    assert addons.run_install_addon(["finale"]) == 1
    assert "install-addon <audiveris|musescore>" in capsys.readouterr().err


def test_the_msi_command_line_quotes_the_property_value_and_not_the_whole_pair():
    # msiexec waits on a hidden help dialog when TARGETDIR="..." is quoted as a whole ("TARGETDIR=...").
    command = addons.msiexec_command(Path("C:/Users/a/Zapada Studio/x.msi"), Path("C:/Users/a/Zapada Studio/out"),
                                     Path("C:/Users/a/Zapada Studio/x.log"))
    assert f'TARGETDIR="{Path("C:/Users/a/Zapada Studio/out")}"' in command
    assert '"TARGETDIR=' not in command
    assert command.startswith(f'msiexec /a "{Path("C:/Users/a/Zapada Studio/x.msi")}" /qn /L*v ')


def test_an_unpacking_tool_that_never_ends_is_stopped_with_a_clear_error(monkeypatch):
    monkeypatch.setattr(addons, "UNPACK_TIMEOUT_SECONDS", 1)
    with pytest.raises(CodedError) as error:
        addons.run_tool([sys.executable, "-c", "import time; time.sleep(30)"])
    assert error.value.info.code == "addon-unpack-failed"
