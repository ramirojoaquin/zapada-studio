# Zapada Studio file format contract

Every piece (fetch, transcription, desktop app) reads and writes these files. If a format changes, it is changed here first.

## Locations and configuration

No folder is hard-coded: they all come from `zapada.runtime.locations`, which uses `platformdirs` to give the default value of each system (Linux, Windows and macOS). Each location can be changed with a `ZAPADA_*` environment variable and with the `config.toml` file of the configuration folder. Priority: the variable, then the file, then the default value.

**Folders chosen at install or first start.** The library (`library`) and temporary files (`cache`) folders can be chosen before using the app: the Windows MSI has an "Advanced" page and runs `zapada-studio configure-paths --library <folder> --cache <folder>` after copying the files (only if the page was used, `CUSTOMDATAFOLDERS=1`; a silent `msiexec /qn` keeps the defaults unless the command line sets `CUSTOMDATAFOLDERS=1 LIBRARYFOLDER=... CACHEFOLDER=...`), and the first start window offers the same two under "Advanced" (`zapada.runtime.data_folders`). Both write these two keys in `[paths]` and keep the others; a folder equal to its default removes its key; choosing the library folder also removes `projects` and `quick`, so new works go to the chosen folder; nothing is created or moved. The first start window does not offer them again once `library` or `cache` exist in `config.toml` or in their variables.

**Configuration folder** (`ZAPADA_CONFIG_DIR`; by default the application's folder in the system, see the table below). It contains `config.toml`:

```toml
[paths]
library = "/path/to/my/library"
models = "/path/to/the/weights"
```

Only the `[paths]` table exists; each key is a location and its value an absolute path (`~` is expanded). An unknown key, a value that is not text or a relative path is ignored and a warning goes to the log. A file that cannot be read is ignored with a warning. Writing it (the settings dialog) rewrites the whole table atomically.

| Key | Variable | Default | What it holds |
|---|---|---|---|
| `library` | `ZAPADA_LIBRARY_DIR` | `Documents/Zapada Studio` (see the table per system) | The library of works |
| `projects` | `ZAPADA_PROJECTS_DIR` | `<library>/Projects` | Works with a project (one folder per work) |
| `quick` | `ZAPADA_QUICK_DIR` | `<library>/Quick` | Quick works, without a project |
| `data` | `ZAPADA_DATA_DIR` | the system's data folder | Root of what is downloaded or installed |
| `cache` | `ZAPADA_CACHE_DIR` | the system's cache folder | Root of what can be regenerated |
| `sounds` | `ZAPADA_SOUNDS_DIR` | `<data>/sounds` | Sound libraries (`<family>/<library>/...`, `gm/`) |
| `piano` | `ZAPADA_PIANO_ROOT` | `<sounds>/piano` | Open piano installed by `install-piano-sound` |
| `models` | `ZAPADA_SEPARATOR_MODELS` | `<data>/models/separation` | Separation and YourMT3 weights |
| `align_models` | `ZAPADA_ALIGN_MODELS` | `<data>/models/align` | Lyrics alignment models |
| `torch_home` | `ZAPADA_TORCH_HOME` | `<data>/models/torch` | `TORCH_HOME` of the engines |
| `hf_home` | `ZAPADA_HF_HOME` | `<data>/models/huggingface` | `HF_HOME` of the engines |
| `proxies` | `ZAPADA_PROXY_ROOT` | `<cache>/proxies` | Editing and Optimize proxies |
| `omr_work` | `ZAPADA_OMR_WORK` | `<cache>/omr-work` | Temporary work of the score recognition |
| `observed_costs` | `ZAPADA_OBSERVED_COSTS` | `<cache>/observed-costs.json` | Observed costs per step (a file) |
| `bin` | `ZAPADA_BIN_DIR` | `<data>/bin` | Programs the installation leaves (sfizz_render, MuseScore) |
| `lib` | `ZAPADA_LIB_DIR` | `<data>/lib` | Libraries the installation leaves (libsfizz) |
| `engines` | `ZAPADA_ENGINES_DIR` | `<data>/engines` | AI engine of the installed app (see "AI engine of the installed app") |
| `logs` | `ZAPADA_LOGS_DIR` | `<data>/logs` | Readable logs of every job of the queue (see "AI engine of the installed app") |
| `vendor` | `ZAPADA_VENDOR_DIR` | `<data>/vendor` | Third-party programs installed with 1 click: `audiveris/`, `tessdata/`, `musescore/`, and on demand `openutau/` |
| `temp` | `ZAPADA_TEMP_DIR` | `<cache>/tmp` | Temporary files of a step when the system's temporary folder has no room (see "Temporary files of a step") |
| `omr_state` | `ZAPADA_OMR_STATE_DIR` | `<cache>/omr-state` | What Audiveris, the JVM, Qt and MuseScore write while the score engine runs |

Temporary files of a step: the engines write large temporary audio (ffmpeg through pydub) in the system's temporary
folder, which is often RAM-backed and small, or has a quota per user. Before starting a step the queue checks that
folder (`zapada.runtime.step_temp`): free space of at least 4 times the size of the work's `audio.wav` (2 GB at the
least), and a write test of 32 MB, which also catches a quota that `shutil.disk_usage` does not show. If it has room
nothing changes. If not, the step gets its own subfolder `step-<app pid>-<random>` in the `temp` location and receives
`TMPDIR`, `TEMP` and `TMP` pointing to it (only that child and its descendants). A step that fails with `disk-full`
while it used the system folder runs once more on the `temp` location before the error is shown. The queue removes the
subfolder when the step ends, whatever way (done, failed or cancelled); at app start and at each fallback it also
removes the subfolders older than 3 hours whose app process is gone.

Other environment variables (not locations):

| Variable | Read by | What it does |
| --- | --- | --- |
| `ZAPADA_REPORTS_URL` | `zapada.project` | Base of the "Report a problem" receiver (by default `https://zapada.studio/api`; tests and forks point it to another server) |
| `ZAPADA_NO_UPDATE_CHECK` | `runtime/updates.py` | Any non-empty value turns off the release check for the installation (see "New release notice") |
| `ZAPADA_LRCLIB_URL` | `lyrics/lrclib.py` | Base of the LRCLIB lyrics service (tests point it to a fake server) |
| `ZAPADA_DEVICE` | `runtime/device.py` | Processor of the engines: `auto`, `cpu` or a pinned backend (`cuda`, `rocm`, `xpu`, `mps`); the app sets it from Settings |
| `ZAPADA_SEPARATION_QUALITY`, `ZAPADA_MEMORY_PROFILE`, `ZAPADA_CPU_THREADS` | `runtime/engine_options.py` | Engine options the app sets from Settings (see "Curation", "Engine options") |
| `ZAPADA_MEGA_PASS_SIZE` | `runtime/resource_budget.py` | Heads per pass of the Mega (`separate-others`): the queue sets it when the step starts (`JobQueue._base_launch_sizes`), in manual mode to 8 and in automatic mode from the free VRAM |
| `ZAPADA_MEGA_PASS_LIMIT` | `runtime/resource_budget.py` | Most heads per pass the Mega may use while it re-plans each pass: the queue sets it only on the retry at a smaller size after running out of memory (half the widest pass of the failed run); it caps everything else. Without it the ceiling is `ZAPADA_MEGA_PASS_SIZE` (or what `ZAPADA_MEGA_PASS_CEILING_FILE` holds, whichever is more) or 8, whichever is more |
| `ZAPADA_MEGA_PASS_CEILING_FILE` | `runtime/resource_budget.py` | A file holding a whole number, the most heads per pass the queue allows the running Mega now: the queue creates it in a temporary folder of its own when the Mega starts in automatic mode on the GPU (with the start size), raises it when another AI step ends and deletes it when the Mega ends; the engine reads it before each pass (`resource_budget.mega_pass_ceiling`). A missing or unreadable file keeps the previous ceiling |
| `ZAPADA_TRACK_PARTS` | `transcription/tracks_transcription.py` | CPU parts of `transcribe-tracks` at once; the queue sets it in automatic mode (`runtime/resource_budget.py`) |
| `ZAPADA_LOW_PRIORITY` | `runtime/device.py` | `1` on the steps the queue runs on the CPU beside the AI ones (spectrograms, chords, curation, sections): the step lowers its own priority when it starts (`device.lower_priority_from_environment`) |
| `ZAPADA_GPU_LOCK` | `runtime/resource_budget.py` | GPU lock file; by default `<cache>/gpu.lock` |
| `ZAPADA_PARENT_PID` | `runtime/processes.py` | Process id of the app, passed to every CLI step it launches; the step removes it from its environment and ends when the app ends |
| `ZAPADA_ENGINE_PYTHON` | `runtime/engines.py` | Interpreter the engine scripts run with; by default the app's own Python |
| `ZAPADA_ENGINE_MANIFESTS` | `runtime/engine_setup.py` | Folder of the AI engine manifests (tests and development); by default the bundle's `share/engines` |
| `ZAPADA_BUNDLE_DIR` | `runtime/bundle.py` | Install folder, exported by the native launcher of the installed app (`python/`, `app/src/`, `app/engines/`, `bin/`, `lib/`, `share/`); without it (a checkout) nothing is redirected |
| `ZAPADA_LIBSFIZZ` and the other `ZAPADA_LIB*` | `runtime/bundle.py`, `runtime/installers.py` | Path of a shared library the app opens with ctypes; the installed app points them to its `lib/` |
| `ZAPADA_AUDIO_DEVICE` | `audio/audio_output.py`, `app/player/mpv_video.py` | Audio output: empty means the system default, `null` no output (tests), otherwise a PortAudio device name |
| `ZAPADA_MUSESCORE_BIN` | `runtime/addons.py` | MuseScore 4 executable (see [omr.md](omr.md)) |
| `ZAPADA_OPENUTAU_DIR` | `runtime/addons.py` | Folder of an OpenUtau-Chiaki command line (`OpenUtau.Cli`, with the voice in `Singers/Chiaki`) used instead of the installed add-on (see "Sung lyrics") |
| `ZAPADA_OMR_PDF_DPI` | `engines/omr` | Resolution a PDF is rasterized at before the score engine (300 by default) |
| `ZAPADA_RENDER_PARTS`, `ZAPADA_PIANO_SFZ` | `audio/` | Parts rendered at once, and the SFZ of the open piano (see [app.md](app.md)) |
| `ZAPADA_UPDATE_*` | `runtime/update_install.py` | Values handed to the update installer process (see "New release notice") |
| `ZAPADA_RELEASES_URL` | `packaging/install/install-*.sh` | Base the one-line installers download from (by default the latest GitHub release) |

Default values on each system (given by `platformdirs`; each system names the folder as it usually does: lowercase with a hyphen on Linux, the product name on Windows and macOS):

| System | Application folder | Data (`data`) | Configuration (`config.toml`) | Cache (`cache`) | Library (`library`) |
|---|---|---|---|---|---|
| Linux | `zapada-studio` | `~/.local/share/zapada-studio` | `~/.config/zapada-studio` | `~/.cache/zapada-studio` | `~/Documents/Zapada Studio` |
| Windows | `Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio\Cache` | `%USERPROFILE%\Documents\Zapada Studio` |
| macOS | `Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Caches/Zapada Studio` | `~/Documents/Zapada Studio` |

On Linux the documents folder follows `XDG_DOCUMENTS_DIR` if it is set. `bin` and `lib` hang from the data folder (`<data>/bin`, `<data>/lib`) on all three systems.

The derived keys (`projects`, `quick`, `sounds`, `piano`, `models`...) follow the location they hang from: changing `library` moves `projects` and `quick` unless they are set. The engines run in separate processes: the process that launches them passes each location already resolved in its `ZAPADA_*` variable (and `HF_HOME` and `TORCH_HOME`, unless the environment already brings its own), so they read the same configuration without reading the file.

## AI engine of the installed app

**Windows bundle size.** The MSI pays for every file it installs, so `scripts/build-bundle.py` (`prune_windows`, `zip_modules`) leaves out the Tcl/Tk files, pip, the tests of every package, the Qt Quick and QML libraries nobody imports, the type stubs, the C headers and import libraries and the Verovio fonts that are never selected (it keeps Bravura and Leipzig), and puts the standard library in `python/python312.zip` (only `Lib/os.py` stays loose, it marks the folder as the standard library) and every package made only of `.py` files in `python/Lib/site-packages/zapada-packages.zip`, which `zapada-app.pth` adds to `sys.path`. Extension modules, Qt plugins, data files, the packages that read their own files by path (`ZIP_EXCLUDED_PACKAGES`) and every `.dist-info` stay as files. The archives hold the sources and their bytecode uncompressed (the MSI cabinets compress them). The build starts the bundled Python after zipping and fails if the layout does not import. The cabinet compression stays at `high`: measured on a throttled Windows 11 VM (6 vCPUs at 66%, Defender on), `medium`, `low` and `none` did not install faster than `high` (the install is bound by creating and scanning the 8183 files, not by decompressing), while `low` makes the MSI 58 MB bigger and `none` 840 MB bigger.

The installed app (AppImage, `.app` or MSI) does not bring PyTorch: on the first start it downloads the AI engine for the machine (`install-engines`, `zapada.runtime.engine_setup`). In a development copy none of this exists and everything comes from the `.venv`.

The same window leaves the rest of the first song's downloads ready (`zapada.runtime.first_start_downloads`), as one step (`download-models`) with one total: every model of `separation_models.json` except those marked `on_demand` (each in the folder its engine reads it from: `models` for the separation and transcription ones, `<torch_home>/beat_this` for Beat This; an `on_demand` one, the percussion sound classifier, is downloaded by the first step that needs it, and if it cannot be, that step fails with `model-download`), Whisper large-v3 (`zapada.runtime.whisper_model`: the `Systran/faster-whisper-large-v3` repository at a pinned revision, with the sha256 of each file, in the plain folder `<hf_home>/faster-whisper-large-v3--<revision>` that the lyrics engine hands to WhisperX, so it never reaches the network), the lyrics alignment model of the interface language and the English one (`align_models`), the MuseScore and Audiveris add-ons of the system (`addons`, with the Audiveris tessdata) and the sound packs the person chose in the window (`--sounds`; `sound_downloads`: the files of each pack, from VSCO 2 CE, VCSL, MTG SoloSax and the other libraries listed in `sound_libraries.json` with their sha256, size and URL at a pinned commit, written into the `sounds` folder at the same relative path the SFZ table reads). No pack comes down unless it is chosen: the others come with `zapada-studio install-sounds <pack>`, which the app queues from the offer notice or from Settings and which reports one step, `download-sounds`, with the bytes of the files still missing. The models and Whisper are required: if one fails, the installation fails and the next start continues it. An alignment model, an add-on or a sound pack that fails does not fail it: the engine stays usable, the failure goes to `failed_downloads` of `state.json` and the window names it. Every file is skipped when it is already there and verified.

