"""Writes the WiX fragment with the files of the Windows app folder, one component per folder instead of one per file.

WiX's `<Files>` makes a component for every file (10,500 in the app), and Windows Installer costs, registers and
checks each of them before showing the first window. One component per folder keeps the same files at about a tenth
of the components. The ids and the component GUIDs come from the relative path, so they stay the same from one
version to the next (an upgrade matches the old components with the new ones).

    python scripts/generate-windows-files.py <app folder> <output.wxs>
"""
from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path
from xml.sax.saxutils import quoteattr

GUID_NAMESPACE = uuid.UUID("0b5a9f3e-6a53-4d6c-9f55-7d43a1c2e8b4")


def make_id(prefix: str, relative: str) -> str:
    """Stable identifier of a folder or file: a prefix plus a hash of its path inside the app folder."""
    return prefix + hashlib.sha1(relative.encode("utf-8")).hexdigest()[:32]


def list_folders_with_files(app_folder: Path) -> dict[str, list[Path]]:
    """Maps each folder (relative, with `/`; "" is the root) to the sorted files it holds directly."""
    folders: dict[str, list[Path]] = {}
    for path in sorted(app_folder.rglob("*")):
        if path.is_file():
            relative_folder = path.parent.relative_to(app_folder).as_posix()
            folders.setdefault("" if relative_folder == "." else relative_folder, []).append(path)
    return folders


def build_fragment(app_folder: Path) -> str:
    folders = list_folders_with_files(app_folder)
    needed = {""}
    for folder in folders:
        parts = folder.split("/") if folder else []
        for depth in range(1, len(parts) + 1):
            needed.add("/".join(parts[:depth]))

    def directory_id(folder: str) -> str:
        return "INSTALLFOLDER" if not folder else make_id("d", folder)

    lines = ['<Wix xmlns="http://wixtoolset.org/schemas/v4/wxs">', "  <Fragment>"]
    lines.append('    <DirectoryRef Id="INSTALLFOLDER">')
    lines.extend(_directory_tree(sorted(needed, key=lambda folder: folder.split("/")), directory_id))
    lines.append("    </DirectoryRef>")
    lines.append("  </Fragment>")
    lines.append("  <Fragment>")
    lines.append('    <ComponentGroup Id="AppFiles">')
    for folder in sorted(folders, key=lambda folder: folder.split("/")):
        guid = str(uuid.uuid5(GUID_NAMESPACE, folder or "/")).upper()
        lines.append(f'      <Component Id="{make_id("c", folder or "/")}" Guid="{{{guid}}}" '
                     f'Directory="{directory_id(folder)}">')
        for index, path in enumerate(folders[folder]):
            relative = path.relative_to(app_folder).as_posix()
            key_path = ' KeyPath="yes"' if index == 0 else ""
            lines.append(f'        <File Id="{make_id("f", relative)}" Source={quoteattr(str(path))}{key_path} />')
        lines.append("      </Component>")
    lines.append("    </ComponentGroup>")
    lines.append("  </Fragment>")
    lines.append("</Wix>")
    return "\n".join(lines) + "\n"


def _directory_tree(folders: list[str], directory_id) -> list[str]:
    """Nested `<Directory>` elements for every folder below the root, in order."""
    lines: list[str] = []
    open_parts: list[str] = []
    for folder in folders:
        if not folder:
            continue
        parts = folder.split("/")
        while open_parts and open_parts != parts[:len(open_parts)]:
            open_parts.pop()
            lines.append("  " * (len(open_parts) + 3) + "</Directory>")
        indent = "  " * (len(open_parts) + 3)
        lines.append(f'{indent}<Directory Id="{directory_id(folder)}" Name={quoteattr(parts[-1])}>')
        open_parts = parts
    while open_parts:
        open_parts.pop()
        lines.append("  " * (len(open_parts) + 3) + "</Directory>")
    return lines


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    app_folder = Path(sys.argv[1]).resolve()
    fragment = build_fragment(app_folder)
    Path(sys.argv[2]).write_text(fragment, encoding="utf-8")
    folders = list_folders_with_files(app_folder)
    print(f"{sum(len(files) for files in folders.values())} files in {len(folders)} components")
    return 0


if __name__ == "__main__":
    sys.exit(main())
