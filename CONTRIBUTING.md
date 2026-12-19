# Contributing to Zapada Studio

Thanks for wanting to help. Issues and pull requests are welcome; they are handled when possible (see the "License"
section of the [README](README.md)). To report a bug or propose something, open an issue at
https://github.com/ramirojoaquin/zapada-studio/issues (there are templates for bugs, ideas and translations). To report
a security vulnerability, follow [SECURITY.md](SECURITY.md) instead. Everyone taking part follows the
[code of conduct](CODE_OF_CONDUCT.md).

## Development requirements

- **Linux.** Developed and tested on Ubuntu 26.04 with Python 3.12. The Windows and macOS installers come from GitHub Actions (see "Installers"), and the code does not depend on Linux: a single command (`zapada-studio`), locks with `filelock`, `psutil` instead of /proc and `os.nice`, and the native libraries are looked up per platform (or with `ZAPADA_LIBSTRETCH` and `ZAPADA_LIBSFIZZ`). Known differences on Windows: there is no `RLIMIT_RTTIME` cap for live audio, cancelling a job ends the CLI process without forwarding the signal, `install-desktop` does not apply and `install-piano-sound` downloads the piano but leaves building sfizz as a manual step (it prints it).
- **GPU (optional).** Separating instruments, extracting lyrics and transcribing use an NVIDIA GPU (CUDA), an AMD
  GPU on Linux (ROCm; the families listed in the "Your machine" table), Intel Arc (XPU) or Apple Silicon (MPS); they were tested with an 8 GB NVIDIA
  GPU (AMD and Intel are not tested on real hardware yet). Without a GPU everything works on the CPU, more slowly: piano
  transcription and beat tracking run about 2 times faster than real time with 8 threads. See the "Your machine" table.
- **Disk space.** The full environment weighs about 8.4 GB with CUDA and about 3.8 GB with CPU only; the weights of the
  separation models, about 2.6 GB more.