`install-engines [--variant V] [--languages es,en] [--sounds pack,...] [--top-up] [--plan]`: `--languages` are the interface languages (the app passes the setting, or the system's when it follows it); English is always added. `--sounds` lists the ids of the sound packs to download after everything else (the packs of `install-sounds`); an unknown id is refused. The `--plan` counts them in `download_bytes` only when they are listed. With `--top-up` (an app whose engine is installed for the manifest it brings) only the downloads of that step run: nothing of the engine is reinstalled, and `--plan` prints `{ "mode": "top-up", "download_bytes", "installed_bytes", "disk_bytes", "free_bytes", "has_space" }` (the installation one has `"mode": "install"`, the card and `"is_update"`, true when it updates an installed engine and counts only the changed wheels). Both count everything pending in `download_bytes`.

Only one process installs at a time: `install-engines` takes the lock `<engines>/.install.lock` (`filelock`) before downloading or installing, a second one prints that it waits and, once it gets the lock, leaves if the first one finished the job. The wheels download several at a time (up to 6 files, and no more than 24 connections in the whole process, largest file first), each with its `.part` that resumes and its sha256; `download-engine` and `download-models` send a `downloads` subject with the files in flight.

Every job of the queue (each step of a work, the import and `install-engines`) writes a readable log in `<logs>/<stage>-<YYYYmmdd-HHMMSS>.log` (`-2`, `-3` when two runs of a step start in the same second; the 10 newest of each step are kept): the command, the output of the process, each step starting, ending or failing, the downloads in flight, the progress every 10 seconds, the free VRAM and RAM and the expected peak when it starts, runs out of memory or waits for memory, and how the job ended. A job retried after running out of memory keeps writing to the same file. The first start window shows the path of the `install-engines` log when the job fails.

`engines` folder (see the locations table):

- `site-packages/`: the engine's packages (`uv pip install --target`, without an index or network). It goes last in the app's `sys.path` and in the engines' `PYTHONPATH` (`zapada.runtime.engine_environment`).
- `site-packages.partial/`, `site-packages.staging/`, `site-packages.old/`: only while it installs. `partial` is the new engine being built (a full install, or the live one with the update applied), `staging` the changed wheels of an update before they are moved into it, and `old` the previous engine during the swap (an interruption between the two renames is undone at the next start).
- `wheels/`: the wheels while they download (`<wheel>.part` is resumed); deleted at the end.
- `state.json`: `{ "version": 1, "status": "installed", "variant": "cuda", "backend": "cuda", "gpu_name": "NVIDIA GeForce RTX 3070", "driver": "620.73.04", "gfx": "", "fallback_reason": "", "fallback_detail": "", "manifest_sha256": "...", "python": "3.12", "device": "cuda", "wheels": [{ "filename": "torch-2.9.1+cu128-cp312-cp312-win_amd64.whl", "sha256": "..." }], "failed_downloads": [{ "kind": "addon", "name": "musescore", "code": "model-download" }] }`. `wheels` lists the wheels the live `site-packages` was installed from, with the sha256 of the manifest; it is written right after each swap (also while `status` is still `incomplete`) and left out while it is not known. `python` is the version of the Python that installed them. `failed_downloads` (optional) lists the optional downloads (`kind` `align` with the language in `name`, `addon` or `sound`) that could not be downloaded at the last start; they are tried again at the next one. `status` is `incomplete` while it installs (the next start runs the installation again). `variant` is the installed manifest (`cpu`, `cuda`, `cuda13`, `rocm`, `xpu` or `mps`). `fallback_reason` says why the CPU was chosen when there is a card: `old-driver`, `old-gpu`, `no-kfd-access`, `unsupported-gfx` (an AMD family without a wheel, or a device id `gpu_probe` does not know), `unsupported-intel` (Intel graphics that are not Arc) (decided by `gpu_probe` before downloading) or `check-failed` (the card did not answer `check-engines`; the text stays in `fallback_detail`). If `manifest_sha256` does not match the manifest the app brings (a new version), the engine is updated wheel by wheel (`zapada.runtime.engine_delta`): a wheel whose filename and sha256 are in `wheels` stays as it is; a new or changed one (same filename, other sha256) is downloaded and installed; one the manifest no longer lists, and the old version of a changed one, is uninstalled by its `RECORD`. A manifest that changes only its metadata (`lock_sha256`, `download_size`) downloads nothing: the app records the new `manifest_sha256` and `wheels` at start. Another `variant` or `python` is installed in full. A `state.json` without `wheels` (written by 0.3.3 or before) is read from the `.dist-info` folders of `site-packages`: the wheel filename uv recorded in `direct_url.json`, and every file of its `RECORD` present with its size; as the sha256 is not there, only the wheels CI builds from source and every release publishes again with other bytes under the same filename (those served from the release itself) are installed again. The update is built in `site-packages.partial` from hard links to the live files (a copy on a file system without them), so the live engine is never written until the swap.

Engine manifest (`<installation>/share/engines/<system>-<variant>.json`, built by `scripts/build-engine-manifests.py` from `uv.lock`): `{ "format": 1, "platform": "linux", "variant": "cuda", "python": "3.12", "lock_sha256": "...", "download_size": 3770000000, "wheels": [{ "name", "version", "filename", "url", "sha256", "size", "gfx" }] }`. It lists the wheels of the `engines` extra plus the variant's, without the packages the app already brings. `gfx` is only in the wheels of one AMD GPU family (`rocm-sdk-device-gfx1100`, and on Windows `amd-torch-device-gfx1100` and `amd-torchvision-device-gfx1100`) or of a group of families (`amd-torch-device-gfx110x`: `gfx110x` covers gfx1100 to gfx110f, `gfx12-0` covers gfx1200 to gfx120f): only the card's family and its group are downloaded. Manifests: `linux-cpu`, `linux-cuda`, `linux-cuda13`, `linux-rocm`, `linux-xpu`, `win32-cpu`, `win32-cuda`, `win32-cuda13`, `win32-rocm` (AMD's ROCm 10.2 build), `win32-xpu` and `darwin-mps`.

1-click add-ons (`install-addon`, `zapada.runtime.addons`): each one in `<vendor>/<addon>/` with `addon.json` = `{ "addon": "audiveris", "version": "5.11.0", "executable": "bin/Audiveris" }` (the executable, relative to that folder). OpenUtau-Chiaki (`openutau`, the command line with the CHiAKi voice in `Singers/Chiaki`) is not downloaded at the first start: only when the person asks for the sung lyrics and accepts the voice's terms, which `install-addon openutau --accept-terms` records as `"terms_accepted": "2026-12-07"` (the date of the accepted terms); without `--accept-terms` it fails with `addon-terms-not-accepted`. Its packages are the official OpenUtau-Chiaki 1.2.1 releases: the command line `.tar.gz` on Linux, the portable `.zip` on Windows (its `current/` folder) and the full `.nupkg` (a zip) on macOS Apple Silicon (its `lib/app/Contents/MacOS/` folder), each checked by SHA-256. The full Audiveris tessdata goes in `<vendor>/tessdata/eng.traineddata`. A development copy also reads `engines/omr/vendor/` (ignored by git).

## New release notice

The installed app reads, on start and once a day, `latest.json`, a file each release publishes next to its installers on GitHub Releases (`zapada.project.LATEST_RELEASE_URL`, `zapada.runtime.updates`). It sends nothing about the machine. Format (written by `scripts/write-latest-json.py`): `{ "version": "1.2.0", "page": "<release page>", "notes": "<what changed, from CHANGELOG.md>", "notes_by_language": { "es": "<the same notes in Spanish>", "pt_BR": "...", ... }, "assets": { "linux-x86_64": { "key": "linux-x86_64", "url", "sha256", "size" }, "windows-x86_64": {...}, "macos-arm64": {...} } }`, with each installer on its own line because the one-line installers (`install-linux.sh`, `install-macos.sh`) read it with `grep` and `sed`. `notes` (written by `scripts/extract-release-notes.py` from the version's section of `CHANGELOG.md`, which is also the body of the GitHub release; the release fails if the section is missing) is covered by the signature, and the update card shows it as "What's new". `notes_by_language` (code to Markdown, covered by the signature too) holds the same notes translated into each of the 31 languages of `zapada.runtime.translation_languages`, with the codes of the `.ts` catalogs (`es`, `pt_BR`, `zh_CN`...); they are the files `release-notes/<version>/<code>.md` of the repository, which `scripts/write-latest-json.py` reads. English is the source and stays in `CHANGELOG.md` (the `notes` field). The card shows the notes of the interface language: the exact code (`pt_BR`), then its base language (`pt`), then `notes` in English (`updates.pick_notes`). A release whose version lacks the file of any of the 31 languages is not built: `scripts/check-release-version.py` (first step of every installer build) and `scripts/write-latest-json.py` fail and write nothing (`zapada.runtime.release_notes`). If the version is higher and there is an installer for the system, it offers "Update" (downloads and installs it, below) or, for an installation that cannot replace itself, "Download", which opens the release page.

Next to it the release publishes `latest.json.sig`: one line with the base64 of the Ed25519 signature (64 bytes, RFC 8032) of the exact bytes of `latest.json`. `scripts/sign-latest-json.py` writes it in the release workflow with the private key of the repository secret `ZAPADA_UPDATE_SIGNING_KEY` (base64 of a 32 byte seed, made once by `scripts/generate-update-key.py`) and checks it against `UPDATE_PUBLIC_KEY` of `zapada.project`, the public key embedded in the app. The app verifies it with `zapada.runtime.ed25519` (plain Python). An update whose signature is missing, malformed or wrong is only announced ("Download" opens the release page) and never installed by the app; with no embedded key nothing is accepted.

Settings (QSettings): `updates/check_automatically` (default true; when the key is missing and the old `updates/mode` is `off`, false), `updates/install_automatically` (default false) and `updates/skipped_version` (empty or the version of the last "Skip this version"; a release not newer than it is not offered or installed by the automatic check, while a manual check always reports it). The check only asks; nothing is downloaded until "Update" is clicked in the update card, or when `install_automatically` is on, where the installer of the system is downloaded from the signed `latest.json` into `<cache>/updates/` (size and sha256 checked, older installers there deleted) with no announcement, and the restart card appears. The download can be cancelled; its `.part` file stays to resume. If "Restart now" is not clicked, the update is applied when the app quits; size and sha256 are checked again right before applying. Only an installed bundle updates itself (the AppImage in `$APPIMAGE`, the per-user MSI, the macOS `.app`); a checkout, an installation by the system package manager or `ZAPADA_NO_UPDATE_CHECK` never install. The `.deb` and `.rpm` carry a file `system-package` ("apt" or "dnf") in the install folder (`/opt/zapada-studio`); with it the app only announces the new version, without an Update button, and says that the system's package manager updates it (`update_install.system_package_manager`). What each system does after the app ends (`zapada.runtime.update_install`):

- An update is never silent. "Restart now" opens a window that checks the installer and then says what happens next ("Zapada Studio will close now, install version X and open again") before the app closes; each system then shows its own progress.
- Linux: the running AppImage file is replaced by an atomic rename of the new one (copied next to it, mode 755) while the app is still open; if the person restarted, a shell waits for the app and starts the new file.
- Windows: a hidden PowerShell (started with `-EncodedCommand`, no script file, so the execution policy and quoting cannot get in the way; the values travel in `ZAPADA_UPDATE_*` environment variables) waits for the app, runs `msiexec /i "<file>" /passive /norestart /L*v "<log>"` (the per-user MSI upgrades the installation in place; `/passive` shows msiexec's progress bar and asks nothing; error 1618, another installation running, is retried every 10 s up to 12 times) and starts `Zapada Studio.exe` again if the person restarted, also when the installation failed (the old app). The app's Job Object allows this process to break away; if it does not, the process starts inside it instead of not starting.
- macOS: a shell waits for the app, shows a window with the text "Installing the update" (`osascript`), mounts the dmg read-only with `hdiutil`, copies its `.app` next to the installed one with `ditto`, swaps the names (the old one comes back if a step fails), detaches the image and opens the app if the person restarted.
- Logs and failures: every step is appended to `<logs>/update-<installer name>.log`; msiexec's verbose log is `<logs>/update-<installer name>-installer.log`. A failed installation writes `<logs>/update-result.json` (`{"status": "failed", "version", "reason", "exit_code" (Windows), "log"}`); the next start tells it once (a notice with "Show the log") and deletes the file. A successful one deletes it.

## Work folder

Each work with a project lives in `<projects>/<Name of the work>/` (example: `<projects>/Artist - Work/`), where `<projects>` is the `projects` location (above). A quick work (without a project) lives in `<quick>/<id>/` (location `quick`) with the same structure; "Convert to project" moves it whole to `<projects>/<name>/`.

```
<work>/
  Video/original.mkv            Original in maximum quality (video + audio without re-encoding); original.<extension>
                                for an audio, MIDI or score work ("Kinds of work")
  Video/.download/, .info.json  Streams and metadata of a download in progress (deleted when it ends)
  Transcription/
    work.json                   Metadata of the work (below)
    markers.json                Markers and loops, edited by the app
    view.json                   View settings of the work (below)
    audio.wav                   16-bit PCM, 44.1 kHz, stereo, aligned with t=0 of the video
    midi/<source>.mid           MIDI per source: audio, piano-stem, omr, notation, midi
    midi/<source>.notes.json    The same notes in JSON for the app
    midi/track-<track>.notes.json  Notes of a separated track, transcribed on request (below)
    midi/tracks.json            Manifest of the transcribed tracks (below)
    midi/<source>.hands.json    Hand split per note, if it was separated
    midi/track-<track>.<engine>.candidates.json  Candidates of a track (below)
    midi/renders/               Rendered audio of the parts (below)
    score/<source>.musicxml     Score (a draft if it comes from a transcription)
    score/<source>.pdf
    score/<source>.parts.json   Parts of the full score (below)
    score/<source>.tempo.json   Tempo map the draft was built with (below)
    score/<source>.sync.json    Anchors that sync the score with the audio (below)
    score/<source>.report.json  Report of the score import (below)
    stems/<track>.flac          Tracks separated per instrument (below)
    stems/stems.json            Manifest of the tracks (below)
    stems/curation.json         Curation of the 6 tracks and of "other" (below); stems/heads, folded and lines keep their tracks
    lyrics/lyrics.json          Timed lyrics (below); lyrics/provided.json, lyrics pasted or brought from another source
    singing/lead_vocals.flac    The lyrics sung by the synthetic voice over the lead vocals notes, on request (below)
    singing/lead_vocals.json    How that sung track was made (below)
    annotations.json            Annotations of the work (below)
    analysis/beats.json         Beats and downbeats of the song (Beat This): metronome, bar lines, MIDI tempo, score
    analysis/cqt.json           Index of the CQT spectrogram for the app
    analysis/cqt-NNN.png        Spectrogram tiles
    analysis/chords.json        Chords of the audio (below)
    analysis/structure.json     Sections of the song (below)
    analysis/thumb.jpg          Library thumbnail (app cache, below)
    analysis/peaks/<track>.npz  Waveform peaks of each track for the multitrack view (app cache, below)
    analysis/tracks/<track>/    Spectrogram of a separated track, on request: cqt.json and tiles (below)
    steps/<step>.json           Version and engine of the step that made each output (below)
    backups/<date>-<step>/      Copies of what a step redone from the app replaced (below)
    .<file>.lock                Inter-process lock of work.json and midi/tracks.json (below, "Writes")
```

The folder and file names `Transcription`, `work.json` and `Video` are part of the format.

Readers resolve every stored path with `zapada.works.work.resolve_work_path`, which also accepts backslashes.

### Writes

Everything written to the work folder (and the exports to the folder the person chooses) goes through `zapada.files`: the content goes to a hidden temporary file in the same folder, `.<name>.<8 random hex>.part<extension>`, with `fsync`, and is renamed over the destination only once it finishes well; an error or an interruption (SIGTERM, SIGBREAK on Windows) deletes the temporary file and leaves the previous file as it was. The random name keeps 2 processes from sharing a temporary file. On Windows, where a file another handle holds for a moment (an antivirus, a file watcher) cannot be replaced, the rename is retried for up to 2 seconds before the write fails. A temporary file left by an abrupt interruption is never read and the `.zapada` package does not carry it.

`work.json` has a single owner, `zapada.works.work`: `read_work_document` reads it and validates that it is a JSON object (if not, `work-file-unreadable`; without the file, an empty document) and `update_work_document` reads it, applies the change and writes it with the lock `Transcription/.work.json.lock` held (`filelock`), so that the app (mixer, edit work, lyrics language) and the steps (`fetch`) do not overwrite each other's changes. `midi/tracks.json` is updated the same way with `.tracks.json.lock`. The locks are empty files that stay in the folder; the package does not carry them.

Editing proxy (can be regenerated, no backup): `<proxies>/<id>-<path>-720-intra.mp4` (location `proxies`), with the same `<id>-<path>` prefix as the Optimize proxy (`work.mix_proxy_owner`: two works with the same `id` never share it; a `work.json` without `proxy`, such as one imported from a package, gets a new one the next time `fetch` runs), all-intra H.264 (`-g 1 -bf 0`; NVENC with the `ll` tune, because `hq` rejects a 1-frame group), 720p, `+faststart`, original audio copied when it is Opus, AAC, MP3, AC-3, E-AC-3, FLAC or ALAC (any other codec becomes AAC at 192 kbit/s). The app plays it (libmpv). It is optional: if no H.264 encoder works here (`video-encoder-missing`) or the encode fails, `fetch` skips the `proxy` step with the reason `proxy-skipped`, still writes `work.json` with `"proxy": ""` and the app plays the original video; running `fetch` again makes the proxy and fills the field, redoing nothing else.

Every path in `work.json` and `midi/tracks.json` that points inside the work is relative to the work folder, with forward slashes on every system (`zapada.works.work.relative_work_path`); the proxy goes with an absolute path.

## work.json

```json
{
  "version": 1,
  "id": "abc123XYZ_0",
  "title": "Artist - Work",
  "artist": "",
  "source_url": "https://www.youtube.com/watch?v=abc123XYZ_0",
  "uploader": "Example channel",
  "kind": "video",
  "duration": 586.0,
  "fps": 25.0,
  "width": 1920,
  "height": 1080,
  "original": "Video/original.mkv",
  "proxy": "/path/to/proxies/abc123XYZ_0-1a2b3c4d5e-720-intra.mp4",
  "audio": "Transcription/audio.wav",
  "created": "2026-11-26T01:48:00-03:00"
}
```

`opened` (optional, local date in ISO 8601 with a zone, like `created`): when the app last opened the work (`library.record_work_opened`, written each time a work is opened). The library's "Recently opened" order reads it; a work without it counts as never opened. Redoing `fetch` keeps it.

`lyrics_language` (optional) sets the language of the lyrics with a Whisper code ("es", "en"; the list is in `zapada.lyrics.language.WHISPER_LANGUAGES`); without it, Whisper detects the language. The `lyrics` stage reads it (docs/formats.md, "Lyrics") and the selector of the Work panel writes it (`pipeline.record_lyrics_language`). The `lyrics` stage becomes out of date if `lyrics.json` does not match this value: a set language other than the `language` of the lyrics, or the key missing for lyrics with `language_source: fixed`. Setting the language that had been detected does not make it out of date.

`is_video_wanted`, `is_lyrics_wanted` and `is_others_separation_wanted` (optional, booleans, `true` if missing) record what was asked to be processed on import ("New work" dialog), so that running the missing steps, "Recreate" and "Separate instruments" respect the choice without asking again. `fetch` writes them (`zapada-studio fetch <source> <work> [--audio-only] [--no-lyrics] [--others-on-demand]`, only the `false` ones) and `pipeline.stage_arguments` forwards them when `fetch` is redone.
- `is_video_wanted: false` (flag `--audio-only`): a source with video is imported as an audio-only work. The video is not downloaded, neither the proxy nor the video thumbnail is generated, `kind` is `audio` and `proxy` stays empty. A URL downloads only the audio (`Video/original.<audio ext>`); a local video file copies its audio track without re-encoding to `Video/original.mka`. To get the video later the work has to be recreated with the video.
- `is_lyrics_wanted: false` (flag `--no-lyrics`): the `lyrics` step is not queued on import, nor when running the missing steps (`StageState.is_declined`), nor in "Separate instruments". It stays available in the Work panel like any missing step: asking for it does not change the record. It does not apply to a MIDI or a score (there is no recording) nor to a work whose curation discarded the vocals.
- `is_others_separation_wanted: false` (flag `--others-on-demand`): the separation of "other" (`separate-others`) is left on demand, the same way: not queued on import, nor when running the missing steps, nor in "Separate instruments", and the Work panel lists it as "On demand" (`StepReport.is_on_demand`). The app writes it only on the processor when the setting "Split the background mix at import" is off (docs/app.md). The steps that read the tracks do not wait for it: `transcribe-tracks` is done without the units of "other" and runs again, with `analyze-tracks`, `chords` and `structure`, when the person runs the separation by hand.

`artist` (text, empty if the site does not give it): the artist of the yt-dlp entry (`artist`, otherwise `artists` joined with a comma, otherwise `creator`; never the channel or the `uploader`, which go separately). With an artist and `track` in the entry, `title` is the `track` (so a SoundCloud or Bandcamp song is named after its song and not after the page). The name the person types on import wins over the site's title. The "Edit work" dialog changes title and artist (`library.rename_work`); a work without `artist` reads as empty.

`track_names` (optional): the names the person gave the tracks (Rename in the Tracks panel row or the multitrack lane menu, or a double click on the name), by track key (any node of the tree: a stem, a unit of Other, a line, a drum piece, a percussion track or a group); `zapada.works.track_names` reads and writes it (`record_track_name`, with the work.json lock). `instrument` is the catalog instrument the person chose from the suggestions (or typed whole), `null` for a text of their own; `name` is its English name, or the text as typed:

```json
"track_names": {
  "drums": {"name": "Congas", "instrument": "congas"},
  "other/strings": {"name": "Violin of the second verse", "instrument": null}
}
```

The name replaces the one the track tree gives the node everywhere (Tracks panel, lanes, viewer header, Part menu, exports, score part names). A catalog instrument also sets the part's sheet (`parts.with_chosen_instrument`: the default MIDI sound, the viewer and the engine of its notes); a single unpitched percussion instrument (congas, bongos, cajon, timbales, bombo legüero) is read and transcribed as `percussion`. The parts derived from another one (a drum piece, a percussion track) keep their sheet and change only name and icon. A text of one's own changes only the name. An entry that cannot be read is skipped with a warning, and an instrument the catalog does not have keeps only its name. Restoring the original name removes the entry (and the block when it is left empty). It never rewrites `stems.json`, `curation.json` or `tracks.json`; a new engine makes the notes outdated (see "Notes of every track").

`id` is the id of the video on its site (YouTube or another yt-dlp site), `spotify-<track id>` for a Spotify song, or a slug of the file name if the source is local.

Redoing `fetch` (`--force`) only updates what the import produces (`version`, `id`, `source_url`, `uploader`, `duration`, `fps`, `width`, `height`, `kind`, `original`, `proxy`, `audio`) and keeps the rest (`title`, `artist`, `created`, `opened`, `mix`, `lyrics_language`, `track_names`, `is_*_wanted`). An `work.json` that cannot be read is replaced whole (redoing `fetch` is how it is repaired; the step has already saved the copy in `backups/`).

### Works without separated tracks

A recording without `stems.json` has no notes: they are transcribed per track, so its separation stages and
`transcribe-tracks` are pending until they run ("Separate instruments" queues them). A separated work lists its tracks and
units of "other" and `transcribe-tracks` reads them. Notes of the mix from older versions (`midi/audio.notes.json`, the
`audio` source of the removed `transcribe-audio` step) are no longer read: such a work shows `transcribe-tracks` as
missing.

### Solo instrument

A separated work is of a solo instrument when a single part has sound, or when one part carries almost the whole mix
and the others only leak (rule and measurements in docs/app.md, "Instrument separation and solo instrument";
`zapada.works.parts.solo_part`, read from `stems.json`, `curation.json` and `midi/tracks.json`, nothing is stored for
it). That part is transcribed from `audio.wav` instead of its separated track:

- a piano, with Transkun through `transcribe-tracks`, which runs `transcribe-piano-stem --audio mix`: its notes keep
  the `piano-stem` source (`midi/piano-stem.notes.json`, `midi/piano-stem.mid`);
- any other instrument, with its family's engine through `transcribe-tracks` or `transcribe-track`: its notes keep the
  usual `track-<track>` files and its entry in `tracks.json` records the origin `mix` (see "Notes per track").

`transcribe-tracks` transcribes only that part, and is done when its notes exist. A drum kit keeps its DrumSep pieces.

### Separated tracks (`Transcription/stems/`)

Five stages write to this folder, in this order (`pipeline.SEPARATION_STAGES`), in every recording; `stems.json` is the only list of the BS-Roformer-SW, vocals and drums tracks, and `curation.json` says which ones stay and what was found in "other":

- `separate-stems` writes one FLAC track per instrument (BS-Roformer-SW on the whole audio) and `stems.json`, which is written at the end and atomically: its presence is what marks the stage as done.
- `curate-stems` (needs `separate-stems`; CPU, a few seconds) measures the 6 tracks against the mix (`audio.wav`), saves their envelopes in `features.npz`, decides which ones go to Discarded (empty or leakage, see "Curation") and, if the drums stayed, whether they are a drum kit or orchestral percussion (EfficientAT, see below). It writes the SW part of `curation.json` (atomically, under its lock). Done when `features.npz` and `curation.json` are not older than the 6 SW tracks.
- `separate-vocals` (needs `curate-stems`) separates `vocals` into lead and backing vocals with the karaoke model and adds its tracks, model and time to the same `stems.json` (to a temporary file that is renamed).
- `separate-drums` (needs `curate-stems`) separates `drums` into its 6 pieces with DrumSep. When the curation took the drums for percussion, DrumSep runs too (step `separate-percussion`) and then `name-percussion` keeps and names its tracks (see "Percussion split into tracks" below): those are added with the same names (`toms`, `hi_hat`...) and `percussion.json` says what each one holds.
- The done mark of each one is its parent track in the `"split"` list of `stems.json` (`"vocals"` or `"drums"`). If the curation discarded the parent, or the drums are doubtful without an answer, the model does not run, it stays in `skipped_models` with the reason and the parent still goes into `split`. The stage becomes pending again if that reason stops holding (the user recovered the track or answered), and also when the drums were split as a kit and are now percussion, or the other way round (`percussion.json` present or not against the verdict); the tracks of the previous split that the new one does not produce are deleted. `separate-drums` is outdated (`step-version-changed`) when `skipped_models` keeps a reason this version no longer writes: 0.3.6 and before left percussion whole with the reason `percussion`, so only those works redo the drums split, and every other step, and every work with a drum kit or without drums, stays up to date (`pipeline.is_split_from_older_version`). Redoing `separate-stems` rewrites `stems.json` without `split` and both become pending again.
- `separate-others` (needs `curate-stems`; the queue leaves it for the end, after `lyrics` and the first pass of `transcribe-tracks`) separates "other" with the 53-head Mega and writes `heads/`, `heads/features.npz`, `folded/` and the Mega part of `curation.json` (see "Curation"). If the curation discarded `other` it stays "n/a" with the reason `other-discarded`. Done when `curation.json` has the Mega part (`heads`).

"n/a" reasons of the separation (`pipeline.not_applicable_reason`): `vocals-discarded` (`separate-vocals` without vocals to separate), `drums-discarded` and `drums-doubtful` (waiting for the answer "drum kit or percussion?") for `separate-drums`, `other-discarded` and `piano-discarded` (`transcribe-piano-stem` with the piano discarded). A MIDI or score work has its notes from its file: `transcribe-tracks` and `transcribe-piano-stem` are "n/a" with `midi-notes` or `score-notes`.

Drums or percussion (`stem_curation.classify_drums`): EfficientAT `mn10_as` (AudioSet, MIT, on the CPU with 4 threads) listens to the `drums` track in 10 s windows at 32 kHz and averages the probability of 22 classes: the drum kit ones (`Drum kit`, `Snare drum`, `Bass drum`, `Hi-hat`, `Cymbal` and, for programmed drums such as 808s and drum machines, `Drum machine` and `Electronic music`), the percussion ones by style (Latin: `Wood block`, `Cowbell`, `Maraca`, `Rattle (instrument)`; orchestral: `Timpani`, `Gong`, `Tubular bells`, `Mallet percussion`, `Marimba, xylophone`, `Glockenspiel`, `Vibraphone`; hand percussion: `Tabla`, `Tambourine`, `Steelpan`) and `Silence`. AudioSet has no conga, bongo, timbales, claves or guiro: claves and agogo are heard as `Wood block`. If `Silence` exceeds 0.4 or the track is more than 60 dB below the mix, it is empty and goes to Discarded. Otherwise, it is drums if the strongest drum class is at least the strongest percussion class, and percussion if not. It is doubtful if the winner does not reach 0.02 or does not double its rival, which for a drum kit is `Timpani` alone (a real kit's rim clicks make `Wood block` nearly as likely as `Drum kit`, and the percussion beside a kit is found by its transcription) and for percussion the strongest drum class: the Tracks panel asks whether it is a drum kit or percussion (an `answer` decision on `mix/drums`). The verdict also has a style (`DrumsVerdict.style`, `StemCuration.drums_style` after the answer): a drum kit is `electronic-kit` if a programmed class beats every acoustic one and `acoustic-kit` otherwise; percussion is `latin`, `orchestral` or `hand` after the group with the strongest class (`hand` if none is heard: frame drums, djembe, cajon). Percussion is called Percussion, uses the `percussion` data entry (every sound in its own lane, see "Percussion" below) and goes through DrumSep too, whose tracks are kept and named by what they hold (below). The drum tracks are only classified if they are at -60 dB or more relative to the mix.

`transcribe-tracks` and `transcribe-piano-stem` require only `curate-stems`, and `chords` requires `curate-stems` and waits for `transcribe-tracks` (it reads the notes of the parts, but runs from the audio alone if they fail or are cancelled); `transcribe-track` of one track by hand still requires the 5. `transcribe-tracks` transcribes each part once the separation that gives its track is not pending (`pipeline.pending_separation_stages`: missing and neither "n/a" nor declined; `tracks_transcription.part_separation_stage`: the vocals family `separate-vocals`, the drum pieces `separate-drums` (the whole kit also reads `drums.flac`), "other" and its units `separate-others`, the SW tracks none); a solo work waits for all of them. It is done when no separation is pending and every part has notes made from its current audio: a part whose audio files (`tracks_transcription.job_audio_files`: `audio.wav` for a solo, the unit file, the 6 drum pieces or the track) are newer than its notes is outdated, and running the stage again transcribes only the parts that lack notes or are outdated (`--redo` all of them). The app runs the stage again after each of those separations (`pipeline.FOLLOW_UP_TRIGGERS`).

Final paths:

```
Transcription/stems/
  stems.json                  tracks of separate-stems, separate-vocals and separate-drums (version 1)
  percussion.json             DrumSep tracks of percussion drums and the lanes each one holds (separate-drums, version 2)
  <track>.flac                vocals, drums, bass, guitar, piano, other, lead_vocals, backing_vocals, kick, ...
  curation.json               curation of the 6 tracks (curate-stems) and of "other" (separate-others), version 4
  features.npz                envelopes of the 6 SW tracks (curate-stems)
  heads/features.npz          envelopes of the saved Mega heads (separate-others)
  heads/other/<head>.flac     saved Mega heads (those above -30 dB relative to "other")
  folded/<track>.flac         SW track with what was folded from "other" added (the original is not touched)
```

- Instruments (BS-Roformer-SW on the whole audio): `vocals`, `drums`, `bass`, `guitar`, `piano`, `other`.
- Vocals (karaoke model on `vocals`, only if `vocals` sounds): `lead_vocals`, `backing_vocals`.
- Drums (DrumSep on `drums`, only if `drums` sounds): `kick`, `snare`, `toms`, `hi_hat`, `ride`, `crash`. For percussion, only the ones kept by `name-percussion`.

```json
{
  "version": 1,
  "sample_rate": 44100,
  "format": "flac",
  "stems": [ { "name": "piano", "file": "piano.flac", "model": "BS-Roformer-SW.ckpt", "rms_dbfs": -27.96 } ],
  "models": { "BS-Roformer-SW.ckpt": "vocals,drums,bass,guitar,piano,other" },
  "timings_seconds": { "separate-mix": 51.2, "separate-vocals": 142.0 },
  "versions": { "audio-separator": "0.49.1" },
  "peak_vram_mb": 4107.0,
  "split": ["vocals", "drums"],
  "skipped_models": { "MDX23C-DrumSep-aufr33-jarredou.ckpt": "discarded-drums" }
}
```

`skipped_models` (model to reason) says which models of `separate-vocals` or `separate-drums` did not run: `discarded-vocals` or `discarded-drums` (the curation sent the track to Discarded) or `doubtful-drums` (EfficientAT was unsure and nobody has answered yet); that way the interface can say "no drums". `split` lists the parent tracks already split (see above). The fields `split` and `skipped_models` are optional and the format is version 1.

`percussion.json`, beside `stems.json`, exists only when `separate-drums` split the drums as percussion (it deletes it when it splits a drum kit or skips its model). It lists the kept DrumSep tracks, the loudest first, each with the lanes of `percussion_sounds.toml` it was named after: 1, 2 when it holds 2 instruments, or none ("Unidentified percussion"):

```json
{
  "version": 2,
  "tracks": [
    { "track": "toms", "lanes": ["congas"] },
    { "track": "snare", "lanes": ["cowbell", "snare"] },
    { "track": "hi_hat", "lanes": ["shaker"] },
    { "track": "crash", "lanes": [] }
  ]
}
```

A track outside the 6 DrumSep ones, more than 2 lanes or a lane the table does not have is an error (`stems-unreadable`); another version is outdated and makes `separate-drums` outdated (`format-changed`) without touching `stems.json`, so a change of this file redoes only the drums split of percussion works. Version 2 (0.3.7) has the shape of version 1: it was raised so that the works split as percussion before it name their tracks again (an instrument instead of its family, item 2 below) and transcribe them with the current rule (each hit on its attack, the open and muted congas; see the percussion entry of the transcription below). Works with a drum kit or without drums have no `percussion.json` and stay up to date.

Percussion split into tracks (`engines/separation/separate.py`, `zapada.transcription.percussion_outputs`): DrumSep was trained on drum kits, but on percussion its 6 tracks still part the instruments by register (measured on a Latin recording: the congas in `toms`, the shaker in `hi_hat`). After DrumSep, step `name-percussion` (CPU, unit `tracks`) does 3 things:

1. A track 24 dB or more below the whole `drums` (`NEAR_EMPTY_BELOW_DB`, RMS against RMS) is near empty: it is neither a track nor a file. Measured: the tracks that held an instrument were 2.5 to 21 dB below the drums on the Latin recording and 3 to 14 dB below on 2 synthetic ones; the empty ones, 26 to 50 dB below (the Latin `kick`, 31.9).
2. Each kept track is heard by the percussion classifier (the "Percussion" method below, above the floor of the whole drums: their loud hits, 90th percentile, less 30 dB, never under -60 dBFS) and every named lane with at least 12 % of its hits (`NAME_FLOOR`; the unnamed lanes, "Percussion 1", name nothing) can name it. A lane names one track only, the one where it holds the largest share: every track first takes its strongest free lane, the largest shares first; then a track takes its next free lane too unless its first one has twice its hits (`SOLE_NAME_RATIO`), and is named after both ("Claves or wood block and Cowbell", the translated pattern `{first} and {second}`). A track with no lane left is "Unidentified percussion" (numbered when there are several). A family lane that names a track ("Hand drums") gives way to one of its instruments ("Congas") when that instrument is the most likely of the family's classes for at least 60 % of the family's hits in the track (`INSTRUMENT_SHARE`; `percussion_hits.instrument_votes`) and names no other track: a DrumSep track holds one register, so a family lane in it is mostly one instrument the classifier was not sure enough of hit by hit.
3. `percussion.json` keeps the map. A drum kit stays as it was: its 6 pieces, without the file.

`rms_dbfs` is the RMS level of the track. The 6 SW tracks do not use an absolute threshold: they stay or go to Discarded according to the curation, relative to the mix (`stem_curation.is_stem_kept`, with the user's decisions). The child tracks (lead vocals, backing vocals and the 6 drum pieces) keep the -50 dBFS one (`stems.is_child_stem_audible`, `SILENT_STEM_DBFS`). `separate-stems`, `separate-vocals` and `separate-drums` need the free VRAM given by `resource_budget.py` (docs/app.md, "Resources per step"), at the start and before each pass (`separation-low-memory` if there is not enough).

### Curation (`Transcription/stems/curation.json`, version 5)

A sibling file, `curation.json`, holds the curation, apart from `stems.json`. 2 stages write it, each one its own part without touching the other, always atomically (a temporary file that is renamed) and under the lock `.curation.json.lock`, the same one the app uses when it saves a decision or curates again: `curate-stems` the SW part and `separate-others` the Mega part. If `separate-stems` is redone, `curate-stems` deletes a Mega part measured on the previous `other` (its envelopes are older than the track). A work without `curation.json` is read without that section.

SW part (`curate-stems`):

- `mix`: `{ "input_db": -14.2, "stems": [{ "key": "mix/piano", "stem": "piano", "level_db": -19.0, "file": "piano.flac" }], "discarded": [...] }`. `input_db` is the level of `audio.wav` and `level_db` that of each track relative to it. `discarded` has the same shape as the heads one (below), with `key` `mix/<track>`, `stem` `mix` and `kind` `empty` or `leak`; `thresholds` are the thresholds of the SW tracks it was curated with (their scale, below).
- `drums`: what EfficientAT heard in the drums, `{ "level_db", "model", "scores": { "Drum kit": 0.61, ..., "Electronic music": 0.05, "Timpani": 0.01, "Silence": 0.01 }, "windows": 24 }`, or `null` if the drums were more than 60 dB below the mix (not classified). The verdict (drums, percussion, empty or doubtful) is not saved: it is computed on reading with `classify_drums`, so a change of rule applies to works already curated. A curation made before `Drum machine` and `Electronic music` (step version 2) or the percussion classes (step version 3) were scored has no such scores and is judged without them (as 0) until `curate-stems` is redone.
- `sensitivity`: the sensitivity it was curated with (`normal`, `high`, `very-high` or `highest`; `normal` by default).

Mega part (`separate-others`):

- `version`: 5 (the only version read). Version 5 nests the units as a tree by the taxonomy (below) and leaves the split of a family to the reading; version 4 added `naming`, the `suggestion` of a unit and the `decline`, `split` and `join` decisions; it follows 1 directly, skipping 2 and 3 because builds before 0.3.0 wrote those values with other shapes. A file of any other version counts as outdated (`outdated-format`) and `curate-stems` and `separate-others` are redone, except a version 4 file whose measures are current: then the step only curates again from them (`recuration.upgrade_outdated_curation`, called by `curate-stems` and `separate-others` before running anything: no audio, no model, seconds of CPU). The SW part is current when `features.npz` is not older than the SW tracks; the Mega part, when `heads/features.npz` is not older than `other` (`is_mega_current`); a stale Mega part is dropped and `separate-others` runs again. The user's decisions are kept (their keys are the same heads). `separate-others` also only curates again when its record has an older step version and its Mega part is current (its versions 2 and 3 changed only the curation; 3 chooses among heads that hold the same sound with the classifier's `naming`, docs/app.md "Choosing among heads that hold the same sound").
- `source`: the `stems.json` track that was separated (`other`), its `input_db` and `extra_stems` (extra sources, development only). `checkpoint`: `model` (`mvsep_mega_model_bs_roformer_53_stems_v1.ckpt`) and `sha256`, verified before using it.
- `heads`: Mega heads saved to disk (only those above -30 dB relative to the input): `{ "key": "other/organ", "head": "organ", "stem": "other", "level_db": -5.2, "input_db": -20.1, "file": "heads/other/organ.flac" }`. The others are not written and appear in `discarded` as `empty`. -30 dB is below the empty threshold of the most permissive sensitivity (-28 dB), so everything a sensitivity can keep has its audio saved.
- `measured`: every head the Mega measured, saved or not, with `key`, `head`, `stem`, `level_db` and `input_db`: curating again starts from here.
- `units`: the tree of new tracks of "other", each node with `key` (main head), `name` (stored English name), `head`, `family`, `family_name`, `catalog`, `level_db`, `active_seconds`, `active_pct`, `doubtful` (boolean), `question` (an object, see below) and `candidates` (only if doubtful; names stored in English, the interface translates them), `aliases` (`[{ "head", "similarity" }]`, heads that sound the same), `also_in` (stems where the same instrument appears), `alternative_family` (a leaf whose family held only it and can be shown in its place, with its `subdivision`), `kind` (`track` for a leaf, `group` for a family), `group_kind` (`family` or `null`) and `children` (the nodes under it, `[]` for a leaf). The children of a family are nested by the taxonomy and disjoint: Strings holds Bowed strings and Harp, and Violin is under Bowed strings, never beside it (`curation.family_unit`). The `head` of a doubtful node is the head it is asked as: its key's head, or a family of it when the classifier does not hear the key's instrument there (`curation.assess_doubt`; a harmonica head heard as a flute is asked as `wind`, Winds). Brass and Woodwinds are never one group (`SPLIT_FAMILY_HEADS`): the curation writes Winds with every child that is not empty (Brass, Woodwinds, or an instrument whose family head was not kept), even a single one, without `minor` discards, and a cluster where Winds sounds the same as Brass or Woodwinds is named by that family. On reading (`curated_tracks`), when its children tell it apart clearly (its `subdivision.explained` reaches the split threshold) they replace it at the top level, each a family of its own split by the threshold and mode as usual, and the Winds head is listed in Discarded as `redundant`, never recovered; otherwise Winds is one track (a leaf, its children listed in Discarded as `redundant` inside it). A `split` or `join` on Winds does not apply, and a Join never joins Brass with Woodwinds. A family has `subdivision`: `{ "family": "Strings", "explained": 0.97, "shares": { "other/bowed_strings": 0.6, "other/harp": 0.37 } }`, how much of the family its direct children explain (the R² of the family's power per band against theirs) and the share of each one. Whether it shows split is not stored: it is decided on reading with the person's settings and decisions (see "Track tree"). A family whose only child would be its own sound is that child (the family goes to `discarded` as `redundant` into it). Reading a v5 tree, `curated_tracks.read_curated_tracks` turns each node into a `CuratedUnit` with its children.
- `naming`: what our track instrument classifier (`zapada-track-classifier-1.npz`, docs/licenses.md "Track instrument classifier") heard in each saved head, measured by `separate-others` right after the Mega, from `heads/<stem>/<head>.flac`: `{ "model": "zapada-track-classifier-1.npz", "tracks": { "other/wind": { "scores": { "piano": 0.01, ..., "saxophone": 0.94, ..., "woodwind": 0.97, "brass": 0.02 }, "presence": 0.92, "windows": 12, "name": { "head": "saxophone", "confidence": 0.94 } } } }`. `scores` has the 30 classes of `track_classifier.CLASSES` (24 instruments and 6 families, all heads of the taxonomy): per 3 s window the sigmoid of each class, averaged over the windows that sound (within 25 dB of the loudest and above -60 dBFS, at most 24 spread over the track) weighted by `presence` (how sure the network is that one named instrument sounds in the window, not voice, drums or noise), whose mean over the windows is `presence`. `name` is what the classifier calls the track (`track_classifier.name_track`): the instrument with the highest score that reaches its own threshold (each class has one, measured for 93 % precision on validation sounds kept out of training), else the narrowest family that reaches its threshold (`wind`, Winds, only when neither `woodwind` nor `brass` does), and none if `presence` is under 0.5 or nothing reaches its threshold; it is missing then, and when no window sounds (`scores` empty, `windows` 0). If the model could not be downloaded or verified, `naming` is `{ "model", "error": "model-download", "tracks": {} }` (the code of the error, `zapada.errors`) and the separation goes on without suggestions; redoing `separate-others` tries again. They are measures, not verdicts: curating again with another sensitivity derives the suggestions from them without listening again. A `naming` written before step version 2 (EfficientAT scores of the family heads, `"model": "mn10_as.pt"`, no `name`) is read and suggests nothing.
- `mix.naming` (in the SW part, written by `curate-stems` in its `name-stems` step, on the CPU, about 6 s): what the same classifier hears in each of the 6 tracks of the first separation, with the shape of `naming` (`{ "model", "tracks": { "mix/bass": ... } }`, the `scores`, `presence`, `windows` and `name` of each track, read by `HeadEvidence.from_naming`) plus, judged by `stem_naming.judge_stem`: `top` (the 3 classes it scores highest, `[{ "head": "double-bass", "score": 0.6435 }]`), `agrees` (`true` or `false` whether it hears what the track's name stands for, `SEPARATED_COVERS` through the taxonomy: a double bass, a bass or a bowed-strings family in `bass`; `null` for `vocals`, `drums` and `other`, which stand for no instrument the classifier knows, and for a track with fewer than 4 sounding windows or `presence` under 0.5, such as the nearly empty guitar track of a real work that gave 1 window and named it Winds with 0.87), and, when `name` has a confidence of 0.6 or more and is not the track's own head or a family of it, `suggestion` (`{ "head", "confidence" }`) with `verdict`: `refines` (an instrument the name covers: a double bass in the `bass` track, measured 0.644 against 0.03 for bass) or `disagrees` (anything else). Nothing is renamed: a `refines` suggestion makes `works.parts` transcribe the track with that instrument (`double-bass` instead of `bass-4-string`) while the person has not chosen another (`instrument_choice` stays `suggested`), and `stem_naming.doubtful_head` gives the head of a `disagrees` one, which the Tracks panel asks about: the person's answer is an `answer` decision on the track (`{ "key": "mix/piano", "action": "answer", "choice": "Bandoneon", "instrument": "bandoneon" }`, as the one of the drums), which names the track and sets its instrument. A curation.json written before `name-stems` has no `mix.naming` and suggests nothing until `curate-stems` runs again.
- `suggestion` (optional, in a node of the unit tree): `{ "head": "saxophone", "confidence": 0.94 }`, the `name` of `naming` for the node's key (`track_naming.suggest_name`). Only a node that is a whole track gets it (a leaf, `children` empty, or Winds, which is one track when its children do not tell brass from woodwind apart, rule 6 of "Track tree"; never a doubtful one), and only when the name says more than its head or something else: an instrument or a narrower family for a family track (Winds heard as a saxophone or as brass), another instrument for an instrument track (a Clarinet heard as a saxophone); never the same head or a family the head is already in. Nothing is renamed: the Tracks panel asks "Name it ...?" and the unit keeps its name until the person answers; an accepted name is stored as an `answer` decision, which `track_tree.name_of` (and the app's `track_label`) prefers to the head's name.
- `folds`: folds of "other" into an SW track, one per SW track. Each one is `{ "target": "guitar", "file": "folded/guitar.flac", "heads": ["other/electric-guitar"], "before_db": -28.8, "after_db": -27.71, "delta_db": 1.09, "gain_db": -0.18 }`. `file` is the SW track with the folded content added (the original is not touched); `heads` the heads added (the aliases of a head are not added again). `before_db` and `after_db` are the RMS level of the SW track before and after adding, and `delta_db` their difference: the added gain the app shows (for example guitar +1.1 dB or bass +0.3 dB). `gain_db` is the reduction applied afterwards to the whole written track so that its peak does not exceed 0.98 (0 if it was not needed); it does not enter `delta_db`. The absolute level of a folded head is `input_db` + `level_db` of its entry in `heads`. `curation.fold_into` does the sum.
- `discarded`: discarded heads with `kind` (`empty`, `leak`, `redundant`, `minor`), `head`, `stem`, `level_db` and `reason` as text (for example `"level -18.0 dB under the input (minimum -15 dB)"`, or `"heard as no instrument of Woodwinds"` for a child the classifier does not hear as one); `leak` and `redundant` carry `of` or `into`.
- `reference_heads`: guitar heads requested only as a hidden reference. They serve the leakage rule. Note: if the SW guitar track is silent, the curation treats them like any head.
- `question`: the question as data, never as a sentence (the interface builds the sentence in its language with the translated names of the heads): `{ "type", "head", "mixed_with" }`. `type` is `ambiguous-head` (the head `head` is in `AMBIGUOUS` and the question is which of its candidates it is), `indistinguishable-head` (the model does not tell `head` from other instruments), `unheard-head` (the model hears neither `head` nor any family of it, every one of its classes under 0.1, but another class unrelated to it at 0.25 or more, `head_evidence.is_unheard`: the unit is named `<name> (doubtful)` and its `candidates` are its own label followed by the 3 instruments the classifier scores highest, none under 0.02; a head of an `AMBIGUOUS` instrument in the same cluster takes the question as `ambiguous-head` instead, so a bandoneon in the Keyboards head next to the Accordion head asks "Accordion or bandoneon?") or `text` (`{ "type": "text", "text" }`, a free sentence shown as is). `mixed_with` lists the heads (ids) of other families that detected the same sound.
- `questions`: doubtful ones with a question and candidates, in the same format as a node of `units` without `children` (answered from the app).
- `user_decisions`: what the user decided from the Tracks panel, shared by the 2 parts. The stages do not overwrite it (a new Mega only deletes the decisions about the previous one's heads) and the app fills it with `curated_tracks.record_curation_decision` (under the lock: read, change and write to a temporary file that is renamed, without touching the rest of the file). Each decision is `{ "key": "other/viola", "action": "recover", "at": "2026-12-02T21:30:00" }`, with `key` the head or the SW track (`mix/piano`):
  - `recover` of an SW track (`mix/<track>`): it comes back as a mixer track; `remove` sends it to Discarded again. `answer` on `mix/drums` with `choice` `"Drum kit"` or `"Percussion"`, answers the drums question.
  - `recover`: a discarded one comes back as a unit of Other. It is only possible with the heads that have a file in `heads` (those above -30 dB); the others did not save audio. If its head is one of the ambiguous ones, it comes back doubtful with its question (a discarded viola asks whether it is a viola or a violin); otherwise it comes back already confirmed.
  - `remove`: a unit (or a recovered one) goes to discarded with the type `removed` ("you removed it", with no curation reason); its sound stays inside Other. Removing a family also removes its children.
  - `unfold` and `fold`: return to Other a head folded into an SW track, and fold it again (`key` is the head in `folds[].heads`).
  - `answer`: the answer to a doubtful one, with `choice` (the chosen candidate, for example `"Bandoneon"`) and `instrument` (the id of the catalog entry with that name, or `null` if the catalog does not have it). The unit takes that name, its icon and its data entry. Answering also confirms it.
  - `confirm`: the user confirmed what was found; the unit stops showing the notice.
  - `decline`: the user said No to the `suggestion` of a unit: the unit keeps its name and the question is not asked again (its own pair, `suggestion`). Yes is an `answer` with the name of the head as `choice` (`"Saxophone"`) and its first catalog entry as `instrument` (`"alto-sax"`), like choosing an instrument by hand; so is Choose another with the head picked.
  - `split` and `join`: split a track into the instruments or lines the separation found in it, and join them again into one track. With a family as `key` (`other/brass`) its children become tracks of their own (units, lanes and parts), one level: a split Strings shows Bowed strings and Harp, and Bowed strings is split or joined by its own key; Join never joins Brass with Woodwinds (Winds is never a group); with a section (a bare SW track like `backing_vocals`, or a unit like `other/trumpet`) its lines of `tracks.json` become tracks (see "Lines of a section"). A decision always wins; without one, the split mode and threshold of the settings decide (see "Track tree"). A family is never split into lines, so the key says which one it is. A family with members is offered the split, never a name `suggestion` (that one is only for a whole track).

  Suggested instrument of a unit (Play along): the one of the answer if there is one; otherwise, the data entries of its head (`curated_tracks.HEAD_INSTRUMENTS`, for example `saxophone` gives `alto-sax` and then tenor, soprano and baritone) or the catalog entry with its name. The first one is the one proposed.

  Per head, the last of each pair holds (`recover` or `remove`, `unfold` or `fold`, `split` or `join`) and the last `answer`, `confirm` and `decline`; saving a decision deletes the previous one of the same pair, so the list does not grow. An unknown action is an error (`curation-unreadable`). The decisions do not change thresholds or curate again: they are applied on reading (`curated_tracks.read_curated_tracks`), and they still hold after curating again with another sensitivity.
- `thresholds`: the thresholds it was curated with, those of its `sensitivity`.

Engine options (environment of every engine process, set by `JobQueue._start` from Settings): `ZAPADA_SPLIT_THRESHOLD` and `ZAPADA_SPLIT_MODE` (see "Track tree"); `ZAPADA_SEPARATION_QUALITY` (`fast`, `balanced` or `maximum`; missing or invalid means `maximum`) caps the overlap passes of the separation models (`fast` 1, `balanced` 2 at most, `maximum` the model's own); `ZAPADA_MEMORY_PROFILE` (`auto`, the default, or `reduced`; the Fast quality implies it) asks the GPU engines for their memory-saving way from the start, and `ZAPADA_MEGA_PASS_SIZE` is only a ceiling for the heads per pass of the Mega; `ZAPADA_CPU_THREADS` (a whole number from 1; missing, invalid or below 1 means no limit) caps the CPU threads of the engines at the available CPUs. Settings keys: `processing/separation_quality` and `processing/cpu_thread_limit` (0 means no limit), and the flag `notices/no_gpu_seen`.

Model weights: the manifest `src/zapada/runtime/separation_models.json` sets, for each file, the origin URLs, the sha256 and the size. The folder is the `models` location (`ZAPADA_SEPARATOR_MODELS`, `config.toml` or `<data>/models/separation`, see "Locations and configuration"); `ZAPADA_MEGA_MODELS` sets only the Mega 53 one. If a file is missing, the `download-model` step downloads it to `<file>.part` with 8 parallel connections, resumes what was downloaded, verifies the sha256 and only then renames it. Each run verifies by sha256 the files it uses. Mega 53: checkpoint `c62820893bbf86d4e734f966bd142d9157cfc8bb8e79e9d8f9ea553f3ff3519f`, YAML `7e198062a251587088adb91215a4f44ab59e67bd62fcc805cf54d6e7dfc51103` (the `digest` values GitHub publishes for those assets).

**Sensitivity and curating again** (`recuration.recurate_work`). The 4 levels change only the empty and leakage thresholds; the merging of redundant heads, the families and the folds do not change. The SW tracks and the Mega heads have different scales, because SW is measured against the mix and the Mega against its pass.

Mega heads (`stem_curation.thresholds_for`, `SENSITIVITY_OVERRIDES`; dB relative to "other"):

| Level | Empty (dB below the input) | Active at least | Activity floor | Leakage (containment, dB lower) |
| --- | --- | --- | --- | --- |
| `normal` (default, the usual `Thresholds()`) | -15 | 3 % | 20 dB | 0.90, 3 dB |
| `high` | -22 | 1 % | 20 dB | 0.90, 3 dB |
| `very-high` | -28 | 1 % | 28 dB | 0.90, 3 dB |
| `highest` | -28 | 1 % | 28 dB | 0.97, 6 dB |

SW tracks (`stem_curation.stem_thresholds_for`; dB relative to the mix). Measured without listening on 10 works, the real tracks are between -4 and -24 dB (a guitar at -15 and drums at -17 in a quintet, a guitar at -24 in a film work) and the clearly empty ones below -45 (-47 to -111). Normal hides little: empty only below -30 dB or with almost no activity, and leakage (the shadow of a stronger track, with the Mega thresholds of the same level) only for what is below -15 dB (`STEM_LEAK_CEILING_DB`). Each level lowers the floor and never discards a track the previous one keeps:

| Level | Empty (dB below the mix) | Active at least | Activity floor | Leakage, only below -15 dB |
| --- | --- | --- | --- | --- |
| `normal` (default) | -30 | 1 % | 40 dB | 0.90, 3 dB |
| `high` | -40 | 0.5 % | 50 dB | 0.90, 3 dB |
| `very-high` | -50 | 0.5 % | 60 dB | 0.90, 3 dB |
| `highest` | -60 | 0.5 % | 70 dB | 0.97, 6 dB |

Curating again reads `curation.json`, `stems.json` and the envelopes (`features.npz` and `heads/features.npz`: RMS every 0.1 s and power per band of each track or head, compressed float32), never the audio or a model, and writes the whole file: new units, discarded ones, questions and folds (the folds are added again in `folded/`). Extra space per work, measured with 4 min of synthetic audio: `features.npz` 495 KB (about 83 KB per track) and about 83 KB per saved Mega head in `heads/features.npz`; no extra audio.

Invariant: every processed head appears in `units` (or inside the `children` of a node, at any depth), `folds`, `questions`, `discarded` or `reference_heads`. None disappears, and none is in 2 nodes.

A `curation.json` (or a `features.npz`) that cannot be read, has another version or lacks a field is an explicit error (`curation-unreadable`): the Tracks panel goes on with the tracks of `stems.json` and says so.

**How they sound in the mixer** (`mix_state.source_gains` with `CuratedMix`). With units, `other` is not a track: its file is the residue (`CuratedMix.residue`), a hidden source that sounds with the units at their default values and is never a row, a part or a mixer key (an old `other` entry in `mix.tracks` is ignored). The units are its children for the sound (and those of a split family, children of their family: for example Brass > Trumpet; Organ). Without units, `other` is the leaf "Unidentified instruments" and sounds as its own track. A family the user did not split (`split` in `user_decisions`) is a single unit: its file sounds, and its members are neither mixer tracks nor parts. Each head is a component of "other" (the Mega applies masks to its spectrum), so the mixer uses them by difference: `other.flac` sounds with the gain of Other and each unit adds its file with the difference between its gain and its parent's (`E(unit) - E(parent)`). While all of them stay at their default value the difference is 0, the unit is not even read and the parent's file sounds, as with Vocals and Drums; muting Sax subtracts only the sax; S on a unit lets only that one sound; M on Other silences everything inside. What a family does not explain (the part of Winds that is neither trumpet nor sax) keeps sounding with the family. A family is a parent like Vocals or Drums and its children always have their own values: M on Trumpet subtracts it from Winds, S on Trumpet lets only that one sound, M on Winds silences the children, S on Winds lets the whole family sound and its volume multiplies the children's. The family's arrow only folds or unfolds the panel rows and does not change the sound. Since the gain of its file does not say how much is heard, the meter of each unit uses its total gain (its volume times its parents', `mix_state.meter_gains`). Measured on a band work: "other" minus the sax goes down from -25.9 to -27.2 dBFS, and Winds minus trumpet and sax leaves a remainder 13 dB below Winds.

Folds in the mixer: the SW track sounds with its original file and the folded head is added separately with the difference between the gain of the SW track and that of Other (with both at their value, 0: it is not read). That way muting Guitar also silences the guitar that was in "other" and muting Other does not touch it. `folded/<track>.flac` stays on disk (to listen to it or export it) but the mixer does not use it: with the separate sum there is no need to compensate its `gain_db` and, with everything at its value, one file fewer is read. The row shows `delta_db` ("+1.1 dB from Other"). A returned fold (`unfold`) leaves the head inside Other.

### Track tree (`zapada.audio.track_tree`)

The one model of the work's tracks that every surface reads (mixer, lanes, Part menu, viewers, exports, score): `track_tree.read_work_tracks(work_root, grouping)` builds it on reading from `stems.json`, `curation.json`, `tracks.json` and the person's grouping settings; nothing of it is stored. Each node is a `TrackNode` with `id` (its key, below), `kind` (`leaf` or `group`), `group_kind` (`voices`, `drum-kit`, `percussion-set`, `family` or `section`), `audio_kind` (`own`: it has a file of its own; `shared`: it sounds inside its parent's file, such as a percussion instrument of the drums), `children`, `parent`, `ancestors`, `has_notes` and `name`. Its rules:

- R1. Every detected track is a node; a process step never is: with units, the `other` stem is not a node (its residue is a hidden source, "How they sound in the mixer").
- R2. A group exists only with 2 or more children; a group left with 1 is replaced by that child.
- R3. The children of a group are disjoint by the taxonomy (see `units` in "Curation"). Brass and Woodwinds are never one group: told apart clearly (they explain Winds at least as much as the split threshold) they are 2 top-level families; otherwise there is one Winds leaf.
- R4. A family is split when its children explain at least the split threshold of it (`subdivision.explained`), level by level; otherwise it is one track. The split mode can ask first or keep it whole (below), and a `split` or `join` decision always wins.
- R5. A section (`backing_vocals`, a unit like `other/trumpet`) shows as its lines when every line is clean (`is_clean`) and the split mode is automatic; otherwise it is one track until a `split` decision.
- R6. Drums: the drum-kit verdict gives a `drum-kit` group with the DrumSep pieces present (`own`), plus, when the transcription found percussion outside the kit lanes, its instruments beside them (`shared`; in a `percussion-set` group `drums/percussion` if there are 2 or more). The percussion verdict split by DrumSep (`percussion.json`) gives a `percussion-set` group with one `own` child per kept DrumSep track, keyed by the track (`toms`), named after its lanes ("Hand drums", "Claves or wood block and Cowbell" or "Unidentified percussion") and holding them in `lanes` (an unidentified one holds an unnamed lane of its own, `percussion-<n>`, for its notes), in the order of the lanes table with the unidentified ones last; a single kept track names the drums leaf instead. Percussion not split (a map left empty because every track was near empty) gives a `percussion-set` group with one `shared` child per lane of `tracks.json` with at least `MIN_PERCUSSION_CHILD_HITS` (8) hits. A doubtful verdict, or no transcription yet, leaves the drums one leaf named by its verdict.
- R7. Top-level order: Vocals, Drums, Bass, Guitar, Piano, then the curated units of `other` in curation order.
- R8. `other` with no units is the leaf "Unidentified instruments", transcribed with no instrument (`instrument: null`).

Keys: a stem (`bass`), a DrumSep piece (`kick`), a unit (`other/<head>`), a line (`<track>~<n>`), a percussion instrument of the drums (`drums/<lane-id>`, such as `drums/hand-drums`) and the percussion beside a kit (`drums/percussion`).

Notes of a node (`track_tree.read_node_notes`): a leaf's own file (a percussion instrument, a DrumSep track of percussion or a drum piece, the drums' notes of its lane, `track_notes.derived_notes`; a node that holds a percussion `lane` keeps the notes of that lane); a group's, the union of its leaves, each note tagged with its leaf (`leaf`). The drums, transcribed as a whole, read their own notes, each tagged with the leaf that holds it (or with the drums for a lane under 8 hits).

Names (`track_tree.name_of`, a `NodeName` with `kind`, `key`, `number` and `section`; the app translates it with `track_visuals.track_label`, the exports use its `english` text). A name the person gave the node (`track_names` of work.json) wins over the rules below: a catalog instrument as a `catalog` name, a text of their own as a `typed` one shown as typed, and the node keeps the choice in `renamed`; the lines of a renamed section take its new name with their number. Otherwise: a stem by its stem name, a unit by its answer (catalog instrument or chosen name) or its stored name, a line by its section's name and its number, a percussion instrument or a DrumSep track of percussion by its lane, a drum piece by its piece, a group by its kind, and `other` with no units as "Unidentified instruments". The drums are named by the verdict: "Drum kit", "Percussion" or "Drum kit or percussion (doubtful)" (without a curation, "Drums").

Grouping settings (`zapada.separation.grouping`, environment of every engine process and Settings of the app): `ZAPADA_SPLIT_THRESHOLD`, a whole number from 0 to 100 (70 by default: the share a family's children must explain), and `ZAPADA_SPLIT_MODE`, `split-automatically` (default), `ask-once` (nothing splits by itself; the Tracks panel asks once per work, `CuratedTracks.split_question`) or `keep-together` (nothing splits by itself). A missing or invalid value means the default. Changing them re-derives the tree on reading; `parts.leaves_to_transcribe` lists the units that became leaves and have no notes yet, to queue their transcription (CPU) as a manual Split does.

### Kinds of work (`kind`)

`kind` says what the work contains; it is `video` by default.

| `kind` | Origin | `Video/original.*` | `proxy` | `width`/`height`/`fps` | Notes |
|---|---|---|---|---|---|
| `video` | URL of any yt-dlp site or a local video | `original.mkv` | proxy in the `proxies` folder | real | full pipeline |
| `audio` | a local audio (mp3, wav, flac, m4a, aac, ogg, opus, wma, aiff, alac...), an audio-only site or a Spotify song | `original.<audio extension>` | `""` | `0` | no proxy or thumbnail |
| `midi` | a local `.mid` or `.midi` | `original.mid` | `""` | `0` | the notes are imported as the `midi` source (`midi/midi.notes.json` and `midi/midi.mid`) and the audio is generated with the open piano (see "Piano sound" in docs/app.md); the audio transcription is "n/a" |
| `score` | a local score file (see below) | `original.<score extension>` | `""` | `0` | the notes come from the score as the `omr` source (printed or scanned) or `notation` (digital notation); `score/<source>.musicxml` and `score/<source>.pdf`; the audio is generated with the open piano from `midi/<source>.mid`; the audio transcription and the score draft are "n/a" |

Score extensions. Printed or scanned (Audiveris, `omr` source): `.pdf .png .jpg .jpeg .tif .tiff`. Digital notation (no recognition, `notation` source): `.musicxml .xml .mxl` (MusicXML is kept as is), `.mscz .mscx` (MuseScore 4) and `.mei .abc .krn` (music21). An `.xml` that is not MusicXML is read by music21. Each extension in the list was verified by converting a real file; `.musx`, `.mus` (MuseScore 4.7.7 does not open them), `.cap`, `.capx` and the Guitar Pro ones were left out for lack of an engine or a free sample. The MIDI files of the `notation` and `omr` sources carry the score's tempo (a constant, see below). The right hand is the first staff and the left hand the others; a score with a single staff leaves `hand` as `null`.

ffprobe decides the kind of a local file (with a real video track, not counting the cover of an mp3, it is video; otherwise, audio); the MIDI, by its extension. A Spotify song is not downloaded (it has DRM): the title, artist and duration are read from the public embed page, the track is searched on YouTube Music and YouTube, the match is chosen by duration (no live versions or remixes) and only the audio is downloaded; the work is titled "Artist - Song". A link to several songs (a Spotify album or playlist) is rejected with a clear message: only one song at a time is imported. Without any renderer (neither the open piano nor FluidSynth with a soundfont), a MIDI work still opens with its notes and a notice.

### Mixer state (`mix`)

Optional block of `work.json` with the state of this work's track mixer: volumes, M and S per track, expanded families in the list, and Play along. `mix_state.save_mix_state` writes it with `update_work_document` (with the lock and without touching the rest of the document, see "Writes"). A block with another shape (not an object, `tracks` or `your_part` are not objects, `expanded` is not a list) is `mix-state-invalid`. Without the block, the work starts with the default state. Version of this block: `1`.

```json
"mix": {
  "version": 1,
  "tracks": {
    "vocals": {"volume": 60, "muted": false, "soloed": false},
    "bass": {"volume": 100, "muted": false, "soloed": true, "pan": -30, "source": "midi"}
  },
  "expanded": ["drums", "other"],
  "your_part": {"enabled": true, "track": "other", "mode": "guide", "guide_percent": 35, "instrument": "alto-sax"}
}
```

- `tracks`: only the tracks that were changed, with the track name in `stems.json` (`vocals`, `kick`, `bass`...) or the key of a curated unit of Other (`other/saxophone`, see "Curation"). `volume` from 0 to 100 (percentage of the track's volume): an integer or a decimal of up to 4 decimals (the mixer fader goes down to -60 dB without jumps between 0 and 1 %); integers are valid. `muted` and `soloed` booleans. `eq` (optional, absent if everything is flat): equalizer of the track, `{"low": dB, "mid": dB, "mid_hz": Hz, "high": dB, "high_pass": Hz}` with lows, mids and highs from -12 to 12 dB, `mid_hz` from 200 to 5000, `high_pass` from 20 to 500 Hz (0 turns it off); what is missing takes the default and a value out of range is `mix-state-invalid`. `source` (optional, absent for `original`): what the track plays, `original` (its recording), `midi` (the MIDI audio of its part, `<track>#midi`, instead of the recording) or `sung` (its lyrics sung by the synthetic voice, `<track>#sung` from `singing/<track>.flac`, instead of the recording; only the lead vocals have one, see "Sung lyrics"); any other value is `mix-state-invalid`. A `sung` track without its sung file plays its recording. It is written only when it is not `original`, per work, and a track with nothing but `source` is kept in `tracks`. `sound` (optional, absent when empty): the id of the catalog instrument whose MIDI sound the track uses ("Change sound" in the Tracks panel, only for a track that plays MIDI), instead of the sound of its own instrument; it may be of any family (a vocal line with the piano) but, for an unpitched percussion track, only a percussion kit (`sound_choices` offers nothing else); it must be a string (any other type is `mix-state-invalid`). The render of the part (`<track>#midi`) follows it: the sound is part of the render key, so choosing another one renders that track again and only that track. A track with nothing but `sound` is kept in `tracks`. `solo_midi` (optional, absent when false): `true` when the S of a percussion instrument whose sound is inside its group's recording switched it to `midi` (it cannot sound alone from the recording); taking the S off puts it back to `original` and drops the flag, so the mix is what it was before the solo. A source the person chooses (the source button, the listening mode) drops it; any type other than a boolean is `mix-state-invalid`. `pan` (optional, default 0): pan, an integer from -100 (fully left) to 100 (fully right), 0 is the center; a file without `pan` opens centered. A child adds its pan to its parent's (clipped to ±100). With a pan other than 0 the original audio does not play: it is mixed by tracks with a constant power law (`mix_state.source_pans`). When the work opens, tracks that no longer exist (a unit that was removed) are ignored.
- `expanded`: the families open in the Tracks section (`vocals`, `drums`, `other`). It only changes what is shown. A curated family (Winds) comes unfolded and its folding is not saved.
- `your_part.enabled`: the Play along switch (off by default). `track`: the musician's track or `null`. `mode`: `silenced` (the musician's track is muted, the default; `PartMode.MUTED` in the code) or `guide` (the track plays at `guide_percent`; `PartMode.GUIDE`). `guide_percent` an integer from 5 to 50, default 20. `instrument` (optional, default `null`): the catalog instrument the musician chose when it is not the track itself (a sax that sounds inside `other`); the interface uses it to name the part and say where it sounds. It does not change the sound.
- Families: `vocals` and `drums` are parents of their children (`lead_vocals`, `backing_vocals`; `kick`, `snare`, `toms`, `hi_hat`, `ride`, `crash`). While all the children are at their default value the parent's file plays; if one changes (or is the Play along part) the children play with the parent's volume multiplied. M on the parent silences the children and S on the parent lets them play (`mix_state.source_gains`). Other is the parent of its curated units, which play by difference (see "How they sound in the mixer" in the curation).
- Lines of a section (`backing_vocals~1`, `other/trumpet~2`; see "Lines of a section"): they play by difference with their section, like a curated unit with its parent: their gain is the section's times their volume (if they, the section and the section's parents sound; S on a line lets only that line sound) and their file adds that gain minus the section's. A pan of their own adds the section's and subtracts the section separately (`#base`). Play along on a clean line silences it (or leaves it as a guide) like any track; on a line that is not clean (`is_clean` false) it silences (or leaves as a guide) the whole section and the other lines play with their MIDI audio (`<line>#midi`) at the gain they would play with, even if the recorded tracks are heard (`mix_state.line_fallback_gains`).
- Without any change that alters the sound (all the tracks at their default value and Play along off or without a chosen track) the original audio of the work (`Transcription/audio.wav`) plays through the mixer, not the sum of tracks (`mix_state.is_original_mix`).
- A value out of range, an unknown `mode` or a `version` other than `1` is an error (`mix-state-invalid`); it is not corrected silently. A work without `work.json` does not save state (`work-file-missing`).

### Optimize proxy (`<id>-<path>-mix-<key>.flac`)

The mix of the current configuration rendered to FLAC (24 bits, stereo, the tracks' sample rate) in the proxies folder (location `proxies`), as `<id>-<path>-mix-<key>.flac`: the `id` of `work.json` (or the name of the work folder, without `id`; any character other than a letter, a digit, `_`, `.` or `-` becomes `-`), the first 10 hexadecimal characters of the SHA-1 of the absolute path of the work folder (`work.mix_proxy_owner`: two works with the same `id`, imported from the same file in different folders, do not share proxies) and a key of 12 hexadecimal characters (`mix_proxy.proxy_key`: SHA-1 of the gains of each file rounded to 4 decimals, the pans that are not centered, the equalizers that are not flat, the speed, the transposition, the coupled mode and the date of `stems.json`). It lasts the work's duration divided by the speed: frame `p` of the proxy is sample `p * speed` of the work. The `mix-proxy` CPU job writes it (`zapada-studio mix-proxy <work-folder> --output <file> --speed 0.8 --pitch 0 [--coupled] --gain vocals=0.3 ...`, progress protocol with the `render-mix` step in seconds of the work) with the atomic write of `zapada.files` (a hidden temporary file renamed at the end); cancelled (SIGTERM), it deletes the temporary file. Activating a proxy deletes the others of the same work; deleting the work sends its proxies to the trash.
## Annotations (`Transcription/annotations.json`)

Text notes anchored to an instant or a range, with an author and an optional part. The app writes them (Annotations panel and the multitrack ruler) with `works/annotations.py` (atomic read and write: a temporary file plus `os.replace`). It does not exist until the first annotation.

```json
{"version": 1, "updated": "2026-12-08T10:00:00-03:00",
 "annotations": [{"id": "a-1765200000000", "start": 12.5, "end": 18.0, "text": "Watch the ending",
                  "author": "Ana", "part": "drums", "created": "...", "updated": "..."}]}
```

- `start` and `end` in seconds of the work; `end` equal to `start` is a note of an instant. `part` is the track (`track`) of the part, empty means the whole work. `id` is `a-<milliseconds>`. They are saved sorted by `start`.
- A version other than `1` is `annotations-version-unsupported`; an unreadable file, `annotations-unreadable`; one that cannot be written, `annotations-unsaveable`.

## Work package (`.zapada`)

A zip that takes a work to another machine. `zapada-studio export-work <work-folder> --format package --output work.zapada [--no-audio]` writes it (so does the "Export work package" button of the Work panel, as a queue job, with its "Include the audio" switch) and the "Import package" button of the library opens it (`works/package.py`, `export_package` and `import_package`).

- `package.json` (first entry): `{"version": 1, "title", "source_url", "includes_audio", "created", "app_version", "files"}`.
- The rest are the paths of the work folder, relative to it: all of `Transcription/` except `backups/`, `midi/renders/`, the caches of `analysis/` (everything in it but `analysis/chords.json` and `analysis/structure.json`, which go in with the user's edits), the `.tmp` files and the temporary files and locks of "Writes" (metadata, `view.json` with the mixer, `markers.json` with loops and markers, `annotations.json`, notes, lyrics, chords, structure, score and tempo). The `work.json` of the package carries an empty `proxy` (the proxy path belongs to this machine), and both it and `package.json` carry an empty `source_url` when the source was a local file (`file://`, a path of this machine).
- With audio (the default) it adds `Video/original.*`, `Transcription/audio.wav` and the separated tracks (`Transcription/stems/*.flac`); without audio the package is small and brings `stems.json` without the files.
- Importing creates the folder in `projects` with the sanitized title (if it exists it adds a number), through a staging folder and `os.replace`. Before writing anything it checks that the package has at most 100000 entries (`package-too-many-entries`) and that the sizes its entries declare, plus a margin of 256 MB, fit in the free space of the library (`package-no-space`). A package without audio leaves the work with its `source_url` and the app queues the `fetch` step to download it (not for a `file://` source); the `fetch` of a video work without `proxy` makes a new one. An entry with an absolute path or with `..` is `package-unsafe-entry` and nothing is opened; a zip without `package.json` or with another version, `package-unreadable` and `package-version-unsupported`.

## Export MIDI

`zapada-studio export-work <work-folder> --format midi|package --output <file> [--no-audio] [--part-name <track>=<name> ...] [--track <track> ...]`, queue job `export-work` (step `write-midi` or `write-package`).

- MIDI (`works/midi_export.py`): type 1, a tempo track (name of the work; the tempo of the beat map of `analysis/beats.json`, with the bars marked by hand, so that every beat of the song falls on a quarter note: a tempo event per beat whose interval changes, rounded to whole microseconds per quarter, and before the first beat the tempo of the first interval; without detected beats, one fixed tempo, the median of `score/<source>.tempo.json` or 120; and a `marker` meta event per marker) and a track per part with notes (only the `--track` ones if any are given, which the app does with the checked tracks of the Export MIDI dialog; the drums on channel 10), named by `--part-name` (the app passes the name of each part in the person's language, as its Part menu shows it) or else by the curated unit's name or the track id. Without any part with notes it is `export-no-notes`; an unreadable notes file, `export-notes-unreadable`; a destination without permission, `export-unwritable`.
- MusicXML of all the parts: it is the score's (`score/<source>.musicxml`), exported by "Export score".

## Video export (`export-video`)

An MP4 built outside the live view: H.264 or AV1 (`--format`), with the first encoder of `video_encoders.ENCODER_ORDER` that encodes a test (the graphics card's, then OpenH264 or SVT-AV1; never libx264, which is GPL), 4:2:0 BT.709 limited range, with stereo AAC audio at 192 kbit/s at the mix's sample rate and `+faststart`. The `export-video` CPU job writes it, queueable from the "Export video" dialog of the work view or on its own:

```
zapada-studio export-video <work-folder> --output work.mp4 [--orientation landscape|portrait] [--fps 30|60]
    [--viewer piano] [--viewer tablature:bass] [--split-sizes 3,2] [--roll-mode falling] [--lookahead 4]
    [--piano-sizes 300,104] [--source piano-stem] [--compare audio] [--tablature-instrument ukulele]
    [--play-along-track bass] [--layout overlay|viewers|video] [--overlay-position bottom|top|left|right]
    [--overlay-size small|medium|large] [--no-watermark] [--start 12.5] [--end 40]
    [--palette colorblind] [--high-contrast]
    [--speed 0.8] [--pitch -2] [--coupled] [--gain vocals=0.3 ... | --original-audio]
    [--format h264|av1] [--encoder <encoder>] [--workers 3] [--language es] [--karaoke current_size=32 ...] [--fine N] [--pan track=N ...] [--eq track=<json> ...]
```

- `--fine N`: fine adjustment of the transposition in semitones (decimal, 0 by default). `--pan track=N` (repeatable): pan of a track. `--eq track=<json>` (repeatable): the equalization chain of a track, in JSON (the same one `mix` saves).
- `--output`: the final MP4 (the folder is created if missing). It is written to `.<name>.part.mp4` in the same folder and renamed at the end; the intermediates `.<name>.video.mp4` (image only) and `.<name>.audio.wav` (the mix) live next to it and are deleted at the end, on failure or on cancel (SIGTERM). The app proposes `<Movies>/<title>.mp4` (the system's Movies folder) and never the root of the home folder.
- Size: `landscape` is 1920 x 1080 (the default) and `portrait` 1080 x 1920. `--fps` 30 (the default) or 60.
- Viewers (`--viewer viewer[:part]`, from 0 to 2, top to bottom, like `stage.slots` of view.json): the id of the catalog viewer and the track of the part (empty means the user's part: `--play-along-track` or the Play along one saved in `mix`, or the piano). Without `--viewer` those of view.json apply. Every catalog viewer can be exported; an id that is not a viewer is `export-viewer-unavailable`, and one that does not suit the part (the drums on the piano) is `export-viewer-unsuitable`. `--split-sizes` is the proportion of the 2 viewers (by default the one in view.json); `--piano-sizes` that of the 2 parts of the piano viewer in the order of the mode (scroll: keyboard and notes; falling: notes and keyboard; by default 104 and 300 for keyboard and notes, the app's). `--roll-mode`, `--lookahead` and `--tablature-instrument` default to what view.json has. The string, fingering, drum and voice viewers and the staff are drawn with the options of `stage.viewer_options` in view.json (data entry, tuning, capo, Written or Concert pitch, Lanes or Staff, hidden pieces, lyrics and voice curve, ...); the staff, in its Notes view with the key of `staff_key` (Pages and Strip have no offscreen frame). `--karaoke name=value` (repeatable) is the look of the karaoke, which belongs to the app and not to the work: `lines_before`, `lines_after`, `current_size` and `other_size` (integers, brought into their range) and `fill_color`, `unsung_color`, `past_color`, `upcoming_color` and `background_color` (`#rrggbb`; an invalid one changes nothing); what is missing takes the factory value. The app sends the one from its settings. `--source` and `--compare` are the piano note sources for the main part (Source and Compare); by default the first source the work has in the usual order (`piano-stem`, `audio`, `midi`).
- `--layout`: `viewers` (the default) fills the image with the viewers; `overlay` puts the original video (the proxy of `work.json` if it exists, otherwise `Video/original.*`) under the whole image, scaled without distortion and pushed away from the viewers, with the viewers in a band 88 % opaque over it; `video` is only the original video (the viewers are ignored). `overlay` and `video` on a work without video are `export-no-video`; `overlay` without viewers is the same as `video`, and `viewers` without viewers is `export-nothing-to-show`. `--overlay-position` (`bottom` by default) is the side of the band and `--overlay-size` its share of the height, or of the width on the sides (`small` 25 %, `medium` 35 %, the default, `large` 50 %); both only with `overlay`. In portrait the band goes only at the top or the bottom (`export-band-unsuitable`): on a side it would be a few hundred pixels wide. A size where some viewer would fall below its minimum readable place (`VIEWER_MINIMUM_SIZES`: piano 880 x 160 pixels, roll 480 x 160, tablature 640 x 150, the rest 320 x 120, with the share of `--split-sizes`) becomes the next size up, or Large when none is enough. The band also grows to meet the original video (its size read with ffprobe, swapped when it is rotated a quarter turn, and fitted to the image) when the video leaves more room than the share: a 16:9 video in portrait is 1080 x 606 and the band takes the other 1314 rows, so no empty strip is left between them.
- Watermark: the logo with its name (`assets/brand/png/zapada-studio-watermark.png`, 70 % opaque, 16 % of the short side wide) in the bottom right corner, or in the corner the band leaves free (top right with the band at the bottom, bottom left with it on the right). `--no-watermark` leaves it out.
- `--format`: `h264` (the default) or `av1`. `--encoder` forces one encoder of the order (`h264_nvenc`, `h264_qsv`, `h264_amf`, `h264_videotoolbox`, `libopenh264`, `av1_nvenc`, `av1_qsv`, `av1_amf`, `libsvtav1`) without the probe. If no encoder of the format works it is `video-encoder-missing` (`format`).
- Range: `--start` and `--end` in seconds of the work (by default the whole work; the app sends the A-B loop if chosen). An empty range or one outside the work is `export-range-invalid`.
- Audio: the mix with the same computation as the Optimize proxy (`MixPipeline`, the same stretcher, with `--speed`, `--pitch`, `--coupled` and the gain of each file from `mix_state.source_gains`, which already brings Play along, volumes, M and S). Without `--gain` or `--original-audio`, the gains come from the `mix` block of `work.json`; if that state is the original (`is_original_mix`) or the work has no tracks, `Transcription/audio.wav` plays through the same pipeline. A work without audio is `export-no-audio`.
- Time: frame `i` shows the instant `start + i / fps * speed` of the work (the real speed: the user's, or the one that comes from the transposition in coupled mode), so the video lasts `(end - start) / speed` and has `round(duration * fps)` frames; the audio lasts the same (it is cut or padded with silence to that length). The transposition shifts the notes of every viewer as on screen.
- Progress (protocol below): `prepare-export` (chooses the encoder, reads the parts and starts the drawing processes, indeterminate), `render-audio` (seconds of the work) and `render-frames` (`frames`) in parallel, and `mux-video` (joins image and audio, indeterminate).
- Errors: `export-no-audio`, `export-no-video`, `export-range-invalid`, `export-nothing-to-show` (no viewers or video), `export-viewer-unavailable` (`viewer`), `export-viewer-unsuitable` (`viewer`, `part`), `export-part-missing` (`part`), `export-encoder-failed` (`encoder`; detail: the end of ffmpeg's stderr), `export-band-unsuitable` (`--overlay-position` left or right in portrait), `video-encoder-missing` (`format`), `export-render-failed` (a drawing process crashed; detail: its error) and `export-write-failed` (`path`).

## Audio export (`export-audio`)

A job on request (`zapada.works.audio_export`): it writes the current mix and/or separated tracks as audio files. It adds nothing to the work folder: the output goes to the folder requested.

```
zapada-studio export-audio <work-folder> --output-dir <folder> --name <name> [--format wav|flac|mp3]
    [--mix] [--track vocals ...] [--track-name vocals=Voces ...] [--start 12.5] [--end 40] [--speed 0.8] [--pitch -2] [--fine 0.0] [--coupled]
    [--gain vocals=0.3 ... | --original-audio] [--pan guitar=-0.5 ...] [--eq bass=<json> ...]
```

- Formats (`--format`): `wav` (24-bit PCM, the default), `flac` (24 bits) and `mp3` (MPEG layer III). All stereo and at the sample rate of the work's tracks.
- Files: `--mix` writes `<folder>/<name>.<ext>` with the current mix and each `--track <track>` writes `<folder>/<name> - <track name>.<ext>`, where the track name is the one `--track-name` gives (the app passes the name it shows, in the person's language) or else the track id; 2 tracks with the same name keep apart with the id in parentheses. A track is any key of the mixer's sources: a family (`vocals`, `drums`, `other`) exports its whole stem, and a child (`lead_vocals`, `snare`, a curated unit like `other/saxophone`) only itself. Without `--mix` or `--track` it is `audio-export-nothing`; a track the work does not have is `audio-export-track-missing`; a format outside the list, `audio-export-format-unsupported`. Folder separators and control characters in the name are replaced by a space.
- The mix sounds with the same computation as live, in the Optimize proxy and in the video export (`MixPipeline` and `write_mix_range`): volumes, M and S, Play along, pan, equalizer, `--speed`, `--pitch`, `--fine` and `--coupled`. Without `--gain` or `--original-audio`, the state comes from the `mix` block of `work.json` (as in `export-video`); if that state is the original, `Transcription/audio.wav` plays.
- A separated track comes out as it was separated, without volume, pan or equalizer, with the same speed and transposition.
- Range: `--start` and `--end` in seconds of the work (by default the whole work; the app sends the A-B loop if chosen). An empty range or one outside the work is `export-range-invalid`.
- Each file is written to `.<name>.<8 hexadecimal characters>.part<extension>` in the same folder and renamed at the end: an error or an interruption (SIGTERM) leaves no half-written files and does not overwrite an earlier one. The folder is created if missing; a file that already exists is replaced (the app proposes a free name).
- Progress (protocol below): a single step, `write-audio` (seconds of the work, added across all the files).
- Errors: `export-no-audio`, `export-range-invalid`, `audio-export-nothing`, `audio-export-track-missing` (`track`), `audio-export-format-unsupported` (`format`) and `audio-export-write-failed` (`path`).

## Score export (`export-score`)

A job on request (`zapada.works.score_export` holds the request and its command line; the score engine runs it,
`engines/omr/omr_tools/export_cli.py`): it writes the full score of the chosen parts and/or one score per part, as PDF,
MusicXML, compressed MusicXML (`.mxl`) and/or MIDI. It adds nothing to the work folder: the output goes to the folder requested.

```
zapada-studio export-score <work-folder> --output-dir <folder> --name <name> [--format pdf|musicxml|mxl|midi ...]
    [--track <track> ...] [--no-full-score] [--part-files] [--parts-container folder|zip|flat|single]
    [--part-name <track>=<name> ...] [--target <track>=<instrument> ...] [--tablature <track> ...]
    [--paper a4|letter] [--label <key>=<text> ...]
```

- Parts: those of the score (`score.score_parts.select_score_parts`: one per transcribed track, the drums and their
  percussion instruments as one part); `--track` keeps only those (without it, all). `--part-name` names a part in the
  person's language, `--target` writes it for another catalog instrument (the piano part for guitar, the vocals for
  flute) and `--tablature` adds a tablature staff to a fretted part.
- Files: the full score is `<folder>/<name>.<ext>` (left out with `--no-full-score`); with `--part-files` each part is
  `<name> - <part name>.<ext>` inside the folder `<name> - <parts label>` (`folder`), inside the zip
  `<name> - <parts label>.zip` (`zip`), next to the full score (`flat`) or, for one part, the file `<name>.<ext>`
  itself (`single`, the export of a viewer).
- `--label key=text` carries the texts of the score in the person's language: `full-score` (the subtitle), `credit`
  (the line at the foot of the first page), `parts`, `lane:<id>` (a percussion instrument, as the track list names
  its lane) and `section:<label>` (a song section). Without them, English. The app passes every part name
  (`--part-name`) as the track list shows it (`track_visuals.track_label`), so the staff names, their abbreviations
  (cut from those names), the part subtitles and the file names all follow the person's language. `--paper` sets the page (the app picks Letter in the
  countries that use it and A4 elsewhere).
- A work transcribed from audio or MIDI is engraved again from its notes (it does not need the `score` draft):
  - Bars: one meter over the work's beat map (`score.beat_map.read_work_beat_map`, the bars marked by hand win; without
    beats, the engine's tracker), chosen once (`score.meter`): a downbeat that drifts by a beat does not change the
    meter, a short bar in the middle joins the one before it, a stretch tracked at double speed is halved, a bar one
    beat too long where 2 beats in a row last about 1 (a beat the tracker squeezed into a break) loses that beat, a
    note a hair before the first beat makes no pickup, and a tempo mark appears only where the tempo stays changed for
    4 bars.
  - Playback tempo: the first part carries a `<sound tempo>` at the start of each bar where the tempo of the recording
    moves (`score.meter.playback_tempos`): a bar keeps the tempo in effect while its bar line plays within 30 ms of the
    recording's, otherwise it gets the tempo that ends it on it. Played back, the MusicXML stays with the recording
    all song long; the written tempo marks play the playback tempo in effect.
  - Notes (`omr_tools.note_cleanup`, pitched parts): quiet notes (under 45 % of the part's loud ones), very short soft
    ones, notes doubled at the same time and onsets 35 ms apart (they start at the loudest one) are cleaned before the
    grid; the grid is sixteenths, or eighths when a sixteenth lasts under 0.1 s or the part plays under 20 % of its
    onsets between eighths (triplets per beat as before).
  - Voices (`omr_tools.voices`): a note held for a beat or more while 2 other onsets start is its own voice; a bar
    with held and moving notes is written with 2 voices (the higher one with stems up), otherwise as chords.
  - Key: the one the app shows (`score.work_key`: the key chosen in the view, else that of the chords, else that of the
    notes); a transposing instrument reads the signature with the fewest accidentals for its written key.
  - Each part is written in the range of its instrument (whole octaves first, then folding the notes that stay out),
    with the rhythm cut at the beats as the meter asks (`score.rhythm_spelling`); the piano on a grand staff with 8va
    and 8vb lines where its notes sit far from the staff; the voice with its lyrics (`omr_tools.lyric_notes`: a
    syllable left without a note splits the note it is sung on, else goes on the nearest free note within 0.8 s, else
    joins the syllable of the nearest note, together inside a word and with an undertie between words; 2 syllables
    whose notes snap to the same onset share it); chord symbols above the harmony part; rehearsal marks at the song
    sections.
  - Percussion: a drum kit on a 5-line staff, named as the part, with the standard positions and x noteheads for the
    cymbals; every other percussion instrument, and every instrument of a percussion set that is not a drum kit, on
    its own 1-line staff named as its lane (one sound on the line, two drums above and below it)
    (`score.percussion_notation`, data in `instruments/data/percussion_notation.toml`). The `score` draft of the
    viewer writes its percussion with the same notation.
  - The score is built as MusicXML 4.0 (`omr_tools.musicxml_finish`): each part with its abbreviation, its
    `<score-instrument>` with the MusicXML standard `<instrument-sound>` and its `<midi-instrument>` (General MIDI
    program, volume and pan); in percussion one instrument per sound with its General MIDI key on channel 10, and each
    note pointing to its instrument; `<transpose>` on transposing parts; brackets per family and braces on keyboards;
    the page size, title, subtitle and credit line; multi-measure rests in the part scores; the tablature staff (voices 5
    and 6) with the notes of each chord on the strings from the highest note down, frets up to 24, and no stems or rests
    of its own.
  - Order: woodwinds, brass, percussion, keyboards, plucked strings, voices, bowed strings and bass.
  - The PDF is engraved by MuseScore (`runtime/musescore.py`, the optional add-on) with a style per kind of score: in
    the full score the empty staves are hidden from the second system on; in a part score the empty bars are
    multi-measure rests. MuseScore reads a copy without the percussion MIDI keys, so it draws the noteheads written.
- A score work (an imported PDF or MusicXML) keeps its score: the full score is a copy of `score/<source>.musicxml` and
  `.pdf` (or those `<part>` elements of the chosen tracks, `score.part_selection.select_parts`, by the `parts` indices
  of `<source>.parts.json`) and each part score is its own `<part>` elements engraved by MuseScore. The app makes the
  score first if it is missing.
- Folder separators and control characters in the name are replaced by a space. Each file is written to a temporary
  name in the same folder and renamed at the end; a file that already exists is replaced.
- Progress (protocol below): `read-notes`, `build-score` (scores, in "sheets") and `engrave`; a score work has one
  step, `write-score` (parts written, in "tracks").
- Errors: `notes-empty` (`source`), `score-export-no-score`, `score-export-no-pdf`, `score-export-part-missing`
  (`track`), `score-parts-unreadable` (`path`), the MuseScore errors (`musescore-missing`, `musescore-failed`,
  `musescore-timeout`) and `export-unwritable` (`path`).


### Formats of the export

- **MusicXML (`.musicxml`) is version 3.0.** Sibelius refuses a file that declares a newer version, so the last step
  before writing (`zapada.score.musicxml_compat.to_musicxml_3_0`, for the transcribed score and for an imported one,
  whole or reduced to parts) sets `version="3.0"` and the `-//Recordare//DTD MusicXML 3.0 Partwise//EN` DOCTYPE
  (`http://www.musicxml.org/dtds/partwise.dtd`), removes every element that is not in the 3.0 schema
  (`ELEMENTS_3_0`, for example `for-part`, `listen`, `swing` or a `numeral` harmony) and every attribute that 3.1 or
  4.0 added (`NEWER_ATTRIBUTES`, for example `id`, `smufl`, `print-leger`), and drops a `direction`, `notations`,
  `articulations`, `technical` or `ornaments` left empty by that. What the score says in 3.0 stays as it is. The
  score files inside the work (`score/<source>.musicxml`) are not changed: only the export is downgraded. A test
  (`tests/test_score_export_engine.py`) checks the export declares 3.0 and holds no element or attribute outside
  those lists.
- **Compressed MusicXML (`.mxl`)** is a zip of the same score: `mimetype` first and stored without compression
  (`application/vnd.recordare.musicxml`), `META-INF/container.xml` with a `<rootfile full-path="<name>.musicxml"
  media-type="application/vnd.recordare.musicxml+xml"/>` and the MusicXML (deflated) under that name.
- **MIDI (`.mid`)** is made from the exported MusicXML (`zapada.score.musicxml_midi`), so its bars, time signatures,
  tempo and instruments are the score's: type 1, 480 ticks per beat, a first track with the title, a `set_tempo` for
  each `<sound tempo>` and a `time_signature` for each meter change, and one track per `<part>` with its General MIDI
  program (`<midi-program>`), percussion on channel 10 with the `<midi-unpitched>` key. The score is played as it
  would be: repeats, 1st and 2nd endings, D.C., D.S., To Coda and Fine are unrolled (`musicxml_midi.play_order`; after
  a jump the repeats are not taken again and the last ending is played), so bars, tempo and meters follow the bars
  played; if a jump has no place to go the score is exported as written and the reason is logged. Notes sound at
  their pitch plus `<transpose>`; the `<pitch>` data of MusicXML is already the sounding pitch, so an `<octave-shift>`
  (8va, 8vb, 15ma) does not move the notes again. Tied notes are one note and grace notes are left out. The velocity
  follows the dynamics marks (`<dynamics>` names and `<sound dynamics>`, a percentage of 90), the accents (x1.2) and
  marcatos (x1.35), and is 80 before the first one. What MIDI can express is played: a `<glissando>` or `<slide>` is a
  pitch bend from its note to the one it stops on across the first note's length (the same pitch bend range of 12
  semitones and reset as the transcription MIDI, `notes_io.bend_range_messages`), along the real curve of the glide in
  the work's `notes.json` when the export has it (matched by interval, in time order, per part) and in a straight line
  otherwise; each `<lyric>` syllable is a lyric meta event (FF 05, hyphen when the word goes on) on its note; each
  `<harmony>` is a text meta event at its beat; staccato sounds half of the note, staccatissimo a quarter, tenuto the
  whole note, and the notes under a `<slur>` last until the next note of their voice. Text is written as UTF-8. It does
  not carry how a note is spelled (C sharp and D flat are the same key): a program that opens the MIDI plays all this
  but does not turn it back into symbols, and Sibelius re-quantizes it when it opens it.
- Each format adds its extension to the name, also for the files of each part and inside the zip of parts.

## Lyrics (`Transcription/lyrics/lyrics.json`)

The `lyrics` stage writes it (as soon as `separate-vocals` leaves the lead vocals; it runs before `separate-drums`) from the `lead_vocals` track. It is the only file the karaoke viewer reads. Its presence marks the stage as done; it is written to a temporary file and renamed. The example lyrics are in Spanish, the language the syllable rules below are written for.

The import queues `lyrics` together with `separate-vocals`, before knowing whether the lead vocals have sound. When it runs, the engine asks the planner's own rule (`pipeline.not_applicable_reason`): if the lead vocals came out silent or missing, or the vocals went to Discarded, it emits `skip` for every step of its plan, writes nothing and exits with 0. The app derives the "n/a" and its reason from the disk (`lead-vocals-silent`, `no-lead-vocals` or `vocals-discarded`), as for a stage it never queued. The `lyrics` command only requires `stems.json`; the `lyrics-lead-vocals-silent` error remains for `--provided` and `--realign-verse`.

```json
{
  "version": 1,
  "source": "whisper",
  "lrclib_id": null,
  "is_edited": false,
  "language": "es",
  "language_source": "detected",
  "language_confidence": 0.577,
  "model": "large-v3",
  "compute_type": "int8_float16",
  "duration_seconds": 306.5,
  "alignment": "word",
  "align_model": "jonatasgrosman/wav2vec2-large-xlsr-53-spanish",
  "verses": [
    {
      "start": 36.25,
      "end": 46.6,
      "words": [
        {
          "text": "Me", "start": 36.25, "end": 36.39, "score": 0.653,
          "syllables": [ { "text": "Me", "start": 36.25, "end": 36.5, "interpolated": false } ]
        },
        {
          "text": "dice", "start": 36.6, "end": 36.9, "score": 0.81,
          "syllables": [
            { "text": "di", "start": 36.6, "end": 36.78, "interpolated": false },
            { "text": "ce", "start": 36.78, "end": 36.9, "interpolated": false }
          ]
        }
      ]
    }
  ]
}
```

- `source`: where the lyrics come from: `whisper` (transcribed from the vocals, the default), `lrclib` (LRCLIB, on request), `pasted` (pasted text) or `lrc` (an `.lrc` file). With a source other than `whisper` the text was not transcribed: it was aligned with the vocals (`model` stays `provided` and `compute_type` empty). `lrclib_id`: the id of the LRCLIB record if `source` is `lrclib`, `null` otherwise.
- `is_edited`: `true` as soon as the user corrects something in the editor (text, times, joining or splitting verses). Redoing the `lyrics` stage with `is_edited` set to `true` asks first and leaves a copy in `backups/`. Any run of the stage sets it back to `false`.
- `transcribed` (per verse, only after its text was corrected): the verse as the engine wrote it (`start`, `end`, `words`), kept the first time its text changes so the editor can restore it. Corrections live in `lyrics.json` itself, protected by `is_edited` (redoing the stage asks first and leaves a copy in `backups/`, so a re-transcription never throws them away silently); a new run of the stage writes a fresh file and with it the corrections and their `transcribed` copies are gone, except in the backup. Joining verses concatenates the `transcribed` of both; splitting a verse drops it; aligning a verse again (`--realign-verse`) keeps it.
- `needs_realign` (per verse, only if it is `true`): the text of the verse changed and its words have a time spread by number of letters, not aligned with the vocals; `lyrics --realign-verse N` removes it when aligning it.
- `language`: language code (the one set in `work.json` with `lyrics_language`, or the detected one). `language_source`: `fixed` or `detected`. `language_confidence`: for a detection, the average over the 8 windows of the winning language (sum of probabilities); `null` if it was set.
- `model` and `compute_type` say which model made it. `duration_seconds`: duration of the vocals track.
- `alignment`: `word` if the words and their letters were aligned with the language's free model, whose Hugging Face repository goes in `align_model` (single table in `zapada.lyrics.align_models`); `verse` if the language has no model with a free license and the lyrics come out by verses with Whisper's times (`align_model: null`). A file without `alignment` is `word`.
- By verses (`alignment: verse`): each Whisper segment is cut into verses with the same punctuation and length rules (without pauses, because there is no time per word) and its time is spread among those verses by number of letters. `start` and `end` of the verse are that time; the words carry `start`, `end` and `score` as `null` and their syllables `start` and `end` as `null` with `interpolated: true`.
- `verses`: in order. A verse ends at the strong punctuation Whisper returns (`.`, `!`, `?`, `…`, skipping closing quotes and parentheses) or at a real pause of 1.0 s or more between words. A verse of more than 12 words is split at its longest pause (the most central one if tied), and never inside a word. A verse of 1 or 2 words without closing punctuation is joined to the next verse if the pause is under 3 s; otherwise, to the previous one if the pause before it is under 3 s (it is the last one of a stanza). It stays loose only if no pause is under 3 s, or if it ends in strong punctuation ("¡Original!", "Original."). `start` and `end` are the start of the first word with a time and the end of the last one; `null` if none has a time.
- `words`: words in order, with `text` (punctuation included), `start` and `end` (from their aligned letters, or from Whisper if no letter has a time), and `score` (confidence from 0 to 1 of the alignment; `null` if there is none).
- `syllables` (per word): in Spanish, our own syllabification by the RAE rules (diphthongs, hiatuses, consonant clusters and `qu`/`gu`); in other languages, the whole word is a single syllable. Each syllable takes the start of its first letter with a time. `end` is the fill until the start of the next syllable of the verse, at most 1.5 s after its start (`min(max(next, start + 0.05 s), start + 1.5 s)`); the last syllable of the verse lasts until the end of its letters, with a minimum of 0.12 s. `interpolated: true` marks a syllable without letters with a time, which gets the span of the word spread by number of letters.
- The time fields are seconds from the start of the track with 3 decimals. If a word has no time at all, its syllables keep `start` and `end` as `null`.
- How the karaoke and voice viewers read it (`lyrics/timeline.py`): a verse without a time goes from the end of the previous verse to the start of the next one (or lasts 3 s); the syllables without a time of a stretch share by letters the span between the previous syllable with a time (or the start of the verse) and the next one (or the end of the verse), so lyrics by verses are painted continuously along each verse; a syllable without an end lasts until the next one, at most 1.5 s. A file that cannot be understood is the error `lyrics-unreadable`; the file is not touched.
- Lines to show (a single rule, `lyrics.timeline.arrange_lines`, used the same way by the karaoke, the voice viewer, the multitrack and the video export; `lyrics.json` does not change). The numbers live as constants of the same module:
  - A tiny verse (up to 2 words, or under 0.6 s) is joined to the neighbor with the smaller gap if that gap is under 0.35 s. It is not joined backwards with a verse that ended in a period, `!`, `?` or `…`, nor forwards if it ends that way itself. First it joins, then it splits.
  - A line of more than 9 words, or of more than 4.5 s with at least 6 words, is split (and each half is evaluated again). The cut goes at the most central comma, `;`, `:` or period that leaves at least 2 words on each side; without punctuation, at the biggest gap between words that leaves at least a third of the words on each side (the most central if tied). Never inside a word.
  - Example (Whisper cut "My" alone and a line of 12 words): "My" (5.756 s) + "boat crossed the river like a lighthouse far away, for all that" becomes "My boat crossed the river" / "like a lighthouse far away," / "for all that".

### Chosen lyrics (`Transcription/lyrics/provided.json`)

The app writes it before queuing `lyrics --provided`, with the lyrics the user chose, and the engine reads it. No viewer consumes it.

```json
{ "version": 1, "source": "lrclib", "lrclib_id": 12345,
  "lines": [ { "text": "Hello says the sea", "start": 36.2 }, { "text": "and the wind answers", "start": null } ] }
```

- `source` (`lrclib`, `pasted` or `lrc`) and `lrclib_id` go as they are to `lyrics.json`. `lines`: one verse per line, with `start` in seconds if the source brings times (`[mm:ss.xx]` from an `.lrc` or from LRCLIB) or `null`. It is written atomically (see "Writes"). Another `version` is treated as missing lyrics (`lyrics-provided-missing`).
- With every line having a `start`, each verse is aligned in its window, from its mark to the next verse's (the last one, 10 s); if any lacks one, the whole text is aligned as a single segment over the whole vocals, and the audio goes to the model in 30 s windows so that the GPU memory does not grow with the duration. The verses of the result are the user's, with the words aligned.
- Command line of the stage: `zapada-studio lyrics <work>` (Whisper), `lyrics <work> --provided` (aligns `provided.json`; it needs a language already set in `work.json` or written in the lyrics already there, or it fails with `lyrics-language-required`), `lyrics <work> [--provided] --replace-edited` (without this flag, the engine does not overwrite a `lyrics.json` with `is_edited`: it exits with `lyrics-edited-protected`; the app adds it when queuing after asking the user) and `lyrics <work> --realign-verse N [--realign-verse M ...]` (aligns again verses `N`, `M`, from 0, of `lyrics.json`, each in a window of its time plus 1 s on each side, loading the model once; it reads the file again before writing and skips a verse whose text changed meanwhile; it keeps `is_edited`). Both use the `align-words` step of the progress protocol.

## markers.json

```json
{
  "version": 1,
  "updated": "2026-11-26T02:10:00.123-03:00",
  "markers": [
    { "id": "m-1732600000000", "time": 12.48, "label": "Theme A" }
  ],
  "loops": [
    { "id": "l-1732600000500", "start": 12.48, "end": 31.2, "label": "Intro" }
  ],
  "downbeats": [
    { "id": "d-1732600000000", "time": 12.48 },
    { "id": "d-1732600001000", "time": 14.9 }
  ]
}
```

- Times in seconds (float) on the timeline of the original video.
- `markers` sorted by `time`. `label` can be empty.
- `downbeats` (optional): downbeats marked by hand in the app, sorted by `time`. Each one is the start of a bar and the first one is bar 1. Without this field the list is empty. `score` uses them when there are 2 or more (see `omr.md`).
- Whoever writes updates `updated` (ISO 8601 with milliseconds) and writes atomically (temporary file + rename).
- The app reloads when the file's mtime changes (for example, if it is edited by hand). The last write wins.

## view.json

View settings per work written by the app (atomic write, like `markers.json`). If it does not exist, the default values apply.

```json
{
  "version": 1,
  "keyboard": {
    "mode": "full",
    "manual": { "left_x": 0.0, "right_x": 1.0, "left_pitch": 21, "right_pitch": 108 }
  },
  "roll": { "mode": "falling", "lookahead_seconds": 4.0, "notes_visible": true, "fingering_visible": false, "statistics_visible": true },
  "panels": { "spectrogram": true },
  "score_layout": "notes",
  "staff_key": "E minor",
  "chords": { "source": "audio", "style": "names", "simplified": false, "capo": 0, "expanded": false },
  "click": { "enabled": false, "volume": 80, "muted": false, "count_in": 0, "bpm": null },
  "stage": {
    "slots": [ { "viewer": "staff", "part": "" }, { "viewer": "tablature", "part": "bass" } ],
    "split_sizes": [ 420, 300 ],
    "part_shares": { "top-row": 0.4, "video-width": 0.35, "piano": 0.4, "guitar:falling": 0.55 },
    "tablature_instrument": "ukulele",
    "viewer_options": {
      "woodwind": { "instrument": "tenor-sax", "pitch": "concert" },
      "harmonica": { "key": "G" },
      "button-accordion": { "system": "B", "rows": "3", "rings": "on" },
      "bandoneon": { "rings": "on" },
      "guitar": { "tuning": "Drop D", "capo": 2, "labels": "notes" },
      "drum-kit": { "layout": "staff", "hidden_lanes": [ "ride" ], "kit": false },
      "voice": { "original_curve": false },
      "staff": { "pitch": "concert" },
      "valves": { "notes": "falling" }
    },
    "read_as": { "other": "flute" },
    "multitrack": { "mixer": { "open": true, "height": 260, "maximized": false } }
  }
}
```

- `roll.notes_visible`: whether the roll (in Scroll and in Falling) draws the notes; `false` leaves only the grid and the spectrogram if it is on. Default `true`.
- `roll.fingering_visible`: whether the Piano viewer draws the suggested finger (1 to 5) on the notes and the keys ("Fingers" option). Default `false`; a value that is not a boolean is a format error.
- `roll.statistics_visible`: whether the statistics bar below the roll is shown ("Statistics bar" option of the notes panel menu). Default `true`; a value that is not a boolean is a format error.
- `keyboard.mode`: `full` (the 88 keys fill the width) or `manual` (according to `keyboard.manual`; without references it falls back to `full`). Default `full`.
- `keyboard.manual` (optional): two references in coordinates normalized to the width of the video (0 to 1). `left_x` is the left edge of the key `left_pitch` and `right_x` the right edge of `right_pitch`; by default A0 (21) and C8 (108). They can be any two keys.
- `roll.mode`: `scroll` (horizontal piano roll) or `falling` (waterfall); default `scroll`.
- `roll.lookahead_seconds`: how much of the future is seen in the waterfall, from 1 to 12 (default 4); clamped on reading.
- `panels`: visibility of panels by name (`true` or `false`); `video` (the video panel beside the multitrack, hidden by default until the person shows it; a work without video never shows it), `keyboard`, `roll` and `score` (staff; hidden if missing).
- `score_layout`: view of the score, `notes` (a fixed staff of the notes that sound), `pages` or `strip`; default `notes`. If the saved view does not apply to the work (audio or MIDI played live), it opens in `notes` and the file is not touched until the person chooses another one.
- `staff_key`: key chosen to write the notes, with the label of `Key.label()` (`C major`, `E minor`, `F# major`, `Bb major`, in English and untranslated); empty or absent means no key. It is validated with `find_key`.
- `chords`: the chords of the Notes view: `source` where they come from (`audio`, those of `analysis/chords.json`, or `notes`, those from the notes; default `audio`, and without `chords.json` the notes are read), `style` how they are written (`names`, `degrees` in Roman numerals, or `both`) and `simplified` whether each chord is reduced to its triad. A value outside those is `view-field-invalid`.
- `chords.capo` (an integer from 0 to 12, 0 if missing): the work's capo. The chord sheet, the guitar and the ukulele share it.
- `chords.expanded` (a boolean, `false` if missing): the chords of `analysis/chords.json` are shown at their expanded level (the extensions, alterations and passing chords as they sound) instead of the general one. The Notes view, the multitrack chord row and the chord sheet with its exports share it.
- `stage.slots`: the viewers of the stage, top to bottom (0, 1 or 2; with 2 the stage is split). `viewer` is the id of the viewer's entry in the instrument catalog: `piano` (keyboard with the roll or the waterfall), `staff` (staff), `roll` (generic roll), `tablature`, one of the string ones (`guitar`, `bass-4-string`, `ukulele` or `violin`, after the entries of the guitar, the 4-string bass, the ukulele and the violin), one of the fingering ones: `woodwind` (keys), `valves` (valves), `slide` (slide), `harmonica`, `bandoneon`, `button-accordion` or `piano-accordion`, or one of the song viewers: `drum-kit` (drums), `voice` (voice) or `karaoke` (the lyrics of the work). The same viewer is not repeated. `part` is the track of the part it shows (`mix`, `piano`, `bass`, ...; see "Notes per track"); empty means the user's part (the Play along one or, without it, the piano one). Without `stage` there is a single `piano` slot. An empty list is the stage without viewers (only the video).
- `stage.split_sizes`: relative heights of the 2 viewers when the stage is split, remembered even if one is closed; non-negative integers that do not add up to 0. Default `[1, 1]`.
- `stage.part_shares`: the boundaries the person dragged inside the stage, each one a fraction of the space of the 2 parts it separates, between 0.05 and 0.95. A key that is missing means the default proportion (a double click on the handle removes it). Keys: `top-row` (the share of the height of the top row, the multitrack and the video, against the viewers below it; remembered only with the video beside the multitrack), `video-width` (the video's share of the width of the top row, beside the multitrack; absent means the width of its aspect ratio, at most half of the row), `<viewer>` with a viewer id (`piano`: the keyboard's share of the piano height; `voice`: the roll's share of the width; a string or fingering viewer in Scroll: the lane's share of the height), `<viewer>:falling` (Falling: the roll's share on a string or fingering viewer, the kit's height on `drum-kit`) and `drum-kit:kit-width` (the kit's share of the width in the lanes). A `video` key (the height share of the old video panel) is ignored and dropped on the next save. Other unknown keys and values outside the range are an error (`view-field-invalid`, field `stage.part_shares`). Default `{}`.
- `stage.tablature_instrument`: id of the fretted string entry the tablature reads the part with (`guitar`, `ukulele`, `bass-4-string`, ...); empty or absent means the part's if it is a fretted string instrument and, otherwise, `guitar`. If the entry is no longer in the catalog it is read as empty.
- `stage.viewer_options`: the options chosen in the bar of each viewer, by viewer id (the string ones, the fingering ones, the drums, the voice and the staff; see docs/app.md). The karaoke has no options per work: its look belongs to the whole app (`karaoke/...` in the settings). Each viewer is an object with only the options that are not the default, each one with its type; a viewer without chosen options does not appear. A viewer that is not in `stage.slots` still keeps its own. Options of the button viewers: `rings` (`"on"`; absent means no rings) in `bandoneon`, `button-accordion` and `piano-accordion`, and in `button-accordion` also `system` (`"C"` or `"B"`) and `rows` (`"3"` or `"5"`).
  - Fingering viewers (`woodwind`, `valves`, `slide`, `harmonica`, `bandoneon`), all text (empty means the default). `instrument`: id of the entry the part is read with (among those that viewer reads; empty or absent means the part's if that viewer reads it and otherwise the suggested one, the sax by timbre and register in `woodwind`, or the default: B-flat trumpet, tenor trombone, 10-hole diatonic and bandoneon). `pitch` (only `woodwind` and `valves`): `written` or `concert`; default `written`. `key` (only `harmonica`): the key of the harmonica (`C`, `G`, `D`, `A`, `E`, `B`, `F#`, `Db`, `Ab`, `Eb`, `Bb` or `F`); empty or absent means the one suggested by the notes. `harmonics` (only `valves` and `slide`): `on` writes the harmonic number of each note after its fingering in the roll (a lip guide); empty or absent means off. An entry that is no longer in the catalog is read as empty.
  - String viewers (`guitar`, `bass-4-string`, `ukulele`, `violin`):
    - `instrument` (text): id of the entry the viewer reads the part with (from its group: guitars in `guitar`, basses in `bass-4-string`, ukuleles, mandolin, charango and other small plucked strings in `ukulele`, bowed strings in `violin`); empty means the part's if it belongs to the group and, otherwise, that of the viewer's id. An entry that is no longer in the catalog or does not belong to the group is read as empty.
    - `tuning` (text): name of the entry's tuning (as stored in the data entry, for example `Standard` for standard or `Drop D`); empty or one the entry does not have means the first one.
    - `capo` (integer): fret of the capo, from 0 (no capo, the default) to 12. Fretted strings only.
    - `position` (integer): area of the neck where the fingering is built: 0 is automatic (the default); on fretted strings, the fret of finger 1 (1 to 12); on bowed strings, the fixed position (1 to 7).
    - `labels` (text): what is written on each dot, `fingers` (the default), `notes` or `intervals` (the latter only guitar and ukulele).
    - `lane` (text): bottom lane of the ukulele, `strum` (strumming, the default) or `tablature`.
    - `pattern` (text): strumming pattern, `suggested` (the one that comes from the attacks, the default), `down` (all down) or `alternate` (down and up alternating).
    - `chord_panel` and `lane_shown` (booleans): whether the panel beside the neck (the chord, or the note on the bass and the bowed strings) and the lane under it are shown; default `true` (only `false` is written); both `false` leave only the fretboard. Works saved before 0.3.7 have `compact` (boolean) instead: `true` reads as both `false`, unless the new key is present.
  - Drums (`drum-kit`): `layout` (text), `lanes` (lanes per piece, the default), `staff` (drum staff) or `score` (the part's staves of the work's score, in Strip); `hidden_lanes` (list of texts), the lanes not shown (`kick`, `snare`, `toms`, `hihat`, `ride`, `crash`; an unknown one is ignored when drawing), by default none (an empty list, which is not written); `kit` (boolean), whether the drawing of the drum kit is shown to the left of the lanes, default `true` (only `false` is written); `row_order` (list of texts), the lanes in the order the person dragged them to (`kick`, `snare`, ...; the ones it does not name follow in their usual order), by default none (an empty list, which is not written).
  - Percussion (`percussion`): `layout` (text), `lanes` (the default) or `score` (the part's staves of the work's score); `row_order` (list of texts), the rows in the order the person dragged them to: the instruments (`congas`, `cowbell`, ...) and, for a single instrument, its strokes; the ones it does not name follow in their usual order, and moving the rows of one part keeps the place of the ids another part named. By default none.
  - Voice (`voice`): `lyrics` and `original_curve` (booleans), whether the voice viewer shows the lyrics and the curve of the original voice; default `true`.
  - Voice, mode (`voice.mode`, text): `roll` (only the roll with its keyboard), `karaoke` (only the lyrics, those of the Karaoke viewer with the app's settings) or `both` (the roll and the karaoke on the side, the roll with 62 % of the width). Empty or absent means the default, which depends on the work: `both` if it has lyrics and `roll` if not. A value that is not one of those 3 is `view-field-invalid`. The video export respects it.
  - Staff (`staff`): `pitch` (text), `written` (the written pitch of the part's instrument: an alto sax looks 9 semitones higher than it sounds, the default) or `concert` (the real pitch); it only changes something on a part of a track with a transposing instrument, never on the piano or the mix.
  - Notes (`notes`, text, in every viewer with a timeline: `roll`, `tablature`, the string ones, the fingering and button ones, `drum-kit` and `voice`): how the notes that pass the playhead are drawn. Empty or absent means the viewer's default: `scroll` in the viewers with a time lane (`tablature`, the string ones, the fingering and button ones: `view_state.LANE_ROLL_VIEWERS`) and the viewer's own representation in `roll`, `drum-kit` and `voice`. An explicit empty value is the viewer's own representation (tablature or strumming lane, the Compact chips of the fingering viewers, bars per button, lanes per piece, roll with a vertical keyboard), so in a lane viewer `"notes": ""` is stored when it is chosen; only a value other than the viewer's default is written; `scroll` is the horizontal roll of the piano viewer and `falling` the waterfall, both with their own pitch axis (a small keyboard, limited to the part's range with a margin), instead of the time lane; the instrument panel does not change. A section in lines (Trumpet 1, 2, 3) is a single roll with the lines in shades of the part's color. On the drums (without pitches) `scroll` is the usual and `falling` drops the pieces as columns towards the kit. A value that is not one of those 3 is `view-field-invalid`; the default is discarded on reading. The video export respects it. Example: `"valves": { "notes": "falling" }`.
  - An unknown viewer, an option of the wrong type (a boolean is not valid as an integer) or a value out of range is a `view-field-invalid` error. A string, drum, voice or staff option that has the default value (in `voice.mode`, empty) is discarded on reading; an unknown option name in those viewers is ignored.
- `stage.read_as`: the "View as" choice of each track (object, `track` to instrument id, e.g. `{"other": "flute"}`): the part opens in the own viewer of that instrument, read with its sheet (the viewer's `instrument` option is set to it). Absent or empty means every track is read as its own instrument. Both keys and values must be non-empty texts, otherwise it is a `view-field-invalid` error; an id that is not an instrument of the catalog is ignored when the work opens.
- `stage.multitrack`: the multitrack view of a work with more than 1 instrument (docs/app.md). The part open below the strip is not saved: a work always opens on the multitrack (an `open_part` key written by an older version is ignored), and the viewers of `stage.slots` and their options come back when a part is opened. A work with 1 instrument ignores this object. `mixer` (optional) is the docked mixer below the multitrack: `open` (boolean, default `false`), `height` (an integer of pixels greater than or equal to 0; 0 is the default height) and `maximized` (boolean: it takes the whole work area). A file without `mixer` opens with the mixer closed; a value of another type is `view-field-invalid`. The lane height, the zoom and following the playhead are not saved: each work opens with the whole work across, the height shared and following the playhead.
- `panels.keyboard` and `panels.roll` are the parts of the piano viewer (the keyboard and the notes).
- `click` (optional object): the work's click (metronome) and count-in. `enabled` (boolean, default `false`), `volume` (integer 0 to 100, default 80), `muted` (boolean, default `false`), `count_in` (bars of count-in, an integer 0 to 2, default 0) and `bpm` (a fixed tempo from 20 to 300, or `null`, the default, to follow the work's bars). A file without `click` or with keys missing takes those defaults; a value of another type is `view-field-invalid`; numbers out of range are brought into it. It is saved every time one of them changes.
- An unknown mode value or an invalid JSON is an explicit error, not silently ignored.

## <source>.notes.json

```json
{
  "version": 1,
  "source": "audio",
  "notes": [
    { "pitch": 60, "start": 1.234, "end": 1.5, "velocity": 80, "hand": null, "score_id": "n1a2b3" }
  ],
  "pedal": [ { "start": 0.9, "end": 2.1 } ]
}
```

- `pitch`: MIDI number (21 to 108). `start` and `end` in seconds on the timeline of the video.
- `velocity`: 1 to 127, or `null` if the source does not know it.
- `hand`: `"L"`, `"R"` or `null`.
- `pieces` (optional): only in the notes per track (`track-<track>`). How many notes of the engine a held note was joined from: an engine (Basic Pitch above all) cuts a held note into several of the same pitch, end to start, and `transcribe-track` joins them when the track's audio shows no new attack at the cut (`zapada.transcription.held_notes`, docs/app.md "Held notes cut in pieces"). The joined note has the first onset, the last end and the greatest velocity. Absent when the note is the engine's own (1 piece); it is an optional field, so it does not change `version`.
- `glide` (optional): only in the notes per track of a one-line part whose instrument can glide (below). The note glides, without a new attack, to another pitch: `{ "start": 60.59, "end": 60.85, "from": 64, "to": 67, "step": 0.016, "cents": [ 0, 12, 45, 110, 190, 260, 300 ] }`, the span in seconds, the note it leaves (`from`, this note's pitch) and the one it reaches (`to`, the next note's, or this same note's when the glide stays inside it), and the curve as cents over `from`, one point every `step` seconds from `start`. A glide that cannot be understood is left out on reading and the note still counts (`zapada.transcription.glides.parse_glide`). It does not change `version`.
- `score_id` (optional): only in the `omr` and `notation` sources. Id of the note's element in Verovio (with `-rendN` at the end in the repeated passes of a repeat). The app's staff lights up and jumps to the notes by this id. A note tied to the previous one has no entry of its own: it carries the id of the first one. It is an optional field, so it does not change `version`. `score_notes.py` reads it (see docs/omr.md).
- `pedal`: stretches of the sustain pedal (CC64). An empty list if the source does not detect it.
- Notes sorted by `start`, then by `pitch`.

Sources: `audio` (Transkun on the original audio), `piano-stem` (Transkun on the separated piano; it is the preferred one when it exists, because it does not mix in the other instruments), `omr` (printed or scanned score, recognized), `notation` (score in digital notation) and `midi` (the imported file).

## Notes per track (`midi/track-<track>.notes.json` and `midi/tracks.json`)

The `transcribe-track` stage transcribes a separated track on request, from its row or from the Part menu. It is not part of the pipeline (it is not in `pipeline.STAGES` nor among the missing steps): the app queues it with `JobQueue.enqueue_track_transcription`, which before starting copies to `backups/<date>-transcribe-track-<track>/` the previous notes of that track, its `.mid` and `tracks.json`. It runs on the CPU (SwiftF0 and Basic Pitch with ONNX Runtime and the hit detector do not use the GPU), except when the engine requested with `--engine` is Transkun or YourMT3, which take the queue's GPU slot (`track_notes.transcription_resource`; on the CPU if there is no GPU or only CPU was requested). The guitar goes with Basic Pitch. Two jobs of the same work run one at a time.

```
zapada-studio transcribe-track <work> --track <track> --instrument <entry-id> [--engine <engine>]
```

`--engine` asks for one engine ("Engine" in the part's viewer, picked by name): `swift-f0` only in the monophonic entries, `yourmt3` only in the bowed strings (violin, viola, cello and double bass), `basic-pitch` and `transkun` in every entry with pitch (`track_notes.available_engines`); the drums have no other. An engine the entry does not accept is the error `engine-not-available`. It becomes the person's engine (`engine_choice: user`) and stays active, with the sensitivity the track already had; the candidates of the other engines are not touched, and those still valid are scored again with it. Without `--engine`, every candidate engine of the entry runs (`track_notes.engine_candidates`, plus the engine the person chose earlier, if any), each one's notes are scored against the track's audio in the `choose-engine` step (`zapada.transcription.engine_choice`, docs/app.md "Automatic engine choice") and the best one is the automatic engine (`recommended_engine`). It becomes active unless the person had chosen one by name, which stays.

`<track>` is the name of the track in `stems.json` (`bass`, `guitar`, `lead_vocals`, `snare`, ...), `drums` or the key of a curated unit of Other (`other/saxophone`, `other/organ`, the family `other/wind`; see "Curation"), which is transcribed from its file in `curation.json` as the curation left it (if the file is not there, `track-missing`; with the drums entry, `instrument-not-transcribable`), and `<entry-id>` the id of an instrument data entry (docs/instruments.md). The entry decides how it is transcribed (`mode`):

| Mode | Entries | How |
| --- | --- | --- |
| `monophonic` | bowed strings, woodwinds, brass, harmonica, voices (except choir), basses (`bass-*`, `fretless-bass`), timpani | The engine of its family (below) and then a single voice: of two notes that start less than 30 ms apart the stronger one stays, and a note that starts cuts the one that was sounding (if it is much weaker and falls inside the previous one, it is a harmonic and is discarded). |
| `polyphonic` | guitars and other plucked strings, keyboards, pitched percussion, choir, generic | The engine of its family, as is. |
| `drum-hits` | `drum-kit` on `drums` or one of its 6 tracks | Hits per piece (below), plus the percussion that plays beside the kit on `drums`. |
| `percussion-hits` | `percussion` on `drums` | Split by DrumSep: each kept track on its own, its hits in the lane it was named after. Otherwise every sound in its own lane (below, "Percussion"). |

The engines that run on a track (`engine` in `tracks.json` is the active one) come from a single table of candidates per family, `track_notes.ENGINE_CANDIDATES_BY_FAMILY`, with the entries that do not follow their family in `ENGINE_CANDIDATES_BY_INSTRUMENT` (`track_notes.engine_candidates`). Every candidate runs and the `choose-engine` step keeps the one whose notes best match the track's audio (`zapada.transcription.engine_choice`, docs/app.md "Automatic engine choice"); the first of each list is the prior, which only breaks a tie. The family is the entry's, except the basses (`bass-*`, `fretless-bass`: `bass`) and the guitars (`guitar`, `guitar-7-string`, `guitar-12-string`: `guitar`), which are `fretted` in the catalog. SwiftF0 follows one pitch, so it runs only in the monophonic entries and not on a measured section:

| Family | Candidates, the prior first (`engine`) | Environment |
|---|---|---|
| `voice` (monophonic), `bass`, `brass`, the cello and the double bass of `bowed`, the saxophones | `swift-f0`, `basic-pitch`. `swift-f0` is SwiftF0 plus its segmentation into notes, looking for the pitch only within the entry's range (with half a semitone of margin) and with notes from confidence 0.3 (`pitch_tracking.NOTE_VOICING_THRESHOLD`; the curve of the voices, from 0.5) | `engines/pitch` (CPU) |
| violin and viola (`bowed`) | `yourmt3`, `swift-f0`, `basic-pitch`. `yourmt3` is YourMT3 (Apache-2.0), on the GPU slot of the queue | `engines/yourmt3`, `engines/pitch` |
| the other woodwinds | `basic-pitch`, `swift-f0` | `engines/pitch` (CPU) |
| the rest (guitars, harmonica, plucked strings, keyboards, pitched percussion, choir, generic) | `basic-pitch` only: nothing to choose | `engines/pitch` (CPU) |

Notes outside the entry's range (in concert pitch, `range_low` and `range_high`) are discarded and counted in `dropped_out_of_range`; an entry without a range (generic, choir) is only limited to 21 to 108. An SW track the curation sent to Discarded, or a child below -50 dBFS RMS (`stems.is_child_stem_audible`), fails with `track-silent`. The drums the curation took for percussion are transcribed with the `percussion` entry. Split by DrumSep (`percussion.json`), each kept track is transcribed on its own, as a drum piece is (candidates, the echo of the louder tracks removed, the floor of the whole drums; `drum_hits.detect_track_hits`) and every hit goes to the lane the track was named after (a lane of several drums splits them by pitch, item 5 below), so the congas come from the `toms` track and not from the whole drums. Each hit starts where its attack rises, not at its flux peak, which lags it by about 12 ms: the 1 ms frame where the level (smoothed over 3 frames) rises most, from 30 ms before the peak to 5 ms after it, never before the previous hit (`drum_hits.attack_starts`). A hit that does not rise 6 dB over what sounded in the 30 ms before it (their 20th percentile against the loudest of its first 30 ms; `ATTACK_RISE_DB`, `drum_hits.attack_rises`) is dropped: it is a cymbal wash or a held sound wavering under the hits of other tracks. A lane of several sounds (the congas: open and muted strokes) gives each hit the one of its classes the classifier finds most likely, heard in the whole drums at the hit (DrumSep sends the crack of a stroke and its body to different tracks, so the track alone does not tell them apart); a class of several drums (the open congas) splits its hits by pitch, so an open stroke is 63 (high conga) or 64 (low conga) and a muted one 62. A slap has no note of its own in General MIDI: it is written as a muted stroke. In a track named after 2 lanes each hit goes to the one the classifier names within 30 ms of it, otherwise to the first; an unidentified track's hits go to its unnamed lane. Without the map, every sound of the whole track gets its own lane.

Held notes cut in pieces (`zapada.transcription.held_notes`, in the step `check-presence`, before the threshold): 2 notes of the same pitch where the second starts at most 60 ms after the first ends (or overlaps it) are one note cut by the engine unless the track's audio shows a new attack there, measured on 5.8 ms frames around the junction (40 ms before to 80 ms after the second onset): a burst of broadband spectral flux (1.8 times its median over 1 s), a rise of 5 dB or a dip of 8 dB of the energy at the note's pitch (fundamental, octave, twelfth and 2 octaves, from a constant-Q spectrum) or a dip of 5 dB of the track's level. Without any of them the 2 become 1 (`pieces` counts them); when unsure they stay apart. The measurement is in docs/app.md ("Held notes cut in pieces").

Presence threshold (`zapada.transcription.note_presence`, step `check-presence`): on pitched tracks, a note is only written if its track sounds there, it is not an echo of another track and it has a pitch of its own. The track is analyzed in mono at 22.05 kHz, in 23 ms frames (RMS level in dBFS and a 4096-point spectrum). 1) Active stretches: the threshold of each frame is the highest of -60 dBFS, the local floor (10th percentile of the level over 10 s) plus 10 dB, without going past the local peak (8 s) minus 25 dB, and the local peak minus 35 dB; it opens with that threshold and closes 6 dB lower. The track also cannot be 30 dB or more below the mix (`Transcription/audio.wav`). Gaps of up to 0.25 s are closed and stretches shorter than 0.12 s (voices, bowed strings and winds) or 0.08 s (the rest) are discarded. A note has to overlap the stretches by 0.05 s (or half its length); the others are counted in `dropped_silent`. 2) Bleed: in the harmonic bands of the note (fundamental and up to 8 harmonics, 50 cents on each side), the backing vocals against the lead vocals (`BLEED_SOURCES`) and each curated unit of Other against `stems/other.flac`; if the note is 15 dB (backing vocals) or 20 dB (units) or more below that track, it is an echo and is counted in `dropped_bleed`. 3) Noise: the bands have to stand out 3 dB from the neighboring bins (up to 2 semitones), the spectrum cannot be flat (flatness below -3 dB) and the pitch has to stand out in 40 % of the note's frames; otherwise it counts in `dropped_noise`. The numbers and their measurement on 2 works are in docs/app.md ("Presence threshold"). That cut is the one of sensitivity 0: each note is scored instead of being discarded and saved in the candidates (below), so the person moves the threshold without transcribing again. The drums do not go through this threshold (their hit detector already discards the echo between pieces), nor does the piano of the piano stage (`piano-stem`).

Drums: with `--track drums` all the pieces come out in a single file; with a DrumSep track (`--track snare`) only that piece comes out. In both cases the 6 tracks are read, because each one brings an echo of the others and comparing them is needed to discard it (`src/zapada/transcription/drum_hits.py`). The notes are General MIDI percussion (kick 36, snare 38, toms 45, 47 and 50, closed hi-hat 42 and open 46, ride 51, crash 49). The toms are told apart by the fundamental of each hit: with 3 different toms they are 45, 47 and 50 from low to high; with 2, 45 and 50; with 1, 47. The hi-hat is open (46) if its high band keeps sounding 150 ms after the hit, with `velocity` according to the intensity of the hit relative to the strong hits of its piece, `end` until the next hit of the same piece (at most 0.1 s) and `hand` as `null`. A DrumSep track without strong hits (below -40 dBFS) contributes no notes. Without the DrumSep tracks (`separate-drums` is missing, or the drums do not sound) it fails with `drums-not-separated`. With `--track drums` it also reads `drums.flac` (in `stems`) and adds the percussion that plays beside the kit (congas, cowbell, shaker, claps of an electronic kit) with the method of "Percussion" below: a lane whose sound the classifier names as a kit piece is left out, and so is a lane that echoes a piece (80 % or more of its hits fall within 30 ms of hits of that piece and they are 20 % or more of that piece's hits, `percussion_hits.is_kit_echo`). A hit within 30 ms of any kit hit is the kit heard again and is left out, unless the classifier names its instrument with 0.8 or more (never one of an unnamed lane); a lane left with fewer than 8 hits or 8 % of the kit's hits is left out too (calibrated on kit clips of the tuning sources: no notice on 100 % of the plain kits; on the 23 real kits of MDB Drums, 0 notices against 10 before). Those lanes go in `lanes` and the drums viewer says how many hits play outside the kit.

Percussion (`src/zapada/transcription/percussion_hits.py`, step `find-sounds` with the unit `sounds`, the onsets heard): the whole `drums` track, mono at 44.1 kHz. 1) Onsets: the positive flux of a 96-band mel spectrum (23 ms frames, 5.8 ms hop), peaks at least 30 ms apart above an adaptive threshold; those 40 dB below the strong ones (90th percentile) are noise, and so is an onset whose peak (10 ms before to 50 ms after it) is under -60 dBFS (`drum_hits.FLOOR_DBFS`) or, when the track is a DrumSep track of percussion being named, under the floor of the whole drums: a near-empty track has no hits of its own to measure against. 2) Each onset is heard by the percussion sound classifier (`percussion_classifier.py`, a small convolutional network run in NumPy; its weights are the `zapada-percussion-classifier` model of `separation_models.json`, downloaded and verified by sha256 on first use, trained by `scripts/train-percussion-classifier.py`, see docs/licenses.md, "Percussion sound classifier"): its patch is 64 frames of the mel spectrum from 46 ms before the onset, as level and as rise over what sounded before. It gives each class of `percussion_sounds.toml` a probability (several classes can start at one onset), whether any percussion starts there and an embedding of the sound. 3) Lanes: every percussion onset (one some class reaches its own threshold for, or with presence 0.5 or more) is grouped with the ones that sound alike (average linkage of the embeddings, cosine distance up to 0.3; at most 3,000 onsets, the strongest, are clustered and the rest join the nearest group). A group whose onsets lean to one class (on average at least 0.25 likely, and the most likely class of 60 % of them) names all its onsets with it when it is sure of it (on average 0.9 likely): a whole lane alike says more than one onset alone. A group not that sure but sure of the class's family (`[[family]]` of the table: the probabilities of its classes added up, on average 0.5, and the most likely class of 60 % of the onsets in it) is named by the family ("Cowbell or agogo"); else by the unsure class. A lane of a class whose family has a lane too joins it when they sound alike (their mean embeddings less than 0.4 apart, cosine). An onset of a named group also keeps another class of its own at 0.9 or more (a second sound at the same time). An onset of no named group keeps the classes it reaches the threshold of alone (the one that gave 93 % precision on the validation clips; a class that never reached it is never named alone), and a class named fewer than 3 times and by no group (also as a second sound) is a stray: its onsets lose it. A named lane with fewer than 3 % of the percussion onsets and not sure of its name (its hits on average under 0.8 likely; a family lane is never sure) joins the most alike lane (mean embeddings) if that one's name shares its family, and otherwise its onsets lose the name; smallest first, so no lane of a stray handful is left. 4) The percussion onsets left without a name are "Percussion 1, 2...", one lane per group, numbered by hit count (at most 12: the smaller groups and those under 3 hits or 3 % of the percussion onsets join the most alike lane). No percussion onset is dropped, unless no unnamed group reaches 3 hits. Hits of one lane closer than 35 ms become one. 5) Lanes of several drums (congas, bongos, timbales, toms, agogo, wood block, timpani) split their hits by pitch (`drum_hits.tom_fundamental`), which the notes and the viewer show as drum 1, 2... (1 the highest). 6) `velocity` is the hit's strength (what starts at its onset) against the 90th percentile of its lane.

The notes of a percussion part are on MIDI channel 10 (`write_track_midi`) with `end` 0.1 s after `start`, from the table `src/zapada/instruments/data/percussion_sounds.toml` (one lane per instrument, each sound with its note):

| Lanes | Notes (drum 1 is the highest of its lane) |
| --- | --- |
| Kit pieces | kick 36, side stick 37, snare 38, clap 39, hi-hat closed 42, pedal 44 and open 46, toms 50, 47 and 45, crash 49, ride 51 and its bell 53 |
| Latin | bongos 60 and 61, congas 62 (muted) and 63 (open) on drum 1 and 64 on drum 2, timbales 65 and 66, agogo 67 and 68, cabasa 69, shaker 70, guiro 73 (short) and 74 (long), claves 75, wood block 76 and 77, cowbell 56 |
| Orchestral and hand | tambourine 54, triangle 80 (muted) and 81 (open), cajon 88, hand drum (frame drum, djembe, tabla) 89, timpani 90, gong 91, mallets 92, bells 93, steelpan 94 |
| Unnamed | Percussion 1 to 12: 96 to 107 |
| Families (`[[family]]`: a lane sure of the family, not of the instrument) | shakers or tambourine (shaker, cabasa, tambourine) 108, claves or wood block 109, cowbell or agogo 110, hand drums (bongos, congas, hand drum, cajon) 111, bass drum or low tom 112 |

General MIDI has no note for 88 to 94 and 96 to 112: they are the Zapada extension, and each one names the General MIDI note that plays it in the app (`playback_note`: cajon 36, hand drum 64, timpani 41, gong 52, mallets 76, bells 81, steelpan 67; Percussion 1 to 12 `UNKNOWN_PLAYBACK_NOTES`, 75, 37, 76, 56, 54, 39, 77, 70, 67, 60, 68 and 61, distinct short sounds; the families 70, 75, 56, 63 and 36). That is how they sound with a General MIDI soundfont; with the sampled percussion the extension notes that have a recorded stroke of their own (cajon, hand drum, timpani, gong, bells) play it, and the rest their stand-in (docs/app.md, "Sound of the percussion"). A MIDI file exported to another program keeps the extension notes. The percussion viewer draws muted, closed and pedal hits hollow.

### Notes of every track (`transcribe-tracks` stage)

```
zapada-studio transcribe-tracks <work> [--redo]
```

A stage of the band pipeline (`pipeline.TRACKS_TRANSCRIPTION_STAGE`) that needs the 5 separation stages (`pipeline.SEPARATION_STAGES`); the score, made on demand, reads its notes. It transcribes each part the Part menu lists (`zapada.works.parts`) that can be transcribed, with that part's entry and its family's engine: the piano with Transkun and the usual notes (`piano-stem.notes.json` and `piano-stem.mid`, those the score reads), the drums with `drum-hits` on their 6 pieces (`track-drums.*`), or with `percussion-hits` on the whole `drums` track if they are percussion and the rest with SwiftF0, Transkun, YourMT3 or Basic Pitch in `track-<track>.*` plus its entry in `tracks.json`, the same as `transcribe-track`. The curated units of Other (`other/<unit>`) replace the `other` track; without curation the whole `other` is transcribed. Without separation there are no parts and the stage stays "n/a".

It is done when the notes of all its parts exist. Without `--redo` a part that already has notes is not transcribed again (`skip` event of its steps marked `up_to_date`, the first with the `seconds` of its earlier run), unless they are outdated: an audio file of the part is newer than its notes, or the instrument its `tracks.json` entry records calls for another engine than the part's instrument now (`tracks_transcription.has_other_engine`, never for the piano): the person renamed the track to an instrument of another kind (`track_names` of work.json), or gave it its own name back. Then the stage is outdated with the reason `track-instrument-changed` and the Reprocess notice counts it; nothing is transcribed again until the person asks. The GPU parts (Transkun) run one at a time; the CPU ones run side by side in 3 threads (`CPU_PARALLEL_PARTS`). If a part fails, the others go on and the stage exits with an error at the end, and the score does not start: it waits for the notes of all of them.

### `track-<track>.notes.json` and `track-<track>.mid`

The format of `<source>.notes.json` with the source `track-<track>` (for example `track-bass`, `track-drums`). In a curated unit the slash of its key becomes a hyphen, because the source is also the file name: `other/saxophone` gives `track-other-saxophone.notes.json` (and its backup, `backups/<date>-transcribe-track-other-saxophone/`). `velocity` comes from the amplitude the engine gives (1 to 127: Basic Pitch's, Transkun's intensity or, in SwiftF0, the level of the note's strongest frame against that of the strongest note of the track, with a 40 dB range) or from the intensity of the hit. `pedal` is empty. Next to each notes file `track-<track>.mid` is written with the same notes, in the format of `<source>.mid` (a fixed tempo of 120 quarter notes per minute, everything in track 1); the drums go on General MIDI channel 10 (9 counting from 0) and the rest on channel 1. The stage writes it and the backup taken before redoing it copies it; the app does not read it. The library and the pipeline do not use them as notes of the work (`NOTE_SOURCE_ORDER` does not change): each part's viewer shows them.

Optional field `pitch_curve`, in the voices and in the one-line parts whose instrument can glide: the continuous pitch of the part, in MIDI with decimals (60.5 is a quarter tone above middle C), a point every `step` seconds from `start`, `null` where there is no pitch. With SwiftF0 it is one point per frame of the tracker (`step` 0.016) and there is pitch from confidence 0.5; with Basic Pitch, one every 0.0232 s from its contour. It does not change `version`.

An instrument can glide (`Instrument.can_glide`, `instruments.model.GLIDING_FAMILIES` and `GLIDING_INSTRUMENTS`) when it is of the bowed strings or the voices, a trombone (it has slide positions), a clarinet, a saxophone, the fretless bass or the harmonica; never a keyboard, a bandoneon, an accordion or a fretted guitar. In a monophonic part of one of them, `transcribe-track` keeps SwiftF0's curve whichever engine is active: SwiftF0 runs next to the chosen one (not on a measured section), or the curve of earlier SwiftF0 candidates is reused, and the glides found on it (`zapada.transcription.glides.detect_glides`, docs/app.md "Glides") go to the candidates and to each note as `glide`. The voice viewer reads it (`app/viewers/voice/voice_viewer.read_pitch_curve`) once per file date; one that cannot be understood is the error `notes-curve-unreadable`.

```json
{
  "version": 1,
  "source": "track-lead_vocals",
  "notes": [ { "pitch": 62, "start": 12.43, "end": 12.91, "velocity": 71, "hand": null } ],
  "pedal": [],
  "pitch_curve": { "start": 0.0, "step": 0.0232, "midi": [ null, 61.84, 62.03, null ] }
}
```

### Candidates per engine (`track-<track>.<engine>.candidates.json`)

Each pitched transcription saves, next to the active notes, every note its engine gave (already filtered by the entry's range, before leaving a single voice) with its presence score, in `Transcription/midi/track-<track>.<engine>.candidates.json` (for example `track-guitar.basic-pitch.candidates.json`). There is one per transcribed engine and none is deleted when transcribing with another: that way changing engine or sensitivity is instant and no transcription is lost. The drums have no candidates. `transcribe-track` writes it (`zapada.transcription.note_choices.write_candidates`) and the app and `note_choices.apply_note_choice` read it; one that cannot be understood is the error `note-candidates-unreadable`.

```json
{
  "version": 1,
  "source": "track-guitar",
  "engine": "basic-pitch",
  "engine_version": "0.4.0",
  "instrument": "guitar",
  "mode": "polyphonic",
  "dropped_out_of_range": 12,
  "seconds": 21.4,
  "created": "2026-12-05T10:15:00",
  "notes": [ { "pitch": 52, "start": 12.43, "end": 12.91, "velocity": 71, "hand": null, "presence": [ 4, 10, -2, 10 ] } ],
  "discarded": [ [ -11, 10, 3, 10 ] ],
  "pitch_curve": { "start": 0.0, "step": 0.016, "midi": [ null, 61.84 ] }
}
```

- `presence`: the score of the note in the 4 tests, in order: active stretches, bleed, noise and engine. Each number is the highest strictness level at which the note still passes that test, from -10 (much more permissive) to 10 (much stricter); -11 means it does not pass even the most permissive one. Level 0 is exactly the measured presence threshold cut. Each level moves its test one step: the threshold of the stretches and the range against the mix 1.5 dB, the bleed 1 dB, the ratio of the bands to their neighbors 0.5 dB, the flatness 0.5 dB and the share of stable frames 4 points (`note_presence.*_PER_LEVEL`). The engine test is the engine's own threshold: 10 for a note its usual pass gave, and for a note only its permissive pass gave, the level of the loosest threshold that found it, -1 to -10 (`engine_levels.level_from_value`; Basic Pitch scales its onset peak between its usual onset threshold, 0.5, and the permissive pass's, 0.3; SwiftF0 has passes at confidence 0.25, 0.2 and 0.15, levels -4, -7 and -10, under its usual 0.3). YourMT3 and Transkun have no threshold of their own: their notes are all 10. Candidates written before the engine test have 3 numbers and read as 10 in it.
- A note is shown with sensitivity `s` (from -10 to 10, 0 by default; more sensitivity, more notes) if its scores reach level `-s`. Otherwise, it counts in `dropped_silent`, `dropped_bleed`, `dropped_noise` or `dropped_engine` by the first test it fails, in that order (the same as the presence threshold, then the engine's).
- `notes`: the engine's notes after joining the pieces of its held notes (with `pieces`, as in `notes.json`; a joined note keeps the highest engine level of its pieces), only those shown at some sensitivity (all their scores at -10 or more). `discarded`: the scores of the others, without the note, so that the counts of discarded notes stay exact.
- `pitch_curve`: the voice's, the same as in `notes.json`, if the engine gave it; in a part that can glide, SwiftF0's.
- `glides` (optional, in a part that can glide): every glide found on the curve, in the format of a note's `glide`. Choosing the notes attaches each one to the note it leaves (`glides.attach_glides`): the note that sounds at `from` when it starts, with a note at `to` that sounds when it ends (or the same note, when the glide stays inside it); the notes the glide crosses are the engine reading the slide and are left out (those between its 2 pitches, and any other but the one it reaches that lies whole within it), and the note it leaves lasts until the one it reaches starts.
- `dropped_out_of_range`, `engine_version`, `seconds` and `created`: those of that engine's transcription.

The active file (`track-<track>.notes.json` and its `.mid`) is still "the notes of the track" everyone reads: changing the sensitivity or the engine in the viewer rewrites it from the candidates (with the entry's range already applied, and a single voice in the monophonic ones after the sensitivity, as before) and updates its entry in `tracks.json`.

### `tracks.json`

Manifest of the transcribed tracks: where each notes file came from. It is rewritten whole and atomically (to a temporary file that is renamed) each time a track finishes, with the lock `.tracks.json.lock` held (the app and the transcription subprocesses update it at the same time); the other entries do not change.

```json
{
  "version": 1,
  "tracks": {
    "bass": {
      "source": "track-bass",
      "file": "Transcription/midi/track-bass.notes.json",
      "instrument": "bass-4-string",
      "instrument_choice": "suggested",
      "mode": "monophonic",
      "engine": "swift-f0",
      "engine_version": "0.3.0",
      "stems": [ "bass" ],
      "origin": { "kind": "stem", "files": [ "Transcription/stems/bass.flac" ] },
      "notes": 812,
      "dropped_out_of_range": 37,
      "dropped_silent": 3,
      "dropped_bleed": 0,
      "dropped_noise": 1,
      "seconds": 4.1,
      "created": "2026-12-02T10:15:00"
    }
  }
}
```

- The key is the requested track (`--track`). `file` is relative to the work folder.
- `engine`: `swift-f0`, `basic-pitch`, `transkun`, `yourmt3` (each with its `engine_version`), `drum-hits` (our own detector; `engine_version` is the version of its rule, which separates the open hi-hat and the toms by their fundamental; version 2 adds the percussion beside the kit) or `percussion-hits` (every sound in its own lane; version 2 transcribes the tracks of split percussion each on its own and adds the floor of the onsets).
- `lanes`: only for `drum-hits` on `drums` and `percussion-hits`, the hits per lane (`{"congas": 157, "cowbell": 40, "percussion-1": 105}`, lane ids of `percussion_sounds.toml` or `percussion-<n>`). For a kit, only the lanes beside it; `{}` if there are none.
- `instrument`: the id of the catalog entry it was transcribed for, or `null` when the instrument is unknown (`other` with no units, a unit whose head names no sheet): it is transcribed with the generic profile (`track_notes.UNKNOWN_INSTRUMENT_PROFILE`) and `transcribe-track` runs without `--instrument`. An old entry with `roll` chosen as `suggested` follows the current suggestion on reading.
- `instrument_choice`: who chose `instrument`: `user` (the person, on purpose: it is kept when transcribing again) or `suggested` (the automatic suggestion of that time: the Part menu replaces it with the current suggestion, for example the curation's). `transcribe-track` receives it with `--instrument-choice user|suggested` (by default `user`, because whoever types `--instrument` by hand chooses it). See docs/app.md, "Part menu".
- `stems`: the tracks that were read (the 6 DrumSep ones plus `drums` for the whole kit, the kept DrumSep tracks plus `drums` for split percussion, `drums` for percussion not split, the unit's key in a curated unit).
- `origin`: where the audio came from. `kind` is `stem` (a track of `stems.json`; the percussion's `drums`), `drum-pieces` (the 6 pieces of the drums, plus `drums.flac` for the whole kit), `percussion-tracks` (the kept DrumSep tracks of percussion, plus `drums.flac` for the floor), `curated-unit` (a curated unit of Other) or `mix` (the original audio, read in place of the track of a solo instrument, see "Solo instrument"), and `files` its files, relative to the work folder. A `mix` origin adds `track`, the origin of the separated track it stands for: `{"kind": "mix", "files": ["Transcription/audio.wav"], "track": {"kind": "curated-unit", "files": [...], "unit": "other/violin", "name": "Violin"}}`. A curated unit adds `unit` (its key) and `name` (its name, the curation's or the user's answer, stored in English): `{"kind": "curated-unit", "files": ["Transcription/stems/heads/other/saxophone.flac"], "unit": "other/saxophone", "name": "Saxophone"}`.
- `dropped_silent`, `dropped_bleed` and `dropped_noise`: notes discarded by the presence threshold, for falling where the track does not sound, for being an echo of another track and for being noise or separation artifacts (above). Only on pitched tracks transcribed with the presence threshold; nobody requires them on reading.
- `seconds`: how long the job took. `created`: local date, ISO 8601 without a zone.
- On pitched tracks: `recommended_engine` (the automatic engine: the candidate whose notes scored best against the track's audio, or the entry's first candidate, `track_notes.transcription_engine`, when only one engine ran), `engine_choice` (`automatic` while the active engine follows `recommended_engine`; `user` once the person picked an engine by name, which then stays when transcribing again; an entry without it is automatic if its engine is the recommended one and the person's otherwise, `track_notes.engine_choice_of`), `engine_scores` (when 2 or more engines were scored: per engine, its score and the measures behind it, all from 0 to 1 and rounded to 3 decimals, `{"basic-pitch": {"score": 0.838, "coverage": 0.903, "pitch_precision": 0.909, "onset_precision": 0.699, "onset_recall": 0.768, "spectral_support": 0.967, "silence": 0.021, "notes": 1146}}`; `notes` is how many it shows at sensitivity 0; see docs/app.md, "Automatic engine choice"), `dropped_engine` (the notes only the engine's permissive pass gave that the chosen sensitivity leaves out), `sensitivity` (the chosen sensitivity, from -10 to 10; 0 is the presence threshold cut) and `candidates`, an object with one record per transcribed engine: `{"basic-pitch": {"file": "Transcription/midi/track-guitar.basic-pitch.candidates.json", "engine_version": "0.4.0", "seconds": 21.4, "created": "2026-12-05T10:15:00"}}`. `engine` is the active engine (the one that gave the notes in `file`) and `notes` and `dropped_*` are those of the chosen sensitivity. If the track is transcribed again with another entry, `candidates` starts again and `sensitivity` goes back to 0.

### Lines of a section (`<track>~<n>`)

A section is a track with several voices of the same timbre: the backing vocals, 3 trumpets in a curated head. After transcribing a track whose entry is voice, brass, woodwind or bowed strings (`section_split.is_section_instrument`; never the drums, the keyboards, the guitars or a curated family with children), `transcribe-track` and `transcribe-tracks` count its lines with the active notes (`section_lines.count_lines`, without the high overtones of `section_polyphony.drop_high_overtones`): 1 if less than 25 % of the time with notes has 2 voices or more (`SECTION_SHARE`); otherwise, the smallest number k (up to 4) such that less than 5 % of the time has more than k voices (`LINE_OVERFLOW_SHARE`). With 2 or more, the track is split into lines (step `split-lines`); with 1, any lines it had are deleted. Transcribing the section again splits it again. Changing its sensitivity or engine keeps the lines of the last transcription.

The lines are always computed, and they are tracks (mixer, Tracks panel, Part menu, spectrograms) when the section is split (R5 of "Track tree", `track_tree.shown_lines`): by themselves when every line is clean (`is_clean`) and the split mode is `split-automatically`, otherwise once the user split it (`split` in the curation's `user_decisions`, "Curation"); `join` keeps it one track. Until then the section is one track and the Tracks panel offers Split into lines when it has 2 or more. A work without `curation.json` (separated before the curation existed) cannot save a choice: its sections follow the rule alone.

Each line `<n>` (1 the highest) is a child track of the section with the key `<track>~<n>` (`backing_vocals~1`, `other/trumpet~2`); the `~` separates it from the parent, because a curated unit already carries a slash. Its notes source is the parent's with the same suffix (`track-other-trumpet~2.notes.json` and `.mid`, the usual format) and its audio, `Transcription/stems/lines/<track with the slash as a hyphen>/line-<n>.flac` (stereo, at the section's rate), with the harmonic mask of `zapada.transcription.line_audio`; what no line explains stays in `rest.flac` of the same folder (it is not a track: it is there to listen to). The lines plus the rest add up to the audio of the section.

In `tracks.json` the section's entry adds `lines` (how many) and `voices` (the share of the time with notes that has 1, 2, 3, 4 and 5 or more voices); each line has its entry, with the parent's data entry and an `origin` of kind `section-line`:

```json
"other/trumpet~1": {
  "source": "track-other-trumpet~1",
  "file": "Transcription/midi/track-other-trumpet~1.notes.json",
  "instrument": "trumpet-bb",
  "instrument_choice": "suggested",
  "mode": "monophonic",
  "stems": [ "other/trumpet" ],
  "origin": { "kind": "section-line", "files": [ "Transcription/stems/lines/other-trumpet/line-1.flac" ],
              "section": "other/trumpet", "line": 1 },
  "engine": "basic-pitch",
  "notes": 134,
  "conflict_share": 0.094,
  "is_clean": true,
  "seconds": 21.3,
  "created": "2026-12-07T02:10:00"
}
```

- `conflict_share`: the share of the line's energy in bins that another line also claims (at least half of its weight); `is_clean` is `conflict_share` at most 0.15 (`line_audio.CLEAN_CONFLICT_SHARE`, measured in docs/app.md, "Sections: lines").
- A line is not transcribed on its own (the Part menu shows it without "Transcribe") nor is it a lane of the multitrack: the lane is the section, which shows its lines stacked.
- In the mixer a line sounds like a curated unit relative to its parent: with everything at its value it adds nothing, and lowering or muting it subtracts its audio from the section (see "Mixer state"). If the line chosen in Play along is not clean, the whole section is muted and the other lines play with their MIDI audio (`<track>~<n>#midi`).

Note engines per track, each one in its environment, with the same output: they emit the progress protocol (steps `load-model`, `read-audio`, `transcribe` and `find-notes`) and write the raw events (`{"engine", "engine_version", "events": [{"pitch", "start", "end", "amplitude"}], "pitch_curve": ...}`, amplitude from 0 to 1). It is an intermediate file in a temporary folder: the range filter, the single voice and the intensity are applied by `src/zapada/transcription/track_transcription.py`, which chooses the engine and builds the command (`engine_command`).

- `engines/pitch/transcribe_pitch.py <audio> <output.json> [--engine basic-pitch|swift-f0] [--curve] [--low N] [--high N]`: Basic Pitch (the default) or SwiftF0; `--low` and `--high` are the entry's MIDI range, where SwiftF0 looks for the pitch. The models are the `nmp.onnx` that the `basic-pitch` package brings and the `model.onnx` that `swift-f0` brings, verified by sha256 before loading them (`pitch-model-invalid` if they do not match).
- `engines/transkun/transcribe_events.py <audio> <output.json>`: Transkun with the functions of `transcribe_audio.py`, on the GPU if there is one; the amplitude is its intensity over 127 and the pedal is not used.
- `engines/yourmt3/transcribe_events.py <audio> <output.json>`: YourMT3 (YPTF.MoE+Multi, noPS) on the GPU if there is one, with the code of `engines/yourmt3/vendor_yourmt3` (Apache-2.0) and the weights `last.ckpt` (561544628 bytes), downloaded at the first start (or on first use in a development copy) by `model_downloads` from `separation_models.json` (entry `yourmt3-moe-multi`, a fixed commit and a verified sha256). It gives no note probability or intensity: the amplitude is constant (0.5) and the drum notes and those with zero duration are discarded. `engine` is `yourmt3`.

## <source>.hands.json

Manual corrections of the hand of the notes of a source, in `Transcription/midi/<source>.hands.json`. The file only exists while there are corrections (if they are all undone, it is deleted).

```json
{"version": 1, "overrides": [{"pitch": 60, "start": 1.234, "hand": "L"}]}
```

- `pitch`: MIDI note 0 to 127. `start`: start in seconds, rounded to 3 decimals. `hand`: `"L"` or `"R"`.
- They are applied after splitting the hands (`assign_hands`) when reading the source. Each correction applies to a single note: the closest one with the same `pitch` within 0.05 s that no other correction has taken.
- A correction without a note (the transcription changed and that note is no longer there) is kept in the file and does nothing; if the note comes back, it is applied.
- It survives reopening the work, splitting the hands again and transcribing again, as long as the note still matches.
- Each time the app saves the file it rewrites `<source>.mid` with those hands (track 2 = left), keeping the date of the `.mid`, because the sound does not change and the audio already rendered is still valid. Every MIDI export uses the corrected hands.

## Full score: score/<source>.musicxml and score/<source>.parts.json

`score` builds a single score with **all** the instruments of the work. `<source>` is the usual one (`piano-stem`, `audio` or `midi`, the first that exists; `piano-stem` if the work only has the tracks of a band): that way whoever reads `score/<source>.tempo.json` or the PDF always finds the same names. A work without transcribed tracks (a piano solo, a MIDI) gives the piano score; passing it a source by hand (`zapada-studio score <work> audio`) does too.

The texts the score writes go in the app's language: the composer (`Automatic draft`) and the name of the staff of each hand of a keyboard (`{part}, right hand` and `{part}, left hand`, where `{part}` is the name of the part). The app passes them with `--composer`, `--right-hand` and `--left-hand` (`zapada.works.pipeline.ScoreDraftLabels`); without those options, as when running `zapada-studio score` by hand, they stay in English.

The parts come from `zapada.score.score_parts.select_score_parts`: one per track of `parts.available_parts` that has notes (`midi/track-<track>.notes.json`, or `piano-stem` for the piano) and is not muted. A track without notes or muted does not go in. The order, defined only once in `SCORE_FAMILY_ORDER`, is the score order: winds (woodwinds, harmonicas and brass), percussion (pitched before the drums), voice, keyboards, plucked strings, bass and bowed strings; within each group, the catalog order and then the track.

| Family | Staff | Clef | Pitch |
|---|---|---|---|
| keyboard (piano, organ, harp, accordions) | grand, one part per hand (`hand` of the notes, with the corrections of `<track>.hands.json`) | treble and bass | concert |
| guitar | one | treble 8vb | concert |
| bass | one | bass 8vb | concert |
| drums | percussion, one line per piece according to `percussion_pieces.toml` (x note head on cymbals and hi-hat, x with a circle for the open hi-hat) | percussion | |
| voice | one, with the lyrics of `lyrics/lyrics.json` on the lead vocals (`lead_vocals`, or `vocals`) | treble (8vb if the entry asks for it, like the tenor) | concert |
| the rest | one | by the entry's written range: treble, bass; the viola, alto | see below |

The transposition is that of the catalog entry (sounding minus written). If it is by octaves (guitar, bass, tenor: -12; piccolo: +12) the notes stay at their real pitch and the octave goes in the clef. If not (B-flat clarinet -2, saxes, horn), the part is written in its key: the notes and the key signature shifted, and the MusicXML carries `<transpose>`.

`score` writes `score/<source>.parts.json` next to the MusicXML and the viewer reads it to show a single part:

```json
{ "version": 1, "source": "piano-stem",
  "parts": [ { "track": "lead_vocals", "name": "Tenor", "instrument": "tenor", "family": "voice",
               "staff": "single", "clef": "G-1", "transposition": 0, "notes": 653, "parts": [1] },
             { "track": "piano", "name": "Piano", "staff": "grand", "parts": [2, 3] } ] }
```

- `parts` of each entry: the indices (from 0, in order) of its `<part>` elements in the MusicXML; a keyboard carries two.
- `lanes` (percussion parts only): the instrument of each of those `<part>` elements, in the same order: `drum-set` for the drum set staff of a kit, or the lane id of the percussion viewer (`percussion_sounds.toml`) for a 1-line staff. The drums and percussion Score names each staff with it; a draft without it names only a part with a single staff.
- The syllables of the lyrics go on the note that starts closest to their start (a 0.35 s window, one per note); those that fall on none are reported on stderr.
- The `score` step depends on `midi/<source>.notes.json`, `midi/<source>.hands.json`, every `midi/track-*.notes.json` and `midi/track-*.hands.json`, and `lyrics/lyrics.json`: transcribing a track again leaves the score out of date.

## score/<source>.tempo.json

`score` writes it each time it builds a draft: the tempo map used to quantize.

```json
{
  "version": 1,
  "source": "alignment",
  "span": [5.03, 552.75],
  "beats": [5.03, 6.12, 7.2],
  "measures": [ { "number": 1, "time": 5.03, "start_beat": 0, "beats": 4 } ],
  "alignment": { "reference": "score/omr.musicxml", "score_events": 2160, "performance_events": 2526,
                 "matched_events": 1879, "path_cost": 0.167, "released_measures": [] },
  "downbeats_used": 0,
  "placeholder_measures": [23, 25]
}
```

- `source`: `alignment` (OMR score), `alignment+downbeats` (the same, corrected with the downbeats of `markers.json`), `downbeats` (marked downbeats and Beat This beats), `beat_this` (Beat This only: the work's beat map, `score.beat_map`, with the tracker's missed and extra beats repaired per section, and one meter for the whole draft, `score.meter`, the same bars as the exported score, so a passage where the tracker hears a downbeat every 2 beats writes no 2/4 bars) or `fixed` (an estimated fixed tempo, without audio).
- `beats`: seconds of each beat of the draft (a quarter note of the written meter); the last one is the end of the last bar.
- `measures`: per bar, its number, the start second, the index of its first beat in `beats` and how many beats it has (numerator in quarter notes).
- `span`: stretch in seconds the draft covers; notes with an attack outside it are left out. `null` with `beat_this` and `fixed`, which cover all the notes.
- `alignment`: only with alignment (otherwise `null`); `matched_events` are the score events that stayed as anchors of the map. `released_measures`: bars the alignment piled up and that were left without anchors, spread at the neighboring tempo. `placeholder_measures`: bars the OMR lost and that were put back empty (only with alignment).
- With `downbeats`, also `tracked_measures_after_downbeats`: bars that continue with the Beat This downbeats after the last marked one. With `beat_this` and `fixed`, `typical_measure_beats` (the meter: the beats of every whole bar).

## <source>.mid

MIDI type 1, PPQ 480, fixed tempo 120 BPM (1 beat = 0.5 s), so ticks translate to seconds without a tempo map. Track 0: tempo. Track 1: right hand, or everything if there are no hands. Track 2: left hand if it exists. Pedal as CC64 on track 1. The glides of the notes (`glide`) are pitch bend (`notes_io.build_note_track`): a track with glides starts with RPN 0 at a range of 12 semitones (CC 101 and 100 at 0, CC 6 at 12, CC 38 at 0, then CC 101 and 100 at 127), each point of the curve is a pitch bend relative to the note that sounds (the one it leaves, then the one it reaches), held until the note it leaves ends, and the bend goes back to 0 after each glide. A track without glides carries neither. The export of the work (`midi_export`) and the renders of the parts go through the same function. In the MusicXML of the draft and the exported score a glide is a `<glissando type="start">` on the note it leaves and `type="stop"` on the one it reaches, with `line-type="solid"` (docs/app.md, "Glides"). Exception: `omr.mid` and `notation.mid` carry the score's tempo (metronome mark, tempo word, 120 or the manual one; see docs/omr.md), with ticks = quarter notes times 480 and a `set_tempo` for each tempo change of the score (track 0 can have several).

## Renders of the parts (`midi/renders/<source>.<key>.flac`)

Cache of the MIDI audio of each part with the sound of its data entry (`src/zapada/audio/part_audio.py`, `zapada-studio render-parts`; docs/app.md, "Sound of each instrument"). One per part with notes, where `<source>` is the notes source of the lane (`track-bass`, `track-other-violin`). A track whose notes are the drums' (a drum piece, a DrumSep track of percussion, a percussion instrument) is a part too, with the drum kit sound: its notes are those of the drums' `.notes.json` in its lanes (`track_notes.derived_notes`) and its `<source>` is its own (`track-toms`, `track-drums-congas`); its level is matched to its own audio, or to -20 dBFS when its sound is inside the drums'.

- **Audio**: 16-bit PCM FLAC, stereo, at the rate of `stems.json` (44.1 kHz without a manifest) and of the exact length of its lane's track, so that the mixer adds it like one more source (`<track>#midi`). Level matched in RMS to the track's, with a peak of -1 dBFS at most.
- **Key**: the first 16 hexadecimal characters of the SHA-256 of the render version (`RENDER_VERSION`, 2 since the Karoryfer sample folder is staged as a relative path: the renders of the guitar and the other `$sample_dir` sounds that came out silent with a space in the sounds path are made again), the sound (`sfz:<path>` or `gm:<program>` or `gm:percussion`), the size and date of the SFZ and of the soundfont, the rate, size and date of the track's audio and the bytes of the part's `.notes.json` (for a track derived from the drums, also its id and lanes). Changing the Sensitivity or the Engine rewrites the notes, so the key changes; installing an SFZ or changing the entry does too.
- **Invalidation**: a render is only used if its key is the current one; writing a new one deletes those of the same source with another key. It is written first to a temporary folder inside `midi/renders/` and moved to the final name, so there is never a half-written one with a valid name. Deleting the folder is safe: it is rendered again.
- **Command output**: one line `<track>\t<path>` per up-to-date render; the progress goes through the progress protocol (step `render-parts`, unit `tracks`). It exits with 1 if any part failed (the others are rendered anyway).

## Sung lyrics (`singing/<track>.flac` and `singing/<track>.json`)

The lyrics of the work sung by the CHiAKi voice (DiffSinger, through OpenUtau-Chiaki's command line) over the melody of the lead vocals: the `sing-lyrics` step (`zapada.singing.sing_lyrics`, on the processor), made on demand from the source control of the lead vocals or the Change sound menu of that track. Today the only `<track>` is `lead_vocals`.

- **Inputs**: `lyrics/lyrics.json` (its syllables with the times the viewers use, `lyrics.timeline`, and its `language`) and `midi/track-lead_vocals.notes.json`. Both are fingerprinted (`inputs` of the step record), so correcting the lyrics or the notes makes the sung track outdated.
- **Score** (`singing/sung_score.py`, "variant A"): each syllable keeps its start and end; its pitches are the lead vocals notes that overlap it, clipped to it, so several notes under one syllable are a melisma (the first note sings the syllable and the others `+`, the same syllable held). A piece shorter than 0.12 s joins the piece before it, a silence shorter than 0.25 s to the next syllable closes, a syllable without any note takes the pitch of the nearest note and a note under no syllable is not sung. Notes shorter than 0.06 s are ignored and a pitch outside G#2 to G#5 moves by octaves into it. Chinese and Japanese words are sung one character per note. Punctuation and digits are dropped from the syllables.
- **Phonetics**: the OpenUtau phonemizer of the lyrics' language (`singing/phonemizers.py`): the 12 languages the voice was trained on that have one (es, en, it, fr, de, pt, zh, ja, ko, ru, uk, th), Finnish, Latin and the extra languages of the voice (ca, gl, id, ms, eo, sw, haw, mi, be, bg, mk, sr, hr, bs, lo). Any other language skips every step with `singing-language-unsupported` and the Steps panel shows the step as not applicable.
- **Render**: OpenUtau renders the whole song once on the CPU (steps 20, 40 and 10 as the voice recommends, the voice's own pitch curves, seed 1), with the progress in phrases (unit `segments`). It runs with its home and data folders inside a temporary folder of the `cache` location, removed at the end. Lyrics its phonemizer cannot read are left silent and listed; if none can be read, `singing-phonemes-failed`.
- **Audio**: 16-bit PCM FLAC, stereo, at the rate of `stems.json` and of the exact length of the lead vocals track, aligned with t=0 of the work and matched in RMS to that track with a peak of -1 dBFS at most, so the mixer adds it as one more source (`<track>#sung`) that follows the speed and the transposition like every track.
- **Description** (`singing/<track>.json`, format `SUNG_LYRICS_VERSION` = 1):

```json
{"version": 1, "track": "lead_vocals", "language": "es", "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerSpanishPhonemizer",
 "voice": "CHiAKi", "voice_version": "1.8", "engine": "OpenUtau-Chiaki 1.2.1", "credit": "Vocal: CHiAKi (DiffSinger)",
 "syllables": 555, "notes": 642, "melisma_notes": 87, "nearest_note_syllables": 4, "dropped_notes": 3,
 "shifted_notes": 0, "phoneme_errors": 0, "unread_lyrics": [], "render_seconds": 153.5}
```

`credit` is the line the voice's terms ask for wherever the sung track is published (docs/licenses.md). `unread_lyrics` lists up to 20 of the lyrics the phonemizer could not read; `phoneme_errors` counts them all.

## analysis/beats.json

The beat of the song, written by the `beats` step (`zapada-studio beats <work-folder>`, `engines/omr/omr_tools/beats_cli.py`; stage `beats`, GPU, needs only the audio; the import of a recording queues it right after `analyze`, and it is part of the remaining steps, right after `analyze`). It computes the frame activations of `audio.wav` with Beat This, decodes them into beats and bars with our bar pointer model (`zapada.score.beat_decoding`, see "Beat decoding" in docs/app.md) and writes them atomically.

```json
{ "version": 1, "source": "beat_this", "beats": [0.52, 1.01, 1.5], "downbeats": [0.52, 2.49] }
```

- `beats`, `downbeats`: seconds, ascending; the downbeats are a subset of the beats.
- It is the decoded beat: beats one beat length apart (syncopated accents and off-beats are not beats, a beat that did not sound is filled), bars of 3 or 4 beats with one meter per stretch that changes only after several bars, and a tempo that may move from beat to beat. Version 1 of the step wrote the peaks of Beat This as they came (bars of 1 to 7 beats): a work made by it shows the step as outdated, Reprocess decodes the beats again and the chords follow them (their fingerprint reads this file). The metronome, the bar lines of the viewers (falling notes, stage, multitrack ruler and the video export), the tempo of the MIDI export and the score step read it through the beat map (`src/zapada/score/beat_map.py`), which repairs the tracker's mistakes section by section (a doubled or half-time stretch, a missing beat), smooths the interval of neighboring beats with a local fit and takes the accents from the downbeats with a meter per section. Nothing of that is written: the map is computed from this file and from `analysis/structure.json` when it is needed.
- The `score` step reuses it as long as it is newer than `audio.wav` and writes it when it has to track.
- Errors: `beats-audio-missing` (no `audio.wav`, run the fetch), `beats-not-found` (Beat This found no beats) and `beats-unreadable` (the file is not valid).

## score/<source>.sync.json

The sync anchors of the score with the recording. The app writes it (`src/zapada/score/score_sync.py`) each time the person taps a bar, drags or removes an anchor, builds the table or empties it, and the score viewer reads it when opening the score. No CLI command writes it.

```json
{
  "version": 1,
  "measure_count": 4,
  "anchors": [
    { "measure": 0, "seconds": 0.0, "origin": "manual" },
    { "measure": 1, "seconds": 3.0, "origin": "manual" },
    { "measure": 3, "seconds": 9.0, "origin": "auto" }
  ]
}
```

- `measure_count`: how many bars Verovio counts in the score that was synced. If the score being opened counts a different number (it was imported again, for example), the file is ignored and logged; the next edit replaces it.
- `anchors`: sorted by `measure`. `measure` is the index from 0 in the order of Verovio's timemap (not the printed bar number) and `seconds` the second of the recording at which that bar starts (4 decimals). `origin` is `auto` if it came from building the table from the detected beats and `manual` if the person tapped or dragged it.
- With 2 or more increasing anchors (bar and seconds), the score's time comes from them: between two anchors the time runs linearly in quarter notes and outside them it follows the slope of the closest stretch. With fewer, the score follows the usual tempo (`tempo.json`, the MIDI or 120 quarter notes per minute) and the notes of `notes.json`. With anchors, the time of the notes comes from the anchors and not from `notes.json`.
- Building: with the table empty, "Sync the score with the recording" builds one anchor per bar from `<source>.tempo.json` (`measures[].start_beat` on `beats`) if it counts the same bars as the score and, if not, from the downbeats of `markers.json` (the first one is bar 1).
- Atomic write (see "Writes"). An anchor out of order with its neighbors is ignored on reading; those that no longer fit (a tap that crosses others) are removed when writing.

## score/<source>.report.json

`import-score` writes it next to the MusicXML (`omr` or `notation`) and `set-tempo` updates it.

```json
{
  "tempo": { "bpm": 55.0, "source": "word", "word": "adagio" },
  "repair": { "measures_repaired": 13, "tuplets_inferred": 13, "tuplets_completed": 1, "notes_cut": 49 }
}
```

- `tempo.bpm`: initial quarter notes per minute of the MIDI and of notes.json (the later changes of the score are in the MIDI). `tempo.source`: `metronome`, `word` (with `word`), `default` (120) or `manual` (set by the user with `set-tempo`, between 20 and 300).
- `repair`: what the repair of the MusicXML read from an image did; `null` in digital notation. `notes_cut` are the discarded notes (it gives the notice when the work opens). If the file is missing, the app treats it as empty.

The rendered audio of a score is `audio.wav` at the root of the work (there is no `midi/<source>.wav`).

## analysis/cqt.json

```json
{
  "version": 1,
  "duration": 586.0,
  "pixelsPerSecond": 40,
  "tileSeconds": 60,
  "minPitch": 21,
  "maxPitch": 108,
  "binsPerSemitone": 3,
  "tiles": ["cqt-000.png", "cqt-001.png"]
}
```

Each tile covers `tileSeconds` seconds (the last one can be shorter): width = `tileSeconds * pixelsPerSecond`, height = `(maxPitch - minPitch + 1) * binsPerSemitone`. The bottom row is the lowest note. Grayscale in normalized dB (black = silence). Rewriting the spectrogram deletes the `cqt-NNN.png` tiles the new index no longer names.

## analysis/tracks/<track>/cqt.json

Spectrogram of each kept track of a separated work (the vocals, the bass, a Mega unit...). The `analyze-tracks` step of the pipeline (`zapada-studio analyze-tracks <work> [--force] [--workers <n>]`, `zapada.audio.analyze_tracks`) computes all of them in a single process, as soon as the curation gives the first tracks (it requires only `curate-stems` and runs on the CPU alongside the GPU separations), with a pool of worker processes (one track each, as many as the CPU threads of Settings, `ZAPADA_CPU_THREADS`). Each one is written with the same format as `analysis/cqt.json` and its `cqt-NNN.png` tiles in the same folder; `zapada-studio analyze-track <work> --track <track>` (`zapada.audio.analyze_track`) does the same for one track by hand. The folder name is the key of the track with the slash of a curated unit as a hyphen (`bass`, `other-saxophone`); the audio comes from the same table the mixer uses (`mix_source_paths`: tracks of `stems.json`, units of the curation and section lines).

The index adds 3 fields that say which audio it came from, like the peaks cache:

```json
{
  "source": "stems/bass.flac",
  "source_size": 10485760,
  "source_mtime_ns": 1765380000000000000
}
```

- `source`: the track's file, relative to `Transcription/`. `source_size` and `source_mtime_ns`: its size and its date when it was computed.
- If the track's file changed (another separation or curation rewrote it, or the track now comes from another file), the index is stale and `analyze-tracks` computes it again. With every index up to date, `analyze-tracks` does nothing (its step `cqt` in `skip` marked `up_to_date`) unless `--force`; `analyze-track` of one track does the same (steps `cqt` and `write-tiles` in `skip` marked `up_to_date`). A track that no longer has audio leaves the list and the spectrogram goes back to the mix; asking for it anyway through `analyze-track` fails with `track-audio-missing`.
- `analyze-tracks` is done when every kept track has an index made from its current audio and no separation that adds tracks is pending (`pipeline.pending_separation_stages`: `separate-vocals`, `separate-drums` or `separate-others` that apply to the work and never ran; one left on demand is not waited for), so the step state, its row in the import dialog ("6 of 14 tracks  ·  Waiting for Fine separation: drums") and the Steps section read as unfinished until the last track exists. A family split or joined by hand adds or removes tracks, and the app asks for the spectrograms of the new ones at once, also when a batch was running. It is incremental: the app runs it again whenever a step that adds or rewrites tracks ends (`pipeline.TRACK_SPECTROGRAM_TRIGGERS`: `separate-stems`, `curate-stems`, `separate-vocals`, `separate-drums`, `separate-others` and `transcribe-tracks`, which writes the section lines) and some track still lacks its index, and whenever a curation (sensitivity, a decision of the person) changes the tracks: it computes only the new or changed ones and deletes the folders of the tracks that are no longer part of the work (the curation discarded them). The app deletes those folders itself, without a job, as soon as the curation changes. The same follow-up mechanism (`pipeline.FOLLOW_UP_TRIGGERS`, `pipeline.needs_follow_up`, `TaskSession.refresh_follow_ups`) runs `transcribe-tracks` again after `separate-vocals`, `separate-drums` and `separate-others`, `chords` after `separate-others`, `transcribe-tracks` and `beats`, and `structure` after `lyrics` or `chords` (never over sections edited by hand): once the previous run of the step ended (done or failed, not cancelled) and the step still has something to do, it is queued again in the same row. A separation run by hand from the Work panel (`separate-vocals`, `separate-drums` or `separate-others`) carries the same follow-ups (`pipeline.follow_up_stages`, the transitive closure of `FOLLOW_UP_TRIGGERS`, in `TaskRequest.follow_up_stages`): when it ends they join its progress dialog, each only if `needs_follow_up` says it has something to do.
- If some track fails, the others are still written and the step ends with the error `track-spectrogram-failed` (`tracks`: the failed ones).
- It is a cache: the whole `analysis/tracks/` folder can be deleted and the step computes it again; redoing the step keeps no backup.

## analysis/chords.json

Chords of the work at 2 levels, read by a hybrid model (`zapada.chords`): per beat it fuses what the harmonic mix sounds like (NNLS Chroma ported to NumPy) with the transcribed notes of the parts that accompany and the lowest note of the bass part, and decodes a general level and an expanded one. The `chords` stage writes it (`zapada-studio chords <work>`), which needs `audio.wav` and the CPU and uses what else there is: the separated tracks, `analysis/beats.json` (with the bars marked in `markers.json`) and the notes of the parts. The analysis runs only in that subprocess (`zapada.chords.analyze` and `nnls_chroma`); the app reads and writes this file and never imports those modules. It is among the missing steps that run on their own (it is cheap and does not use the GPU) and can also be requested from the chord panel. Atomic write.

```json
{
  "version": 2,
  "engine": "zapada-hybrid",
  "audio": "harmonic",
  "parts": { "piano": "accompaniment", "guitar": "accompaniment", "bass": "bass", "lead_vocals": "melody" },
  "audio_only": false,
  "key": "A minor",
  "tuning_hz": 440.31,
  "general": [ { "start": 0.0, "end": 3.71, "symbol": "Am7", "root": 9, "bass": null, "suffix": "m7" },
               { "start": 3.71, "end": 7.43, "symbol": "C/E", "root": 0, "bass": 4, "suffix": "" } ],
  "expanded": [ { "start": 0.0, "end": 2.79, "symbol": "Am7", "root": 9, "bass": null, "suffix": "m7", "general": 0, "passing": false },
                { "start": 2.79, "end": 3.71, "symbol": "Am9", "root": 9, "bass": null, "suffix": "m9", "general": 0, "passing": false },
                { "start": 3.71, "end": 7.43, "symbol": "C/E", "root": 0, "bass": 4, "suffix": "", "general": 1, "passing": false } ]
}
```

- `audio`: the audio the chords were read from: `harmonic` is the harmonic mix, the sum of the separated tracks the curation kept (`curation.json`, with the tracks the user recovered) whose heads are neither percussion nor voice in the taxonomy (`zapada.separation.curation`: so `drums` and `vocals` never enter, and neither does a discarded track), at the sample rate and level of `audio.wav`; the saved heads of `other` that are percussion or voice (`heads` of `curation.json`) are subtracted from `other.flac`. `mix` is the whole `audio.wav`, used only when no track can be read (the separation failed); the `zapada-studio chords` command alone falls back to it if there is no separation.
- `parts`: the parts whose notes entered the evidence, with their role (`zapada.chords.harmony_parts`): `accompaniment` (keyboards, guitars, the piano, choirs and backing vocals, sections split into lines), `bass` (the `bass` track and the bass instruments: the root and the inversion come from its lowest note) or `melody` (the lead vocals and the single-line instruments: their notes weigh little, so a melody note does not change the chord). Drums and percussion never enter. Each part is weighed by the duration and velocity of its notes, by how much its engine is trusted and by how well it agrees with the audio; a part that contradicts the audio weighs less, and without parts the chords come from the audio alone. Empty when no part entered.
- `audio_only`: `true` when no part's notes could be read (the notes of the parts failed or were cancelled, or not made yet), so the chords come from the audio alone. Such chords are outdated as soon as the notes of a part with a role exist (`pipeline.OUTDATED_CHORDS_AUDIO_ONLY`, whatever their dates) and the chords step reads them again from both. Parts read but not trusted (they contradict the audio) still count as read: `false`, with `parts` empty.
- `key`: key of the whole song, from the audio and the notes, with the label of `Key.label()`; `null` if there is nothing to read.
- `tuning_hz`: estimated tuning (A4) of the audio.
- `general`: the general level, one chord per harmonic region (`Am7`, `C/E`, `G7`), aligned to the beats of `beats.json`: a change costs less on a downbeat than in the middle of the bar and more on the other beats, and a change of bass alone (the same chord, another inversion) costs less. Its vocabulary is the triads, the 3 sevenths (`7`, `maj7`, `m7`), `dim`, `m7b5`, `dim7`, `aug` and `sus4`, with inversions of the triads and the sevenths. Without `beats.json` a fixed grid of half a second is used.
- `expanded`: the expanded level, at half a beat: inside each general chord, its extensions and alterations as they sound (`Am9`, `Cadd9`, `Am(add9,11)`, `B6(add11)`, `G7b9`, `Csus4`, `C6`; several added tones, or one after a number, go in parentheses), and the passing chords (another root or quality for a moment, `passing: true`). `general` is the index in `general` of the chord each stretch lies in; a color always contains its general chord (an extension adds tones, a suspension replaces the third). A color is a chord tone, not a passing note: its added tones must be played by an accompaniment part (held or repeated; the melody and the lead voice never count; without parts, sounded by the audio) for at least 1 beat, and a bar holds at most 2 colors or passing chords of the same general chord.
- In both levels the stretches are sorted and without overlap, in seconds of the audio. `symbol` is the symbol written with the app's harmony (`zapada.score.harmony.chord_symbol`), the same as the chords from the notes; `root` and `bass` are pitch classes (C = 0; `bass` is `null` without an inversion) and `suffix` the type (`m7`, `dim`, `maj7`...). The stretches without a chord are not written.
- In the pipeline the chords step requires the curation (`curate-stems`) and waits for the notes of the parts (`transcribe-tracks`, `Stage.runs_after`) without needing them: if the transcription fails or is cancelled the chords still run, from the audio alone (`audio_only`). It runs again when `separate-others`, `transcribe-tracks` or `beats` ends (`pipeline.FOLLOW_UP_TRIGGERS`) and is outdated when `audio.wav`, `curation.json`, `beats.json`, any of the tracks it sums (`bass`, `guitar`, `piano`, `other`) or the notes of a part with a role (`harmony_parts.notes_input_files`) is newer than `chords.json` with another content (`input_fingerprints`).
- A different version (version 1 had a single `chords` list) is `outdated-format`, and the chords step makes it again; a damaged JSON, or an expanded stretch that points to no general chord, is `chords-unreadable`.

## analysis/structure.json

Sections of the song, with our own algorithm without a model (`zapada.structure`): novelty over the self-similarity per bar (chroma and timbre, grid of `score/<source>.tempo.json` if there is one and, if not, beat tracking or fixed 2 s bars), and labels by repetition of the harmony (`chords.json`, if it exists) and of the lyrics (`lyrics.json`, if it exists). The `structure` stage writes it (`zapada-studio structure <work> [--replace-edited]`), which depends on `chords` and is also among the missing steps.

```json
{
  "version": 1,
  "engine": "zapada-self-similarity",
  "is_edited": false,
  "sections": [ { "start": 0.0, "end": 8.0, "label": "intro", "group": "A", "number": 0 },
                { "start": 8.0, "end": 24.0, "label": "verse", "group": "B", "number": 1 } ]
}
```

- `sections`: contiguous stretches that cover the whole work (the `start` of each one is the `end` of the previous one).
- `label`: `intro`, `verse`, `chorus`, `bridge`, `solo` or `outro`, or the free name the person gave when renaming. The app translates the 6 ids.
- `group`: letter of the music (`A`, `B`, ... `AA`); two sections with the same letter sound the same.
- `number`: occurrence of that name (verse 1, verse 2); 0 if the name appears only once.
- `is_edited`: `true` if the person renamed a section or moved a boundary; redoing the stage does not overwrite it without `--replace-edited` (error `structure-edited-protected`; the app adds the flag after asking).
- A different version or a damaged JSON is `structure-unreadable`.

## analysis/thumb.jpg

Thumbnail of the work's card in the library: a frame of the video (proxy, or the original if there is no proxy) at 20 % of the duration, 480 px wide, JPEG. An audio-only work brought from a URL uses the site's cover (the `thumbnail` of the yt-dlp entry, only `http` and `https`), scaled to the same width by the `thumbnail` step of `fetch`; if it cannot be downloaded the step does not fail the import and the card stays without a cover. The `thumbnail` step of `fetch` generates it on import and, if it is missing, the app does with ffmpeg the first time it shows the work, with the atomic write of `zapada.files` (a hidden temporary file renamed once it finishes well). It is a cache: it can be deleted and it is regenerated.

## analysis/peaks/<track>.npz

Waveform peaks of each separated track, to draw it faintly in its lane of the multitrack view. It is an app cache: it can be deleted and it is regenerated in the background the next time the work opens. The name is the key of the track with the slash of a curated unit as a hyphen (`lead_vocals.npz`, `other-saxophone.npz`).

A numpy `.npz` file (without pickle) with 2 arrays:

- `peaks` (`uint8`, one per stretch): the absolute peak of the stretch (the highest of the channels), from 0 to 255, scaled to the peak of the whole track (255 is the track's peak).
- `header` (JSON text, a 0-dimensional array):

```json
{
  "version": 1,
  "peaks_per_second": 200,
  "peak_level": 0.83,
  "source": "stems/lead_vocals.flac",
  "source_size": 31457280,
  "source_mtime_ns": 1764770000000000000
}
```

- `peaks_per_second`: stretches per second of audio; stretch `i` covers from `i / peaks_per_second` to `(i + 1) / peaks_per_second`.
- `peak_level`: the peak of the track on a linear scale (1 is the digital maximum), so that the app can compare tracks with each other.
- `source`, `source_size` and `source_mtime_ns`: the audio file they came from (relative to `Transcription/`), its size in bytes and its modification date in nanoseconds. If the file changed (another size or another date, for example when the separation is redone) or the version is not the current one, the peaks are not valid and are recomputed.

## Step versions (`Transcription/steps/<step>.json`)

Every processing step has a version, `zapada.works.step_versions.STEP_VERSIONS`: `version` (an integer raised whenever the processing of the step changes in a way that improves its result), `engine` (the name of the third-party model or software the Work panel shows, empty for the app's own processing) and `improvement` (one line in English on what that version does better; the app translates it, `app/tasks/step_labels.STEP_IMPROVEMENTS`, and a test keeps both texts equal). The versioned steps are the ones that make an output of the work: `separate-stems`, `curate-stems`, `separate-vocals`, `separate-drums`, `separate-others`, `analyze-tracks`, `analyze`, `beats`, `lyrics`, `transcribe-tracks`, `score`, `chords`, `structure` and `sing-lyrics`. `fetch`, `import-score` and `transcribe-piano-stem` are not versioned. `score` and `sing-lyrics` are made on demand (`pipeline.Stage.is_on_demand`): a score made by an older version shows as outdated in the Work panel, but the Reprocess notice does not offer it (it is redone where it is used).

The record is one small file per step, written by the command dispatcher (`zapada.cli.run_command`) when the step ends with code 0 and wrote at least one of its outputs since it started (a step that found everything done and skipped does not claim the new version):

```json
{"version": 3, "engine": "Transkun", "finished_at": "2026-12-14T10:21:07", "devices": ["gpu"], "inputs": "9f2c..."}
```

- `version`: the version of the step that made the output.
- `engine`: the engine of that run, shown as "Done ... with Transkun"; empty (and nothing shown) for the app's own steps.
- `finished_at`: local time when the step ended.
- `devices` (optional): the processors the run used, sorted, each `gpu` or `cpu`, as its engines reported them with the progress event `device`. The app adds it when the job ends well (`step_versions.record_step_devices`, called by the job queue), only to a record that same run wrote; the Work panel shows it as "on GPU", "on CPU" or "on GPU and CPU". A record without it (older, or from the command line alone) shows no processor.
- `inputs` (optional): the SHA-256 fingerprint of what the step reads from the steps before it, as it was when the step ended (`zapada.works.input_fingerprints`). Only `separate-vocals`, `separate-drums`, `separate-others`, `analyze-tracks`, `transcribe-tracks`, `chords`, `lyrics`, `structure` and `sing-lyrics` have one. It is a hash of a canonical JSON of exactly what the step reads, never of dates: the verdict of the curation on its own track (`separate-vocals`, `separate-drums`, `separate-others`), the curation document and the content of the audio of every track (`analyze-tracks`, `transcribe-tracks`), the content of the audio, of the files of the harmonic mix with their gain, of `beats.json` and of the notes of the parts with a role in the harmony (`chords`), the content of the lead vocals (`lyrics`), that of `chords.json` and `lyrics.json` (`structure`) and that of `lyrics.json` and the lead vocals notes (`sing-lyrics`). A step redone with the same result therefore leaves what follows it as it is: a done step whose inputs are newer by date but have the content it was made from is not outdated (`chords`, `lyrics` and `structure`), and Reprocess does not redo the steps downstream of a redone one unless their fingerprint changed. A record without it (a work made before the fingerprints, or a step that has none) reads as "changed", the conservative answer; Reprocess stores the missing fingerprint of the done steps downstream of what it redoes before redoing it (`step_versions.record_input_baselines`, run in the background while the dialog is open; files are hashed in 1 MiB chunks and remembered by path, size and date), because those steps are not outdated and so read today's inputs. The devices written later by the app keep it.

One file per step (and not a field inside each output) because not every output is a JSON, and because steps that run side by side never write the same file. A step whose output exists but has no record, an unreadable record or a record with a version lower than the current one counts as **outdated** (`outdated_reason` `step-version-changed`); there is no migration of works made before the records existed, they are simply offered for reprocessing. An output in a format this version no longer reads is outdated too (`format-changed`, see "Format versions" below). A step whose output is missing is "missing", not outdated, and a step that cannot run in the work (a MIDI has nothing to separate) is not listed. The `.zapada` package carries the records with the outputs they describe. Redoing a step copies its outputs to `backups/` as always; its record is not copied, because the new run overwrites it.

### Format versions

Besides the version of the step, every JSON a step writes carries `"version"`, the format of that file. The current formats are in `src/zapada/formats.py` (standard library only), one constant per file: `stems.json`, `percussion.json`, `curation.json`, `<source>.notes.json` (also the notes of each track), `midi/tracks.json`, the candidates of a track, `analysis/cqt.json` and the `cqt.json` of each track, `beats.json`, `lyrics.json`, `chords.json`, `structure.json` and `singing/<track>.json`. A format is raised only when the file changes shape in a way the current reader cannot read; the one exception is `percussion.json` version 2, raised to redo only the works split as percussion (see "Percussion split into tracks"). A new format is always above every value a file of that kind has ever carried: builds before 0.3.0, which restarted the formats at 1, wrote `curation.json` as versions 2 and 3, so the format after 1 is 4 (a version-2 file from those builds would otherwise pass as current with another shape).

There is no migration of older formats and no code that reads them. A file of another format is an outdated output, never a dead end:

- **State.** When a step's outputs exist but one of its versioned files declares another format, `pipeline.derive_stage_state` reports the step as **outdated** with `outdated_reason` `format-changed`, before any check that reads the files. An old `curation.json` makes both `curate-stems` and `separate-others` outdated; an old `stems.json`, `separate-stems` and the 2 splits; an old `percussion.json`, only `separate-drums`. The Steps panel shows "Outdated: made ... by an older version of the app" and the Reprocess notice counts these steps with the ones made by an older step version, so Reprocess redoes exactly that chain in pipeline order (copying the old files to `backups/` first, as any redo).
- **Readers.** A reader that meets another declared format raises `outdated-format` (`path` and the `version` found go to the log and to the details of Report a problem; the message only asks to reprocess the work). The app's viewers and panels treat it like a missing file: the work opens and offers Reprocess. Every writer stores its version, so a file that is not JSON or declares none is broken, not old: the step does not show as outdated and its reader raises its own error.
- **The step's own run.** A step that reads its previous output only to keep the user's decisions (`curate-stems` and `separate-others` with `curation.json`, `transcribe-tracks` with `tracks.json`) treats one of another format as missing: there are no decisions to keep in a format that is no longer read. It logs that at info level and writes the file again in the current format.

The files that only the user writes (`view.json`, `markers.json`, `annotations.json`, `<source>.hands.json`, `lyrics/provided.json`) are not step outputs: no step redoes them, and their readers keep their own errors.

## Transcription/backups/

When the app redoes a step that was already done ("Redo" button of the jobs panel, or the full pipeline on a work with results), before starting it copies what that step is going to replace to `Transcription/backups/<YYYYmmdd-HHMMSS>-<step>/`, with the same paths relative to the work folder (for example `backups/20261127-101500-transcribe-tracks/Transcription/midi/piano-stem.notes.json`). If there was nothing to copy the folder is not created; if the copy fails, the job fails without running the step.

The text files and the tiles are copied. When redoing `fetch` only `work.json` is copied: not the original video, `audio.wav` or the proxy, because fetch takes them again from the source and replaces them only once it finished well (it writes to a temporary file). The app never deletes these copies; they can be deleted by hand.

## Commands

Every step runs as `zapada-studio <command>` (or `python -m zapada <command>`); `zapada-studio` alone lists them. `src/zapada/cli.py` maps each command to its module or engine, and `src/zapada/runtime/engines.py` says with which interpreter and script an engine runs. The steps the app queues report with the progress protocol (below).

| Usage | What it does |
| --- | --- |
| `fetch <url\|file> <work-folder> [--title T] [--force] [--audio-only] [--no-lyrics] [--others-on-demand]` | Imports a URL or a local file: original, proxy, audio.wav and work.json (`--audio-only`, `--no-lyrics`, and `--others-on-demand` in "work.json") |
| `build-stretch` | Builds the pitch and tempo library from `native/stretch` (development) |
| `app` | Opens the desktop app (library, player, piano roll) |
| `transcribe-piano-stem <work-folder>` | Transkun on the separated piano track (GPU) |
| `separate-stems <work-folder>` | Separates the instruments into Transcription/stems (GPU) |
| `curate-stems <work-folder>` | Curates the 6 separated tracks and tells a drum kit from percussion (CPU) |
| `separate-vocals <work-folder>` | Splits the vocals into lead and backing vocals (GPU) |
| `separate-drums <work-folder>` | Splits the drums into their 6 pieces, or percussion into its instruments (GPU) |
| `lyrics <work-folder> [--provided \| --realign-verse <n> ...] [--replace-edited]` | Lyrics of the lead vocals with Whisper (GPU): verses, words and syllables |
| `separate-others <work-folder>` | 53 head Mega on "other" and curation (GPU) |
| `analyze <work-folder>` | CQT spectrogram for the app |
| `analyze-track <work-folder> --track <track> [--force]` | CQT spectrogram of one separated track (analysis/tracks/<track>) |
| `analyze-tracks <work-folder> [--force] [--workers <n>]` | CQT spectrograms of all the separated tracks, in parallel (analysis/tracks/<track>) |
| `chords <work-folder>` | Chords at 2 levels, general and expanded, from the audio (NNLS Chroma ported to NumPy) and the notes of the accompaniment and the bass, in analysis/chords.json |
| `structure <work-folder> [--replace-edited]` | Sections of the song (novelty on the self-similarity per bar) in analysis/structure.json |
| `beats <work-folder>` | Beats and downbeats of the audio (Beat This, GPU) in analysis/beats.json |
| `import-score <file> <output-folder>` | Score (PDF, image or digital notation) to MusicXML and MIDI |
| `set-tempo <work-folder> <quarter-notes-per-minute>` | Changes the tempo of a score work and renders its audio again |
| `score <work-folder> [source]` | MIDI to MusicXML and PDF (draft) |
| `mix-proxy <work-folder> --output <file> [--speed S] [--pitch N] [--coupled] [--gain <track>=<gain> ...] [--pan <track>=<pan> ...] [--eq <track>=<json> ...]` | Renders the current track mix to a proxy (Optimize) |
| `transcribe-track <work-folder> --track <track> --instrument <id> [--engine <engine>] [--instrument-choice user\|suggested]` | Notes of a separated track for its instrument |
| `transcribe-tracks <work-folder> [--redo]` | Notes of every separated track whose separation ended |
| `export-video <work-folder> --output <file.mp4> [--orientation O] [--fps N] [--viewer <viewer[:part]> ...] [--layout L] [--overlay-position P] [--overlay-size S] [--no-watermark] [--split-sizes <a,b>] [--piano-sizes <a,b>] [--roll-mode M] [--lookahead S] [--source S] [--compare C] [--tablature-instrument I] [--play-along-track T] [--start S] [--end S] [--fine F] [--original-audio] [--speed S] [--pitch N] [--coupled] [--gain <track>=<gain> ...] [--pan <track>=<pan> ...] [--eq <track>=<json> ...] [--palette P] [--high-contrast] [--format F] [--encoder E] [--workers N] [--language L] [--karaoke <name>=<value> ...]` | MP4 video of the viewers with the current mix (options in "Video export") |
| `export-audio <work-folder> --output-dir <folder> --name <name> [--format wav\|flac\|mp3] [--mix] [--track <track> ...] [--start S] [--end S] [--fine F] [--original-audio] [--speed S] [--pitch N] [--coupled] [--gain <track>=<gain> ...] [--pan <track>=<pan> ...] [--eq <track>=<json> ...]` | Audio of the current mix and of separated tracks in 24-bit WAV, FLAC or MP3 (options in "Audio export") |
| `export-score <work-folder> --output-dir <folder> --name <name> [--format pdf\|musicxml\|mxl\|midi ...] [--track <track> ...] [--part-files] [--target <track>=<instrument> ...] [options]` | The full score of the chosen parts and/or one score per part, as PDF, MusicXML 3.0, `.mxl` and/or MIDI ("Score export") |
| `export-work <work-folder> --format midi\|package --output <file> [--no-audio] [--track <track> ...] [--part-name <track>=<name> ...]` | MIDI of every part or .zapada package of the work |
| `render-parts <work-folder> [--part <track>]` | MIDI audio of each part with the sound of its instrument (cached in midi/renders) |
| `install-piano-sound` | Installs the open piano (Salamander) and builds sfizz (Linux and macOS) |
| `install-sounds [woodwinds\|brass\|strings\|keys-and-mallets\|drums\|guitar\|bass\|double-bass\|synth]` | Downloads the instrument sound libraries (all of them without arguments) |
| `install-tessdata` | Installs the full text model of Audiveris (tessdata) |
| `install-desktop` | Installs the launcher in the applications menu (Linux only) |
| `install-addon <audiveris\|musescore\|openutau> [--accept-terms]` | Installs Audiveris (with its tessdata), MuseScore 4 or OpenUtau-Chiaki with the CHiAKi voice (only with `--accept-terms`, see "AI engine of the installed app") in the data folder |
| `sing-lyrics <work-folder>` | The lyrics sung by the CHiAKi voice over the lead vocals notes (CPU) in singing/lead_vocals.flac ("Sung lyrics") |
| `configure-paths [--library FOLDER] [--cache FOLDER]` | Saves the library and temporary files folders chosen in the Windows installer |
| `install-engines [--variant auto\|cpu\|cuda\|cuda13\|rocm\|xpu\|mps] [--plan] [--languages L] [--top-up]` | Downloads and installs the AI engine of the installed app (first start) |
| `check-engines [--variant V]` | Checks that PyTorch computes on the device and every engine imports |
| `self-test [--show-first-start] [--unpack-sample <installer>]` | Checks an installed app without a window: Qt, its native libraries, the external programs, the steps, the engines, the add-on unpackers and `cancel-tree` (a dummy step with an engine and a helper is cancelled and its whole tree must be gone within 2 s) (see CONTRIBUTING.md) |
| `update-translations` | Extracts the interface texts to a .ts per language and compiles the finished ones (development) |

## Progress protocol

Every `zapada-studio` command (fetch, separate-*, lyrics, analyze, chords, score, import-score, export-*, ...) reports its progress on stdout with lines that start with the fixed prefix `@@zapada-progress ` followed by a JSON object on a single line. The rest of the output is plain text the app saves in the job's log. A single module emits it, `src/zapada/progress.py` (class `ProgressReporter`, standard library only, so the `engines/` environments import it too). If stdout is a terminal, the same emitter writes readable lines instead of JSON.

```
@@zapada-progress {"event": "plan", "steps": [{"id": "metadata", "weight": 2, "group": "download"}, {"id": "download-video", "weight": 30, "group": "download"}]}
@@zapada-progress {"event": "start", "step": "download-video"}
@@zapada-progress {"event": "progress", "step": "download-video", "done": 5964364, "total": 11764448, "unit": "bytes", "rate": 4686524.252, "remaining": 1.2}
@@zapada-progress {"event": "done", "step": "download-video"}
@@zapada-progress {"event": "fail", "step": "proxy", "error": {"code": "command-failed", "params": {"operation": "proxy", "exit_code": 1}, "detail": "ffmpeg: Invalid data found"}}
@@zapada-progress {"event": "ready", "milestone": "audio"}
@@zapada-progress {"event": "device", "step": "transcribe", "device": "cpu", "fallback": true}
```

Events:

| Event | Fields | What it says |
| --- | --- | --- |
| `plan` | `steps`: list of `{id, weight, group?}` | The steps of the job in order, with a relative weight for the overall bar and, if there is one, the interface group they belong to (see below). It goes first. |
| `start` | `step` | A step starts. |
| `progress` | `step`, `done`, `total`, `unit`, `rate`, `remaining` | Progress of the current step. |
| `done` | `step` | The step finished well. |
| `skip` | `step`, `error?` | The step was not needed (for example, the audio already came in the local file). With `error` (the same payload as `fail`) it is an optional step that could not run and the work goes on without it: the row shows the reason instead of "Already done" (the proxy of `fetch`, code `proxy-skipped`). A `fail` of the step followed by a `skip` leaves it skipped, not failed. With `up_to_date: true` (and `seconds?`, how long the earlier run took) it is a step with nothing to redo because its output is current: the row reads as done ("Done earlier") with those seconds, never as skipped (`ProgressReporter.up_to_date`: the parts of `transcribe-tracks` that already have notes, with the `seconds` of their `tracks.json` entry, and the spectrograms already computed). A split that does not run (a track in Discarded, the drums question unanswered) skips with the reason as `error` (`discarded-vocals`, `discarded-drums`, `doubtful-drums`). |
| `fail` | `step`, `error` | The step failed; `error` is an object `{code, params, detail}` (see "Errors"). A plain text is read as `detail`. |
| `error` | `error` | The process ends with this error outside any step (`zapada.errors.run_cli`, on an exception nobody handled). Without `step`. A `CodedError` carries its code; any other exception, `unexpected-error` with its type and the first line of its message in `detail`, and the full traceback goes to stderr (the job's log). If a step already reported `fail`, the app shows that one. |
| `ready` | `milestone` | A partial result was ready before the command finished. Without `step`. `audio` (see below) and, in `install-engines`, `cpu-fallback` (see "The AI engine update" below). |
| `device` | `step`, `device`, `fallback?` | Which processor the step runs on: `gpu` or `cpu`. `fallback` (`true`, only with `cpu`; omitted otherwise) says the step would run on the graphics card and runs on the processor instead: there is no usable GPU, "CPU only" is chosen (Settings or the step's "Run this step on the CPU (slower)") or it is the retry after running out of GPU memory; the engines set it where the device is chosen (`runtime/device.report_device`). The interface shows it next to the progress ("on GPU", "on CPU", and "on CPU (slower)" only with `fallback`); a step that runs on the processor by design never sets it. Whisper on an AMD or Intel card (it cannot use them) is not a fallback. The record of the step's `devices` is unchanged. The transcription engines Transkun (`transcribe-piano-stem`) and YourMT3 emit it for `transcribe`, the separation (`separate-stems`, `separate-vocals`, `separate-drums`, `separate-others`) for each of its steps and the lyrics for `load-models` and, if the alignment runs on another processor (AMD and Intel transcribe on the CPU and align on the GPU), for `align-words`; Beat This (`beats`) for `track-beats`; the steps that run only on the processor say `cpu`: the curation for `measure-stems`, `classify-drums` and `name-stems`, the spectrograms for `cqt` (`analyze`) and `analyze-tracks`, the chords for `chroma`, the sections for `features`, Basic Pitch and SwiftF0 for `transcribe` and the drum hits for `detect-hits` (inside `transcribe-tracks`, with the part prefix). Every step that runs an engine reports it, and the job queue keeps the processors of a run that ended well in the step's record (`devices`, see "Step versions"). It does not change the state of the step. |
| `subject` | `step`, `kind`, `items`, `pass?`, `passes?`, `engine?` | What the step extracts or reads, so that the row names it; it does not change the state of the step. `kind` is `modules` (the engine modules the check imports) or `packages` (the packages the install puts in place; `items` are their names), besides `tracks` (tracks it separates: `items` are track names), `heads` (Mega heads in a pass, with `pass` and `passes`; the app shows only the pass, since most heads a pass tries are not in the song), `found` (what the Mega found so far, kept apart from the other subjects: on each pass once its heads are measured, with that pass's `pass` and `passes`, the heads of `other` that pass the curation's first filter at the work's sensitivity, not empty and not covered by a kept SW track (`recuration.found_heads`), all of them so far in order; and once more at the end of `write-curation`, without `pass`, the heads of the tracks the curation kept (`curated_tracks.kept_heads`: a split family by its instruments), which replace that list), `downloads` (what a download step has in flight, replaced each time it changes: wheel file names in `download-engine`, and `kind:name` items in `download-models`, with `kind` `model`, `whisper`, `align`, `addon` or `sound`) or `instrument` (the entry it transcribes, in `items[0]`, and `engine`: `transkun`, `swift-f0`, `basic-pitch`, `yourmt3`, `drum-hits` or `percussion-hits`; `transcribe-tracks` adds `unit`, `{head, name}` as stored in `curation.json`, for the part of a curated unit, so the row names it "Keyboards (doubtful)" or "Winds" and not by the `roll` fallback instrument). The app translates the names with `data_names` and the last subject of the group stays in its row. |
| `phase` | `step`, `phase`, `detail` | What the step is doing during a stretch that may send nothing, so that the row can say why when the step goes quiet (see "A step that goes quiet" in docs/app.md). `phase` is `loading-model` (`detail`: `model`, `size_mb?`, `device?` `gpu` or `cpu`), `waiting-for-memory` (`detail`: `needed_mb`, `free_mb`: the step waits for graphics memory another program holds, announced once when the wait starts) or `downloading-model` (`detail`: `model`, `size_mb`: before the first byte arrives); the AI engine update adds `removing-packages` (`detail`: `count`, `names`), `compiling-packages`, `swapping-engine`, `loading-torch` and `testing-device` (`detail`: `device`, `gpu` or `cpu`). `model` is `kind:name` like the items of the `downloads` subject (`model:<id>` of the manifest, `whisper:large-v3`) or `engine:<id>` for weights bundled with an engine (`engine:transkun`). A `start`, `progress`, `done`, `skip` or `fail` of the step clears it; it does not change the state of the step, and an unknown `phase` is a protocol error. Emitted by the 4 separations (loading the model and waiting for memory; `separate-others` also between passes), the lyrics (`load-models`, `check-memory`), Transkun, YourMT3, Basic Pitch and SwiftF0 (`load-model`), Audiveris (`audiveris`, `engine:audiveris`) and `download-model`. A step with no phase gets its reason from its id, its processor and its subject (`app/tasks/stall_reasons.py`). |

Parallel steps: a command can have several steps running at once (fetch downloads the video and the audio together and prepares the video while the audio continues). The events of each step carry their `step`, so they interleave without trouble; a `start` does not close the previous step.

Groups (`group` in the plan): each CLI declares which interface group each step belongs to; the app gathers them into a single row with the steps when it is unfolded (`src/zapada/app/tasks/step_groups.py` is the only place that decides it). A step without a group is a group of a single step. The groups are: `download` (metadata, download-video, download-audio, audio-wav, merge; its bar counts the bytes of both downloads together), `prepare-video` (proxy, thumbnail; `work-file` is internal and not shown, but it counts for the state of the group), `read-file` (fetch of a local file), `read-score` (the steps of `import-score`), `analyze`, `analyze-track` (the spectrogram of a track), `analyze-tracks` (the spectrograms of all the tracks; a single step), `chords`, `structure`, `beats`, `separate-stems`, `curate-stems`, `transcribe-piano-stem`, `separate-vocals`, `lyrics`, `separate-drums`, `separate-others`, `transcribe-track` (all the steps of transcribing a track), `transcribe-tracks` and `track:<part>` in `transcribe-tracks` (one row per part: `track:bass`, `track:other/saxophone` for a curated unit; its steps are called `<part>:<step>`, for example `bass:transcribe`, and the app removes the prefix when showing them). The separation emitters send one `subject` per stage (`separate-mix` and `separate-vocals` with `tracks`; `separate-drums` sends no `tracks`, because DrumSep always lists its 6 pieces and the song may lack most of them, and sends instead a single `found` subject once its tracks are kept: for a drum kit the pieces written (`kick`, `snare`, `toms`, `hi_hat`, `ride`, `crash`), for percussion one item per kept track with the lane ids of `percussion.json` joined by `+` (`claves+cowbell`) or `unidentified`, in the order of the tracks, and an empty list if none was kept; the app tells which of the two it is from the plan, whose percussion run has the `separate-percussion` and `name-percussion` steps in the `separate-drums` group instead of the single `separate-drums` step; `separate-others` with `heads` on each pass and `found` as each pass is measured and at the end) and `transcribe-tracks` one per part with `instrument`, as soon as it sends the plan. A step that fails shows its error in its group's row.

`audio` milestone (`ready`): fetch emits it when `Transcription/audio.wav` is complete (it is written to a temporary file and renamed, so its mere presence is not partial), both when it extracted it and when it already existed (`skip` branch). In a MIDI it is only emitted if `audio.wav` exists. From that moment analyze and beats, which read nothing else from the fetch, can run while the video finishes downloading, is merged and prepared (`pipeline.Stage.needs_only_audio`). fetch writes `work.json` at the end, so those steps do not need it: the state of each step is derived from the disk, and during the video phase `fetch` appears as not done but `fetch_audio_is_ready` lets through the steps that only use the audio. The score still waits for the whole fetch.

Fields of `progress`:

- `done` and `total` in the unit `unit`. `total` is `null` when it cannot be known (the bar stays indeterminate, a fraction is never invented).
- `unit`: `bytes`, `seconds` (seconds of media processed by ffmpeg), `frames`, `segments`, `blocks`, `tiles`, `sheets`, `tracks` (drum tracks read or analyzed) `sounds` (percussion sounds named, `find-sounds`), `files` (files linked while the engine update prepares its copy), `packages` (packages installed) or `modules` (engine modules checked).
- `rate`: units per second, exponential moving average (factor 0.3) measured from the first point with `done` greater than zero, so that the tool's startup does not count as pace; `null` until there are two points.
- `remaining`: seconds left for the step, `(total - done) / rate`, or `null`.

Rules of the emitter: at most one line every 0.2 s per step, except the first one (which makes the bar determinate) and the one that reaches the total; a line that repeats the last `done` is omitted.

The step ids are stable (`download-video`, `proxy`, `transcribe`, `cqt`, `tempo-map`, `engrave`, ...): the CLI never sends visible texts, the app translates them (`src/zapada/app/tasks/step_labels.py`). A new id needs its text there.

There is no separate verify step: decoding errors are detected in ffmpeg's stderr when generating the proxy and when extracting the audio-wav (`raise_on_decode_errors`), and they fail that step.

From bash it is emitted with the same module: `python -m zapada.progress start|done|skip|fail <step> [error-code [detail]]`.

### The AI engine update

`install-engines` of an update (an installed engine and a manifest that changed some wheels) runs these steps, so the window never sits still: `download-engine` (`bytes`), `prepare-engine` (only when the update works on a copy; weight proportional to the wheel bytes; `files` while it hard-links the live engine, then the `removing-packages` phase with `count` and `names` while it uninstalls what the new version drops), `install-engine` (`packages` while uv installs: the count of `.dist-info` folders in the new folder every 0.5 s, plus a `subject` of kind `packages` with the names; once all are in place and uv still works, the `compiling-packages` phase; then the `swapping-engine` phase while the new folder replaces the old one and the old one is deleted), `check-engine` and `download-models`. A first install has no `prepare-engine`.

The check runs in a child (`check-engines`) whose lines the parent forwards: `phase` `loading-torch` before importing PyTorch, `phase` `testing-device` (`device`) before the test computation, then a `subject` of kind `modules` and a `progress` in `modules` for each engine module it imports. Its last line, `@@zapada-engine-check {json}`, is unchanged. A check that goes past 600 s is stopped and fails with that as its detail.

When the graphics card does not pass the check, `install-engines` emits the `ready` milestone `cpu-fallback` before it downloads the processor engine, because those downloads cannot be counted in the figure announced at the start; the window says so.

Which steps have a real fraction:

| Command | With a total (unit) | Indeterminate |
| --- | --- | --- |
| fetch | downloads (`bytes`); merge, remux, proxy and audio-wav (`seconds`, from ffmpeg's `out_time` over the work's duration; without a known duration they stay indeterminate) | metadata, probe-source, thumbnail, work-file |
| transcribe-piano-stem | transcribe (`segments`) | load-model, read-audio, write-notes, write-midi |
| analyze | cqt (`blocks`), write-tiles (`tiles`) | read-audio |
| analyze-track | cqt (`blocks`), write-tiles (`tiles`) | read-audio |
| analyze-tracks | cqt (`tracks`, one per finished track) | |
| transcribe-track | transcribe (`segments`); on the drums, read-audio and detect-hits (`tracks`) and find-sounds (`sounds`); on percussion, find-sounds (`sounds`), or for split percussion read-audio and find-sounds (`tracks`) | load-model, find-notes, write-notes; read-audio of a pitched track |
| transcribe-tracks | those of transcribe-track and transcribe-piano-stem, per part (`<part>:<step>`) | the same |
| score | none | all; MuseScore does not report progress when saving; `engrave` is skipped without MuseScore |
| import-score (printed or scanned) | audiveris (`sheets`) | extract, repair, write-midi, engrave |
| import-score (digital notation) | none | convert-score, write-midi, engrave |

`fetch` of a score announces these steps in its plan (group `read-score`, plus `engrave` and `render-midi` on their own) and forwards the engine's events as they are. MuseScore is an optional add-on: if it is not installed, `engrave` ends with a `skip` event, no PDF is written (`score/<source>.pdf` does not exist) and the engine exits with code 0. If MuseScore is installed and fails (any other error), the engine exits with code 2, the notes are there and only the PDF failed: the `fail` event of `engrave` has already gone out and the fetch goes on. The same `skip` is what the `score` command reports for its `engrave` step. The app offers to install MuseScore when the user asks to view or export the PDF and there is none, and builds it afterwards.

### Errors

The background processes do not build text for the user: they report a structured error (`zapada.errors.ErrorInfo`, standard library only).

- `code`: stable identifier in `kebab-case` (empty if there is only a detail).
- `params`: values (text or number) that complete the sentence, for example `path`, `exit_code`.
- `detail`: raw output of an external tool (yt-dlp, ffmpeg, Transkun, Audiveris). It is not translated: the app shows it as is, in a secondary tone, below the message.

Inside the process, `CodedError` (a `RuntimeError`) carries an `ErrorInfo` and can be serialized between processes. The app is the only owner of the text: `src/zapada/app/tasks/error_messages.py` has the catalog (an English sentence with `{param}`, translated in the `zapada_<language>.ts` catalogs, context `Errors`). The views show it with `live_text`, so an error already on screen follows the language change. An unknown or missing code shows "The step failed" plus the detail; if parameters of the sentence are missing, it also falls back to the generic one. If the process ends badly without reporting `fail` or `error` (it died without going through `run_cli`), the app uses `unexpected-error` with the useful line of its log: the exception line of its last traceback, or else the last line with letters or digits (never a `^` line), and writes the traceback to the app's log. Log messages, the detail of an error and stderr are in English and are not translated.

Standalone CLI: without the app, `python -m zapada.progress fail <step> <code> [detail]` emits the object and in a terminal writes a readable `code: detail`, untranslated.

Codes (the sentences are the English ones of the catalog; `command-failed` uses the `operation` parameter to choose the sentence: metadata, thumbnail, youtube-search, probe, proxy, audio-wav, merge, remux, download-video, download-audio; `decode-errors` uses `media`: audio or video):

| Code | Parameters | Message |
| --- | --- | --- |
| `command-failed` | `operation`, `exit_code` | One sentence per `operation`, for example "Could not build the editing video (exit code {exit_code})" for `proxy` |
| `decode-errors` | `media` | The audio has decoding errors (`media` `audio`), The video has decoding errors (`video`) |
| `invalid-work-id` | `name` | The work folder name "{name}" is not valid |
| `invalid-frame-rate` | `value` | The video frame rate "{value}" is not valid |
| `command-not-run` | `tool` | Could not run {tool} |
| `no-audio-track` | - | The file has no audio track |
| `no-video-track` | - | The file has no video track |
| `js-runtime-missing` | - | YouTube needs a JavaScript runtime (Deno or Node) and none is installed |
| `download-report-missing` | - | The download finished without reporting its file |
| `download-file-missing` | `stream`, `path` | The downloaded {stream} file is missing: {path} |
| `download-incomplete` | `stream`, `actual_bytes`, `expected_bytes` | The downloaded {stream} is incomplete ({actual_bytes} of {expected_bytes} bytes) |
| `source-invalid` | `source` | "{source}" is not a link or a file that can be imported |
| `collection-unsupported` | - | Only one song at a time can be imported: use the link of a single song |
| `youtube-match-missing` | `track` | No YouTube video was found for "{track}" |
| `thumbnail-download-failed` | `url` | Could not download the thumbnail {url} |
| `spotify-track-invalid` | `source` | "{source}" is not a Spotify track |
| `spotify-audio-missing` | - | The Spotify track has no audio to download |
| `audio-input-unavailable` | - | Audio input is not available on this computer |
| `audio-input-device-failed` | - | Could not open the microphone |
| `latency-not-heard` | - | The microphone did not pick up the calibration clicks: raise the volume or move it closer |
| `tap-latency-few-taps` | - | Too few regular taps: tap along with every click, and try again |
| `tap-latency-implausible` | - | The taps came before the click or too long after it: tap exactly with the click |
| `no-streams` | - | The file has no audio or video streams |
| `unreadable-media` | `name` | Could not read {name} |
| `spotify-page-empty` | - | Spotify returned an empty page |
| `spotify-page-unreadable` | - | Could not read the Spotify page |
| `spotify-title-missing` | - | The Spotify page has no title |
| `spotify-response-unreadable` | - | Could not read the Spotify response |
| `host-unreachable` | `host` | Could not reach {host} |
| `spotify-track-unreadable` | - | Could not read the Spotify track information |
| `midi-invalid` | `name` | {name} is not a valid MIDI file |
| `midi-no-piano-notes` | `name` | {name} has no piano notes |
| `fluidsynth-missing` | - | FluidSynth is not installed |
| `soundfont-missing` | - | No General MIDI soundfont is installed |
| `fluidsynth-failed` | `exit_code` | FluidSynth failed (exit code {exit_code}) |
| `sfizz-failed` | `exit_code` | sfizz failed to render the instrument (exit code {exit_code}) |
| `midi-render-source-missing` | `path` | {path} does not exist: this source has no MIDI file |
| `midi-render-normalize-failed` | - | Could not normalize the rendered audio |
| `midi-render-write-failed` | `path` | Could not save the rendered audio in {path} |
| `notes-load-failed` | - | Could not load the notes of the work |
| `render-parts-failed` | `exit_code` | Could not render the MIDI of the parts (exit code {exit_code}) |
| `live-piano-library-missing` | - | The live piano is not installed (libsfizz is missing): playing the rendered audio instead |
| `live-piano-library-unloadable` | `path` | Could not load the live piano library {path}: playing the rendered audio instead |
| `live-piano-sfz-missing` | - | The open piano is not installed: playing the rendered audio instead |
| `live-piano-load-failed` | `path` | The live piano could not load {path}: playing the rendered audio instead |
| `live-piano-start-failed` | - | The live piano could not start: playing the rendered audio instead |
| `live-piano-device-failed` | - | Could not open the audio output for the live piano: playing the rendered audio instead |
| `live-piano-process-ended` | - | The live piano stopped unexpectedly: playing the rendered audio instead |
| `title-empty` | - | The title cannot be empty |
| `title-save-failed` | `path` | Could not save the title in {path} |
| `name-empty` | - | The name cannot be empty |
| `project-exists` | `path` | A project already exists at {path} |
| `not-quick-work` | `path`, `quick_root` | {path} is not a quick work inside {quick_root} |
| `work-file-missing` | `path` | The work file is missing: {path} |
| `target-exists` | `path` | {path} already exists |
| `trash-failed` | `path` | Could not move {path} to the trash |
| `score-file-required` | - | Importing a score needs the score file |
| `separation-no-gpu` | - | Separating instruments needs a GPU that reports its free memory, and none is available (or the processor is set to CPU only) |
| `separation-low-memory` | `free_mb`, `needed_mb` | The GPU has {free_mb} MB free and separating instruments needs {needed_mb} MB even in its lightest way: close other programs that use it, or run this step on the CPU |
| `gpu-out-of-memory` | - | The GPU ran out of memory: close the programs that use it (browsers, games, video editors) and press Retry, or run this step on the CPU |
| `ram-out-of-memory` | - | The computer ran out of memory (RAM) |
| `disk-full` | `path` | There is no free space left in {path}: free some space on that disk and press Retry |
| `separation-failed` | - | The separation did not produce all the instrument tracks |
| `separation-bad-source` | - | An extra separation source is not written as track=file |
| `discarded-vocals` | - | Skipped: the vocals track is in Discarded (a `skip` of `separate-vocals`) |
| `discarded-drums` | - | Skipped: the drums track is in Discarded (a `skip` of `separate-drums`) |
| `doubtful-drums` | - | Waiting for your answer: drum kit or percussion? (a `skip` of `separate-drums` until the curation question is answered) |
| `model-missing` | `path`, `origin` | The model file {path} is missing (official origin: {origin}) |
| `model-hash` | `path`, `origin` | The model file {path} is not the official one (its checksum does not match the published one at {origin}) |
| `model-download` | `name`, `url` | Could not download the model file {name} from {url}: check the internet connection and try again |
| `model-write-failed` | `name`, `path` | Could not save the model file {name} in {path}: check that the disk has free space and can be written |
| `model-no-space` | `path`, `needed_mb`, `free_mb` | There is not enough disk space in {path} for the models: {needed_mb} MB needed, {free_mb} MB free |
| `lyrics-no-gpu` | - | Transcribing the lyrics needs a GPU that reports its free memory, and none is available |
| `lyrics-low-memory` | `free_mb`, `needed_mb` | The GPU has {free_mb} MB free and transcribing the lyrics needs {needed_mb} MB even in its lightest way: close other programs that use it, or run this step on the CPU |
| `lyrics-bad-language` | - | The lyrics language set in the work is not a valid language code |
| `lyrics-no-lead-vocals` | - | The lead vocals track is missing, so there are no lyrics to transcribe |
| `unexpected-error` | - | The step ended with an unexpected error |
| `lyrics-lead-vocals-silent` | - | The lead vocals track is silent, so there are no lyrics to transcribe |
| `lyrics-align-model-download` | `url` | Could not download the model that times the words of the lyrics from {url}: check the internet connection and try again |
| `lyrics-align-model-hash` | `path`, `origin` | The model file {path} is not the official one (its checksum does not match the model at {origin}) |
| `lyrics-edited-protected` | `path` | The lyrics in {path} were corrected by hand and are not replaced unless you ask for it |
| `lyrics-unreadable` | `path` | Could not read the lyrics file {path} |
| `lyrics-text-empty` | - | The lyrics text has no lines |
| `lyrics-file-unreadable` | `path` | Could not read the lyrics file {path}: it must be a text or .lrc file |
| `lyrics-provided-missing` | `path` | The chosen lyrics are missing or damaged ({path}): choose them again |
| `chords-failed` | - | Could not read the chords from the audio |
| `chords-unreadable` | `path` | Could not read the chords of this work |
| `structure-failed` | - | Could not find the song sections |
| `structure-unreadable` | `path` | Could not read the song sections of this work |
| `structure-edited-protected` | `path` | The song sections in {path} were corrected by hand and are not replaced unless you ask for it |
| `lyrics-lrclib-busy` | `seconds` | LRCLIB asked to wait: try again in {seconds} s |
| `lyrics-lrclib-unreachable` | `url` | Could not reach LRCLIB at {url}: check the internet connection and try again |
| `lyrics-lrclib-bad-response` | - | LRCLIB answered something that is not a list of lyrics |
| `lyrics-text-needs-timing` | `language` | Lyrics without times cannot be placed in this language ({language}): use a .lrc file with times or pick a language that has a timing model |
| `lyrics-language-required` | - | Pick the language of the lyrics before using your own text |
| `notes-curve-unreadable` | `path` | Could not read the pitch of the voice in {path} |
| `tempo-out-of-range` | `minimum`, `maximum` | The tempo must be between {minimum} and {maximum} beats per minute |
| `score-musicxml-missing` | `path` | The score has no MusicXML file yet: {path} |
| `score-render-failed` | `name` | Could not draw the score {name} |
| `stems-unreadable` | `path` | Could not read the separated instrument tracks |
| `mix-stem-unreadable` | `path` | Could not read the instrument track {path}: playing the original audio instead |
| `mix-stem-rate` | `path` | The instrument track {path} has a different sample rate from the others: playing the original audio instead |
| `mix-stretch-unavailable` | - | The pitch and tempo engine is not available: playing the original audio instead |
| `mix-device-failed` | - | Could not open the audio output for the track mix: playing the original audio instead |
| `audio-output-failed` | - | Could not open that audio output, so the previous one is back. Try another device or a larger buffer |
| `mix-process-ended` | - | The track mixer stopped unexpectedly: playing the original audio instead |
| `mix-state-invalid` | - | The saved track mix of this work is invalid: starting from the default mix |
| `curation-unreadable` | `path` | Could not read the instruments found in the background mix: showing the separated tracks only |
| `outdated-format` | `path`, `version` | Part of this work was made by an older version of the app: reprocess the work to update it |
| `mix-proxy-write-failed` | `path` | Could not save the optimized mix in {path} |
| `export-no-audio` | - | This work has no audio to put in the video |
| `export-no-video` | - | This work has no original video to show above the viewers |
| `export-range-invalid` | `start`, `end` | The range from {start} s to {end} s is not inside the work |
| `export-nothing-to-show` | - | Choose at least one viewer or the original video for the video |
| `export-viewer-unavailable` | `viewer` | There is no viewer called {viewer} |
| `export-viewer-unsuitable` | `viewer`, `part` | The {viewer} viewer cannot show the part {part} |
| `export-part-missing` | `part` | This work has no part {part} |
| `export-encoder-failed` | `encoder` | The video encoder ({encoder}) failed |
| `export-band-unsuitable` | - | In portrait the viewers go at the top or the bottom of the video |
| `video-encoder-missing` | `format` | No {format} video encoder works on this computer, neither on the graphics card nor in software |
| `proxy-skipped` | `detail?` | The playback proxy could not be made (`skip` of the `proxy` step of `fetch`): playing the original video |
| `export-render-failed` | - | Drawing the video frames failed |
| `export-write-failed` | `path` | Could not save the video in {path} |
| `audio-export-nothing` | - | Choose the mix or at least one track to export |
| `audio-export-track-missing` | `track` | This work has no track {track} |
| `audio-export-format-unsupported` | `format` | The audio format {format} is not supported |
| `audio-export-write-failed` | `path` | Could not save the audio in {path} |
| `score-unreadable` | `name` | Could not read the score {name} |
| `score-no-notes` | `name` | The score {name} has no piano notes |
| `score-format-unsupported` | `suffix` | The score format {suffix} is not supported |
| `score-thumbnail-failed` | `name` | Could not make the thumbnail of the score {name} |
| `score-import-failed` | `exit_code` | The score import failed (exit code {exit_code}) |
| `tile-encode-failed` | `tile` | Could not encode the image tile {tile} |
| `track-audio-missing` | `track` | This work has no audio for the track {track} |
| `track-spectrogram-failed` | `tracks` | Could not compute the spectrogram of {tracks} |
| `hands-version-unsupported` | `path`, `version` | The hands file {path} has an unsupported version ({version}) |
| `hands-unreadable` | `path` | Could not read the hands file {path} |
| `downbeats-not-list` | `path` | The downbeats in {path} are not a list |
| `tempo-map-not-increasing` | - | The tempo map times do not increase |
| `downbeats-too-few` | - | There are too few downbeats to build a tempo map |
| `beats-missing` | - | The beats file is missing |
| `beats-too-few` | - | There are too few beats to build the grid |
| `no-notes-for-tempo` | - | There are no notes to measure the tempo |
| `beats-unreadable` | `path` | Could not read the beats file {path} |
| `beats-audio-missing` | `path` | This work has no audio to find the beat in: {path} |
| `beats-not-found` | - | No beat was found in the audio of this work |
| `notes-missing` | `directory` | No notes file was found in {directory} |
| `notes-empty` | `source` | The notes of {source} are empty |
| `notes-outside-tempo-span` | - | The notes fall outside the span of the tempo map |
| `musescore-missing` | `path` | MuseScore is not installed ({path}) |
| `musescore-timeout` | `seconds` | MuseScore did not finish in {seconds} s |
| `musescore-failed` | `exit_code` | MuseScore failed (exit code {exit_code}) |
| `audiveris-missing` | `path` | Audiveris is not installed ({path}) |
| `audiveris-failed` | `exit_code` | Audiveris failed (exit code {exit_code}) |
| `addon-unsupported` | `addon`, `platform` | {addon} cannot be installed on {platform} |
| `addon-unpack-failed` | - | Could not unpack the downloaded program |
| `addon-terms-not-accepted` | `addon` | {addon} is installed only after you accept the terms of its voice |
| `singing-voice-missing` | - | The synthetic voice (OpenUtau with CHiAKi) is not installed |
| `singing-lyrics-missing` | - | Transcribe the lyrics before singing them |
| `singing-notes-missing` | - | Transcribe the notes of the lead vocals before singing the lyrics |
| `singing-score-empty` | - | No syllable of the lyrics falls on a lead vocals note |
| `singing-language-unsupported` | `language` | The synthetic voice does not sing this language ({language}) |
| `singing-phonemes-failed` | `language` | The synthetic voice could not read the lyrics in this language ({language}) |
| `singing-render-failed` | `command`, `exit_code` | The synthetic voice could not sing the lyrics ({command}) |
| `engine-manifest-unreadable` | `path` | Could not read the AI engine list {path} |
| `engine-install-failed` | `tool` | Could not install the AI engine ({tool}) |
| `engine-check-failed` | - | The AI engine was installed but does not work on this computer |
| `engine-no-space` | `path`, `needed_mb`, `free_mb` | There is not enough disk space in {path} for the AI engine: {needed_mb} MB needed, {free_mb} MB free |
| `view-version-unsupported` | `version` | The view file has an unsupported version ({version}) |
| `view-field-invalid` | `field`, `value` | The view file has an invalid value in {field}: {value} |
| `view-invalid` | - | The view file is not valid |
| `view-unreadable` | `path` | Could not read {path} |
| `view-not-object` | `path` | {path} does not contain a JSON object |
| `view-unsaveable` | `path` | Could not save {path} |
| `markers-version-unsupported` | `version` | The markers file has an unsupported version ({version}) |
| `markers-unreadable` | `path` | Could not read the markers in {path} |
| `markers-unsaveable` | `path` | Could not save the markers in {path} |
| `annotations-version-unsupported` | `version` | The annotations file has an unsupported version ({version}) |
| `annotations-unreadable` | `path` | Could not read the annotations in {path} |
| `annotations-unsaveable` | `path` | Could not save the annotations in {path} |
| `export-no-notes` | | The work has no notes to export yet: transcribe a part first |
| `export-notes-unreadable` | `path` | Could not read the notes in {path} |
| `export-unwritable` | `path` | Could not write the file {path} |
| `score-export-no-score` | | The work has no score to export yet |
| `score-export-no-pdf` | | The score has no PDF: MuseScore is needed to make it |
| `score-export-part-missing` | `track` | The score has no part for {track} |
| `score-parts-unreadable` | `path` | Could not read the parts of the score in {path} |
| `package-unreadable` | `path` | {path} is not a valid Zapada package |
| `package-version-unsupported` | `version` | The package has an unsupported version ({version}): update Zapada Studio |
| `package-unsafe-entry` | `path`, `entry` | The package has an unsafe entry ({entry}) and was not opened |
| `package-too-many-entries` | `count` | The package has too many files ({count}) and was not opened |
| `package-no-space` | `path`, `needed_mb`, `free_mb` | There is not enough disk space in {path} to import the package: {needed_mb} MB needed, {free_mb} MB free |
| `package-unwritable` | `path` | Could not create the work in {path} |
| `work-file-unreadable` | `path` | Could not read the work file {path} |
| `tempo-map-unreadable` | `path` | Could not read the tempo map {path} |
| `score-sync-unreadable` | `path` | Could not read the score sync in {path} |
| `score-sync-unsaveable` | `path` | Could not save the score sync in {path} |
| `write-midi-failed` | - | Transkun could not write the MIDI file |
| `step-not-run` | - | Not run: a step it needs failed |
| `start-failed` | `script` | Could not start {script} |
| `backup-failed` | - | Could not back up the previous results |
| `audio-missing` | - | The work has no audio to transcribe |
| `work-not-separated` | - | Separate the instruments first: each one is transcribed from its own track |
| `track-missing` | `track` | The work has no separated track "{track}" |
| `track-is-line` | `track` | "{track}" is a line of its section: it is transcribed when the section is transcribed |
| `notes-unreadable` | `path` | Could not read the notes {path} |
| `track-silent` | `track` | The track "{track}" is silent: there is nothing to transcribe |
| `instrument-unknown` | `instrument` | There is no instrument "{instrument}" |
| `instrument-not-transcribable` | `instrument`, `track` | The instrument "{instrument}" cannot be transcribed from the track "{track}" |
| `drums-not-separated` | - | The drum kit is not separated into its pieces yet: separate vocals and drums first |
| `pitch-engine-failed` | `exit_code` | The note transcription failed (exit code {exit_code}) |
| `pitch-model-invalid` | `path` | The note transcription model {path} is damaged or is not the expected one |
| `tracks-manifest-unreadable` | `path` | Could not read the list of transcribed parts |
| `engine-not-available` | `engine`, `instrument` | The {engine} engine cannot transcribe {instrument} |
| `note-candidates-unreadable` | `path` | Could not read the saved transcriptions of a part |

Lack of memory: an engine that ends because the GPU or the RAM ran out of memory exits with exit code 75
(`EXIT_OUT_OF_MEMORY`, EX_TEMPFAIL) besides emitting the `fail` event with its code and the raw text in `detail`, and
writes the free VRAM and RAM at that moment to stderr ("Out of memory: VRAM 300 of 8192 MB free, RAM 9000 MB
available"). `run_cli` maps the exception to the code (`errors.memory_error_code`): `gpu-out-of-memory` for
`torch.OutOfMemoryError`, a CUDA, MPS or HIP "out of memory", cuBLAS or cuDNN `ALLOC_FAILED` and onnxruntime's "Failed to
allocate memory" on CUDA; `ram-out-of-memory` for `MemoryError`, PyTorch's CPU allocator and onnxruntime's allocator on
the CPU. The codes `separation-low-memory` and `lyrics-low-memory` count as GPU memory too.
The app's queue recognizes the exit code (never the text) and does not mark the step failed: it puts it back in the
queue "Waiting for memory" until the free memory, minus what the running steps still have committed up to their
peaks, covers the step's peak, and runs it again each time a lighter way: 1st the same way (alone if it shared the GPU
with another AI step), 2nd the memory-saving way if the step has one (the Mega with half its heads as a ceiling,
`ZAPADA_MEGA_PASS_LIMIT`, and `ZAPADA_MEMORY_PROFILE=reduced`; the learned costs ignore these runs), then on the CPU if
it ran out of GPU memory (not after running out of RAM, since the CPU way needs more RAM). When no lighter way is left
it shows the human message of the code and leaves the raw text in the detail.

## Observed costs (`<cache>/observed-costs.json`)

The app's queue records the real VRAM and RAM peak of each AI step on the GPU (what its process and the ones it
launched use, read from `nvidia-smi` and `/proc` every 1.5 s) when it finishes well, and admits the following steps with the higher of
`resource_budget.GPU_STEP_COSTS` and what was observed. Path: the `observed_costs` location (`ZAPADA_OBSERVED_COSTS`, `config.toml` or
`<cache>/observed-costs.json` by default, see "Locations and configuration"). It is rewritten whole with an atomic
replacement under a lock (`observed-costs.lock`); an unreadable file is ignored with a warning in the log.

```json
{"version": 1,
 "steps": {"separate-others": {"vram_mb": 4279, "ram_mb": 2458, "audio_seconds": 180.0, "samples": 3}}}
```

`vram_mb` and `ram_mb` are the highest seen for the step; `audio_seconds`, the duration of the work's audio with which the
highest VRAM was seen; `samples`, how many runs were recorded. The Mega records its peak as a pass of the 8 base heads:
the peak of the run minus what its widest pass needs beyond 8 heads according to the measured shape
(`resource_budget.mega_extra_vram_mb`); the need of any pass size is the shape plus whatever this value exceeds the
shape's 8 heads by.

## Instrument data entries

The data of each instrument (range, transposition, strings, valves, holes, sources and licenses) lives in
`src/zapada/instruments/data/` as TOML. Its format and fields are in [docs/instruments.md](instruments.md).
