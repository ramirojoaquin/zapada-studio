# Zapada Studio

Desktop app (PySide6 and Qt 6, with mpv embedded through libmpv) for learning songs by ear: it opens a video, an audio
file, a MIDI file, a Spotify song or a score (PDF, image, MusicXML, MuseScore, MEI, ABC, Humdrum), shows the notes,
separates the instruments, transcribes the lyrics and lets you practice at any speed and in any key. Free software
(GPL-3.0-or-later); repository: https://github.com/ramirojoaquin/zapada-studio.

This file is the guide for whoever works on the code, person or agent (`CLAUDE.md` is a link to it). To use the app:
[README.md](README.md). To contribute: [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

| File | What it holds |
|---|---|
| [docs/app.md](docs/app.md) | App guide: screens, viewers, mixer, shortcuts and interface decisions |
| [docs/formats.md](docs/formats.md) | File contract: work folder, JSON of every stage, progress and error protocol, locations |
| [docs/instruments.md](docs/instruments.md) | Instrument data files and fingerings |
| [docs/omr.md](docs/omr.md) | Scores: optical music recognition (Audiveris) and draft score |
| [docs/separation-research.md](docs/separation-research.md) | Separation research: models by family (orchestra, solo piano, any genre), licenses and the adaptive chain proposal |
| [docs/licenses.md](docs/licenses.md) | License of every component, engine, model and dataset, with its source |
| [assets/brand/README.md](assets/brand/README.md) | Logo, design tokens and brand manual |
| [CHANGELOG.md](CHANGELOG.md), [SECURITY.md](SECURITY.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | Release notes, how to report a vulnerability, code of conduct |

## Environment and commands

A single Python 3.12 environment (`.venv`, with [uv](https://docs.astral.sh/uv/)) for the app and every engine; each
engine runs in its own subprocess with that same Python.

```bash
uv sync --extra engines --extra cuda        # or --extra cpu without an NVIDIA GPU; on macOS only --extra engines
zapada-studio app                           # the app (also: python -m zapada app)
zapada-studio                               # lists every command (fetch, transcribe-audio, separate-stems, ...)
zapada-studio update-translations           # extracts the interface texts into the .ts files and compiles the .qm
```

## Tests and lint

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q                          # full suite, no window, in parallel (8 workers)
QT_QPA_PLATFORM=offscreen uv run pytest -q -n 0                     # serial, to debug a test
QT_QPA_PLATFORM=offscreen uv run pytest -q -m "not needs_media and not realtime"  # without GPU or models (CI)
uv run ruff check .                                                 # 0 warnings
```

Every test must pass on Linux, Windows and macOS, in parallel and in random order (pytest-randomly): the rules and the
autouse guards are in [CONTRIBUTING.md](CONTRIBUTING.md), "Tests that pass on every runner".

Tests with real media read their paths from a `.env` at the root (see `.env.example`); without them they are skipped.
The `tests/test_*_e2e.py` tests drive the interface with real clicks (QtTest).

## Code layout

```
src/zapada/
  cli.py, __main__.py   single entry point (`zapada-studio`, `python -m zapada`)
  errors.py, progress.py errors with a stable code and the progress protocol of background processes
  files.py              atomic writes and inter-process locks of the files the app keeps
  project.py            public project data (repository, contact, report receiver, version)
  problem_report.py     Report a problem without Qt: anonymous diagnostics, ALTCHA challenge and sending
  runtime/              engines and installers, processor (GPU or CPU), locations, model and sound pack downloads,
                        1-click add-ons (Audiveris, MuseScore), app updates, resources, child processes that end
                        with the app
  works/                work folder, library, import (fetch with its downloads and conversions), pipeline steps,
                        parts, multitrack without interface, audio and MIDI export, .zapada package, annotations,
                        markers and view settings (view.json)
  transcription/        notes.json and MIDI, notes per track, pitch and drum engines, hands, section lines
  score/                score: parts, reliability, import report, tempo, harmony, sync with the audio
  chords/               chords from the audio (Chordino ported to NumPy), chord document and chord sheet
  structure/            song sections (self-similarity, labels and edits)
  separation/           separated tracks and their curation
  audio/                mixer with its process and output, playback clock, Optimize proxy, Signalsmith Stretch, live piano,
                        sfizz, MIDI, CQT
  instruments/          instrument data and fingerings, tablature and notes on the strings, keyboard geometry
  lyrics/               lyrics: alignment, language, verses and syllables, and the lines ready for the viewers
  app/                  the desktop app
    main_window.py      main window and its header bar; startup, single instance, self-test and updates;
                        settings.py, shortcuts.py and i18n.py (with i18n/) belong to the whole app
    ui/                 theme, icons, controls, panel pieces, notices, texts that follow the language, GPU drawing
                        (QRhi), threads
    player/             mpv and its controller (transport, track mix, Optimize), pitch and tempo, click, live
                        piano and microphone
    work/               work view (split into mixins by responsibility), stage, sidebar and panels
    viewers/            viewer engine and catalog, note index and reading; piano/ (with the hands editor), score/,
                        strings/, winds/, drums/, voice/
    mixer/              mixer, Tracks panel, Play along and multitrack view
    library/            library (with the score thumbnails) and import
    tasks/              job queue, jobs panel, steps and process errors
    export/             video export (orchestrates the offscreen viewers)
    dialogs/            Settings (with the sound packs), first start engine setup, About, credits, shortcuts, video
                        and audio export, lyrics source, chord sheet, tuner, calibration, command palette, update
                        notice, Report a problem
engines/                scripts of each AI and score engine (they run as subprocesses)
packaging/              launcher, installers and packages of each system
assets/                 brand (logo and design tokens) and instrument icons
tests/                  tests (pytest and pytest-qt)
scripts/                builds and releases, translations, manifests, measurements and benchmarks
```

The steps the app queues run as subprocesses of the CLI (`python -m zapada <step>`); `cli.py` says which module or
engine runs each command and `runtime/engines.py`, with which interpreter and which script.

## Project rules

- Language: the whole repository is in English (code, comments, docs, commits). Visible texts are written in English,
  go through `tr()` or `translate()` and are translated in one `.ts` per language in `src/zapada/app/i18n`, through
  `scripts/translations.py` (export, import, status): 0 unfinished in each language after `zapada-studio
  update-translations`. A count that a noun agrees with goes as `%n` with the count as the last argument (plural
  forms), and a sentence is never built from translated pieces (see CONTRIBUTING.md, "Translations").
- Names: `snake_case` in Python and `PascalCase` for classes; functions start with a verb, booleans with `is_` or
  `has_`; no invented abbreviations or empty names (`data`, `info`, `item`, `manager`, `helper`, `utils`).
- Quality: root causes, not patches; no debugging `print`, dead or commented-out code; no empty `except` (each error is
  handled, logged with context or propagated). Errors of background processes come out with a stable code
  (`zapada.errors`) and their text lives in `app/tasks/error_messages.py`.
- Tests: new logic gets unit tests and each new interactive component an end-to-end test with real clicks; the full
  suite passes before anything is called done.
- Atomic commits with Conventional Commits, in English.
- Layers: outside `app/` no module loads PySide6 or `zapada.app` on import, and `app/viewers` does not import
  `app/work` (checked by `tests/test_architecture.py`). Logic without interface goes in its layer and the app imports
  it from there.
- File formats: any change in what is written to a work folder is documented in `docs/formats.md`.
- New dependencies: only when needed, with a license compatible with GPL-3.0-or-later, credited in
  `src/zapada/app/dialogs/credits.py` and `docs/licenses.md`.
- Machine, model and work paths are configured with `config.toml` or the `ZAPADA_*` variables
  (`zapada.runtime.locations`); never hard-coded paths.

## Known limits

- Score from a transcription: an unreliable draft with strong rubato (the detected beat does not match the real bars).
- OMR: Audiveris misreads part of the scanned scores; the repair (`musicxml_repair.py`) infers the time signature from
  the voices but can cut or drop notes (see the quality sections of docs/omr.md).
