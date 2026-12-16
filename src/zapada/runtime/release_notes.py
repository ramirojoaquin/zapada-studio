"""The translated notes of a release. English lives in CHANGELOG.md; every other language of the interface has
`release-notes/<version>/<code>.md` in the repository (code as in `translation_languages`: es, pt_BR, zh_CN...), the
same Markdown as the changelog section, translated. The release workflow puts them in `latest.json` as
`notes_by_language`, and the app shows the ones of its interface language (`updates.pick_notes`). Without Qt."""
from __future__ import annotations

from pathlib import Path

from zapada.project import PROJECT_ROOT
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

NOTES_DIR_NAME = "release-notes"


def notes_dir(version: str, root: Path = PROJECT_ROOT) -> Path:
    return root / NOTES_DIR_NAME / version.removeprefix("v")


def read_release_notes(version: str, root: Path = PROJECT_ROOT) -> dict[str, str]:
    """The notes of `version` by language code, for each language that has its file (empty files do not count)."""
    folder = notes_dir(version, root)
    notes = {code: (folder / f"{code}.md").read_text(encoding="utf-8").strip() for code in TRANSLATION_TARGETS
             if (folder / f"{code}.md").is_file()}
    return {code: text for code, text in notes.items() if text}


def find_missing_languages(version: str, root: Path = PROJECT_ROOT) -> list[str]:
    """The languages of the interface (all but English) without release notes for `version`, in catalog order."""
    notes = read_release_notes(version, root)
    return [code for code in TRANSLATION_TARGETS if code not in notes]


def find_release_notes_problems(version: str, root: Path = PROJECT_ROOT) -> list[str]:
    """Why `version` cannot be released with its translated notes, empty when every language has them."""
    missing = find_missing_languages(version, root)
    if not missing:
        return []
    return [f"{NOTES_DIR_NAME}/{version.removeprefix('v')} has no notes for {len(missing)} languages: "
            + ", ".join(missing)]