- [uv](https://docs.astral.sh/uv/) for the Python environments.

## Installing from source

The commands are for Ubuntu; on another distribution the packages have similar names.

1. **System packages** (player, audio and MIDI, and the compiler and CMake for the pitch and tempo library):

   ```bash
   sudo apt install libmpv2 ffmpeg libportaudio2 fluidsynth fluid-soundfont-gm build-essential cmake ninja-build
   ```

2. **The code and the app:**

   ```bash
   git clone https://github.com/ramirojoaquin/zapada-studio.git
   cd zapada-studio
   uv sync
   uv run zapada-studio build-stretch   # Signalsmith Stretch, built once into native/stretch/build
   uv run zapada-studio app
   ```

   With this the app already opens, works can be created from a video, an audio file or a MIDI file and you can
   practice with them.

3. **Piano sound** (optional, recommended): downloads the open Salamander Grand Piano V3 and builds sfizz. It needs
   `cmake`, `ninja-build` and `g++`. Without it, MIDI files play with the system soundfont.

   ```bash
   zapada-studio install-piano-sound
   ```

4. **Engines**: they all live in the same Python environment as the app (a single `uv.lock`), each in its own
   subprocess. Install only the extras you will use, plus the PyTorch that matches your machine:

   | Extra | What for |
   | --- | --- |
   | `transkun` | Piano audio to MIDI |
   | `pitch` | Notes of a separated track (SwiftF0 and Basic Pitch) |
   | `yourmt3` | Notes of violin and viola (YourMT3; the weights are downloaded on first use) |
   | `omr` | Draft score and beats (music21, Beat This). To read scanned scores you also need Audiveris 5.11 with its tessdata (`zapada-studio install-addon audiveris`, see [docs/omr.md](docs/omr.md)); MuseScore 4 for the PDF (`zapada-studio install-addon musescore`) |
   | `separation` | Instrument separation (audio-separator) |
   | `lyrics` | Lyrics of the lead vocals (WhisperX) |
   | `engines` | All of the above |

   | Your machine | Command | What gets faster |
   | --- | --- | --- |
   | Linux or Windows with an NVIDIA GPU | `uv sync --extra engines --extra cuda` (PyTorch with CUDA 12.6) | Everything (CUDA) |
   | Linux or Windows with an NVIDIA GPU of the RTX 50 series or another Blackwell card (compute capability 10 or more) | `uv sync --extra engines --extra cuda13` (PyTorch with CUDA 13.0) | Everything (CUDA) |
   | Linux with an AMD GPU of the families gfx908, gfx90a, gfx942 and gfx950 (Instinct), gfx1010 to gfx1012 (RDNA 1), gfx1030 to gfx1036 (RDNA 2), gfx1100 to gfx1103 (RDNA 3), gfx1150 to gfx1153 (RDNA 3.5), gfx1200 and gfx1201 (RDNA 4) and gfx1250 (the device wheels of `pyproject.toml`) | `uv sync --extra engines --extra rocm` (PyTorch with ROCm 7.14) | Everything except transcribing the lyrics, which runs on the CPU (Whisper only uses NVIDIA); aligning the lyrics does go to the GPU |
   | Windows with AMD | `uv sync --extra engines --extra cpu` | CPU only for now: PyTorch for ROCm is not published for Windows yet |
   | Intel Arc, or Core Ultra with Arc graphics (Linux or Windows) | `uv sync --extra engines --extra xpu` (PyTorch with XPU) | Everything except transcribing the lyrics, which runs on the CPU |
   | macOS (Apple Silicon) | `uv sync --extra engines` (PyTorch from PyPI, uses MPS) | Everything except what MPS does not implement, which falls back to the CPU |
   | No GPU | `uv sync --extra engines --extra cpu` (CPU-only PyTorch, much smaller) | Nothing: everything on the CPU, more slowly |

   The `cpu`, `cuda`, `cuda13`, `rocm` and `xpu` extras are mutually exclusive: install only one. If the GPU is not detected or
   the engine does not support it, that step falls back to the CPU without failing. `ZAPADA_DEVICE` forces the
   processor (`auto`, `cpu`, `cuda`, `rocm`, `xpu` or `mps`; see [docs/app.md](docs/app.md)). The AMD and Intel paths
   are tested with a simulated PyTorch and with `uv.lock`; they have not run on a real AMD or Intel card yet.

   With a single engine: `uv sync --extra transkun --extra cuda`. No Hugging Face: no stage asks for a token or for you
   to accept terms; the weights are downloaded on their own from their official origin the first time and verified by
   sha256.

   | Variable | What it points to |
   | --- | --- |
   | `ZAPADA_ENGINE_PYTHON` | Optional: Python of another environment to run the engines with, instead of the app's |
   | `ZAPADA_SEPARATOR_MODELS` | Folder of the separation weights (by default `<data>/models/separation`) |
   | `ZAPADA_LIBSTRETCH`, `ZAPADA_LIBSFIZZ` | Path of the native library if it is not in the usual place (`zapada-stretch`: `<data>/lib` or `native/stretch/build`) |
   | `ZAPADA_MUSESCORE_BIN` | MuseScore 4 executable to build the PDF of the score (by default, the one installed with `install-addon musescore` under `<data>/vendor/musescore`, then the AppImage in `<data>/bin/MuseScore4.AppImage`) |
   | `HF_HOME`, `TORCH_HOME` | Hugging Face and PyTorch caches |

   **Where Zapada Studio keeps each thing** (defaults given by `platformdirs`; they are changed from the settings, with
   `config.toml` or with the `ZAPADA_*` variables, see [docs/formats.md](docs/formats.md)). The programs
   (`sfizz_render`) and libraries (`libsfizz`) the installation leaves go to `<data>/bin` and `<data>/lib`:

   | System | Application folder | Data (`data`) | Configuration (`config.toml`) | Cache (`cache`) | Library (`library`) |
   |---|---|---|---|---|---|
   | Linux | `zapada-studio` | `~/.local/share/zapada-studio` | `~/.config/zapada-studio` | `~/.cache/zapada-studio` | `~/Documents/Zapada Studio` |
   | Windows | `Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio\Cache` | `%USERPROFILE%\Documents\Zapada Studio` |
   | macOS | `Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Caches/Zapada Studio` | `~/Documents/Zapada Studio` |

5. **Entry in the applications menu** (optional): `zapada-studio install-desktop`.

## Installers

The installers (AppImage, deb, rpm, MSI and dmg) are built by `.github/workflows/release.yml` on every `v*` tag. Each one is the
same folder (`scripts/build-bundle.py`): embedded Python with the base packages of `uv.lock`, the code, uv, the native
libraries and a free General MIDI soundfont; the AI engine is downloaded on the first start according to the manifest
of each system and variant (`scripts/build-engine-manifests.py`). Everything downloaded to build them is pinned by
sha256 in `packaging/sources.json`.

```bash
uv run python scripts/build-engine-manifests.py <manifests> --platform linux --allow-missing   # without compiled wheels
PYTHON=.venv/bin/python scripts/build-appimage.sh <folder> <manifests>                          # needs docker
QT_QPA_PLATFORM=offscreen <folder>/Zapada-Studio-*.AppImage --cli self-test --show-first-start   # smoke test
```

The self-test runs every external program of the installation for real (FFmpeg, ffprobe, uv, Deno, FluidSynth,
`sfizz_render`), loads libmpv, zapada-stretch, sfizz and PortAudio, checks that yt-dlp reports the bundled Deno as its
JavaScript runtime (offline), imports the modules of every step, compiles the engine scripts, reads the engine
manifests and unpacks a synthetic `.deb`. With `--unpack-sample <installer>` it also unpacks the installer itself with
the add-on installer's unpacker for its kind (`msiexec /a`, `hdiutil` and `ditto`, or the AppImage's extraction);
the release workflow passes it on the 3 systems.

