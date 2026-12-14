## What this changes

<!-- One change per pull request. Link the issue it closes, if any: "Closes #123". -->

## How it was tested

<!-- The tests you added or ran, and what you checked by hand. -->

## Checklist

- [ ] `QT_QPA_PLATFORM=offscreen uv run pytest -q` passes.
- [ ] `uv run ruff check .` shows no warnings.
- [ ] New logic has unit tests and each new interactive component an end-to-end test with real clicks.
- [ ] Visible texts go through `tr()` and `zapada-studio update-translations` leaves 0 unfinished strings.
- [ ] Changes to what is written in a work folder are documented in `docs/formats.md`.
- [ ] New dependencies have a license compatible with GPL-3.0-or-later and are credited in `credits.py` and
      `docs/licenses.md`.
- [ ] Commits follow Conventional Commits, in English.