Publishing is gated on the tests: the first job of the release workflow waits for the `Tests` workflow of the tagged commit
(up to 90 minutes) and fails if it failed or never ran, and the "GitHub Release" job needs it. The builds run in
parallel with the wait, so only the publication is held back. Tag a commit only after its `Tests` run has started on `main`.

Release notes in every language: the English notes of a version are its `## [x.y.z]` section of `CHANGELOG.md`. Before
tagging, translate that section into the 31 languages of `src/zapada/runtime/translation_languages.py` and save each one
as `release-notes/x.y.z/<code>.md` (`es.md`, `pt_BR.md`, `zh_CN.md`...; see `release-notes/0.3.7/` for the format). Keep
the `### Added`, `### Changed` and `### Fixed` headings (translated), the bullets in the same order, "Zapada Studio" and
model names untranslated, the terms of the interface in each language as its `.ts` catalog has them, numbers as digits
and no em or en dashes. The tag build and `scripts/write-latest-json.py` fail while any language lacks its file, and the
update card shows each person the notes of their interface language.

Installer languages: every text of the installers comes from the tables of `scripts/installer_texts.py` (one translation
per app language, plus the Windows cultures). `scripts/generate-installer-texts.py` writes from them the MSI's
`packaging/windows/loc/zapada.<culture>.wxl` and `cultures.json`, the translated keys of the `.desktop` and the
AppStream metainfo, `CFBundleLocalizations` of the macOS `Info.plist` and its `<language>.lproj/InfoPlist.strings`
(`--check` fails when something is out of date). The MSI is built once per culture and the other cultures are embedded
as language transforms (`scripts/build-windows.ps1`, `embed-windows-transforms.ps1`), so Windows Installer shows the
Windows language by itself; `verify-windows-languages.ps1` fails the CI job when a language is missing. Languages
without a WixUI translation (Persian, Indonesian, Vietnamese) show English on Windows. The MSI banner and welcome
bitmaps and the dmg background are drawn from the brand assets by `scripts/build-installer-art.py`.

The AppImage is built in an `ubuntu:22.04` container (glibc 2.35). It bundles every library the app needs except
the ones every Linux desktop already has and the AppImage excludelist leaves to the system (glibc, OpenGL and EGL, X11,
fontconfig and FreeType, D-Bus, GLib and ALSA's `libasound.so.2`): a bundled ALSA would not find the system's sound
server. Minimal containers lack them, so the release self-test installs them there first
(`packaging/linux/build-native.sh`). `scripts/build-windows.ps1` and `scripts/build-macos.sh` run on the GitHub
Actions runners.

## Tests

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q                          # full suite, in parallel (8 workers)
QT_QPA_PLATFORM=offscreen uv run pytest -q -n 0                     # serial, to debug a test
QT_QPA_PLATFORM=offscreen uv run pytest -q -m "not needs_media and not realtime"  # without GPU or models (what GitHub Actions runs on every push and pull request)
```

The suite uses pytest-xdist (`-n auto --maxprocesses=8` is in `pyproject.toml`; `-n N` changes it). Each test works in
its `tmp_path` and does not use fixed ports, so tests run in any order and at the same time. The ones that load models
on the GPU carry the `gpu` mark and take a file lock (`ZAPADA_GPU_LOCK`, or one in the pytest base folder), so 2 of them
never fill the card together. A new test does not write outside `tmp_path` or open fixed ports (the test servers ask
for port 0).

The tests run without a window (`QT_QPA_PLATFORM=offscreen`). New logic gets unit tests and each new interactive
component an end-to-end test with real clicks (QtTest); the `tests/test_*_e2e.py` files show the style. The full suite
has to pass before opening the pull request.

### Tests that pass on every runner

The suite runs on Linux, Windows and macOS, in parallel and in random order (pytest-randomly prints the seed at the top
of the run; `--randomly-seed=N` repeats an order and `-p no:randomly`
to go back to the file order). Every rule below comes from a real failure of the GitHub Actions run:

- No number or platform path where the system has a name: `errno.EDQUOT` and the `os` constants, never `122`; no
  `/proc`, `/dev` or `/tmp` literals (`tmp_path`, `tempfile`).
- A test leaves global state as it found it: logging (root level and handlers), `os.environ`, the working directory,
  `QSettings`, the locale and `sys.path`. Change them only through `monkeypatch` (`setenv`, `chdir`, `syspath_prepend`)
  or `caplog.set_level`, which put them back. The autouse guard in `tests/conftest.py` fails a test that leaves the
  root logger, the environment, the working directory, a visible top-level widget or a non-daemon thread changed.
- Wait for a condition, never for an order or a fixed time: `qtbot.waitUntil(lambda: ...)` for a signal that may come
  before or after another one, and for a layout or geometry that settles on a later event loop turn. No `sleep`, no
  `qWait(100)` followed by an assertion.
- Check the buffer before waiting: a reply may already be read when `waitForBytesWritten` or `waitForReadyRead` is
  called (Windows named pipes), so a wait that is only made after checking `bytesAvailable()` or the flag it sets.
- Every top-level Qt object belongs to someone: widgets go to `qtbot.addWidget`, and any other parentless `QObject`
  (queues, timers, processes) to `qt_lifetimes.keep_alive`, which keeps it alive until the test's teardown and deletes
  it there in order. Python destroys a parentless object when its last reference goes, and on macOS that happened
  while events were pending (a segmentation fault in `processEvents`). A dialog with `WA_DeleteOnClose` is gone after
  it closes: check `qt_lifetimes.is_gone(dialog)` before touching it.
- A change to behaviour updates the tests that assert the old one: run the tests of every module the change touches
  (`grep -rl` the function or class in `tests/`), not only the file you wrote, before opening the pull request.

## Style

- Lint with [Ruff](https://docs.astral.sh/ruff/) (configuration in `pyproject.toml`): `uv run ruff check .` with no
  warnings.
- Language: the whole repository is in English (code, comments, docs, commit messages). Visible texts are written in
  English and go through `tr()`; their translations live in `src/zapada/app/i18n` (for example `zapada_es.ts`), and
  `zapada-studio update-translations` extracts the new texts and compiles the `.qm` files.
- Names: functions start with a verb, booleans with `is_` or `has_`, no invented abbreviations.
- Tests: the name of each test and fixture is in English, like the rest of the code
  (`test_the_hidden_steps_view_reads_the_disk_only_when_it_shows_again`).
- Explicit errors: no empty `except`; each error is handled, logged with context or propagated.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/) with the message in English, one change per commit:

```
fix(mixer): the pan goes back to the center with a double click
feat(viewers): harmonica viewer with the fingering of each note
```

## Translations

The interface is written in English and translated through Qt catalogs, one `.ts` file per language:
`src/zapada/app/i18n/zapada_<code>.ts` (for example `zapada_pt_BR.ts`). The list of languages lives in
`src/zapada/runtime/translation_languages.py`. A language shows up in the app only when its catalog has no unfinished
text: `zapada-studio update-translations` extracts the texts from the code into every catalog and compiles a `.qm` only
for the finished ones, so a half-translated language never mixes English into the interface. English has its own
catalog, `zapada_en.ts`, with only the texts that carry a count (`%n works`): it gives a count of 1 its singular.

A text with a count that a noun agrees with uses `%n` and the count as the last argument of `tr()` or `translate()`
(`self.tr("%n works", None, count)`), so each language fills in its plural forms. A sentence is never built from
translated pieces: each case is one whole text, because word order and agreement change from language to language.

The initial translations were made by AI models. They can sound unnatural or get a musical term wrong, and corrections
from people who speak the language are very welcome. There are two ways to send them:

- Weblate: it reads and writes these same `.ts` files. When the project is connected to a Weblate instance, its link is
  in the README and you can correct the texts there without touching Git.
- A pull request that edits the `.ts` file of your language, with Qt Linguist (`uv run pyside6-linguist`) or a text
  editor. Keep every placeholder (`%1`, `%n`, `{name}`), the `&` keyboard accelerator and the HTML tags of the English
  text, and fill in every plural form your language has.

To translate many texts at once, `scripts/translations.py` exports the unfinished texts of a language to a TSV file
and imports them back, rejecting and listing the rows that break a placeholder, an accelerator, a tag or a plural form:

```bash
uv run python scripts/translations.py status
uv run python scripts/translations.py export fr fr.tsv     # fill in the "translation" column
uv run python scripts/translations.py import fr fr.tsv
```

Then run the translation tests (`QT_QPA_PLATFORM=offscreen uv run pytest -q tests/test_translations.py`): every
language must have 0 unfinished texts. To add a language, open an issue with the translation template first, then add
its code to `translation_languages.py`, run `zapada-studio update-translations` and translate its catalog with
`scripts/translations.py`.

## License

By contributing you agree that your contribution is published under the same license as the project,
GPL-3.0-or-later.
