# Zapada Studio desktop app

It opens with `zapada-studio app` (or from the applications menu, see the end). It is a native app (PySide6) with mpv embedded through libmpv: no browser or server. The embedded mpv does not load your configuration or scripts (uosc): the controls are the app's.

The measurements in this document (times, coverage, notes) were made on the author's recordings, which are not in the repository: "a band work", "a rock work", "a tango work" or "a funk work" names the kind of recording, not a file that can be opened. The automated tests use only generated data.

## Your content, your responsibility

Zapada Studio does not host or distribute music. Everything you import (a YouTube video, a Spotify song, a file from your computer or any other source) is downloaded or read on your machine at your request, and the works it creates stay in your library folder. You are responsible for having the rights to the audio, video and scores you import and for how you use what the app produces from them.

## First start (installed app)

The installed app does not bring the AI engine. On the first start a window (`EngineSetupDialog`) says which graphics card it found and how much it will download and take on disk, and starts by itself, with one progress bar and one total, to leave everything ready so the first song never waits for a download: the AI engine, every model, Whisper large-v3, the lyrics alignment models of the interface language (the setting, or the system language when it follows it) and English, and the MuseScore and Audiveris add-ons of the system. Under the bar it says the step on one line and its figures on the next ("Downloading 1.2 of 3.3 GB · 4.8 MB/s · 7:17 left"); the names of the engine's packages go only to the log of the attempt. The window grows with these lines, the notices and Advanced, and shrinks back when they go (`ui/content_height.py`, see "Dialogs as tall as their content"). "Later" stops it (the next start resumes it) and "Hide" sends it to the Jobs panel. When everything arrives the window closes by itself. If the engine had to fall back to the processor, or an alignment model or an add-on could not be downloaded, the window stays open with a notice and a Close button (the engine works and the next start tries again what is missing); an error of the engine or of a required model shows it with "Try again" and the path of the log of that attempt. An app that already has the engine (after an update, a new interface language or an interrupted run) shows the same window at the next start only when something is missing, downloads just that and does not reinstall the engine. When an update brings a new engine, only the packages that changed are downloaded and installed (often 1 or 2 small ones): the window says "Zapada Studio updates its AI engine for this version: 1 MB to download" with the size of just those (MB below 1 GB), or that there is nothing to download, its job is "Update the AI engine", it does not repeat the card notices of the install and it closes by itself when it ends; an update that changes no package does not show the window at all. The first update of an engine installed by 0.3.3 or before has to read its packages one by one: the window opens at once saying "Checking the installed AI engine..." while that runs in the background (the interface never waits for it) and closes by itself if nothing is to do. The engine in use stays intact until the new one is complete, so stopping the update never breaks it; the update runs alone in the queue (it waits for the running steps and the ones behind it wait for it) and, on Windows, retries for a few seconds a folder that an antivirus holds for a moment. Under "Advanced" (hidden, so the default is one click) the window offers the projects folder and the temporary files folder; choosing one saves it at once to `config.toml` (`library` and `cache`, see docs/formats.md) and refreshes the library. It is offered only if neither was chosen already (by the variable, by `config.toml` or by the Windows installer's own "Advanced" page). Format and commands: docs/formats.md, "AI engine of the installed app".

**Dialogs as tall as their content.** Qt sizes a window from the minimum sizes of its layout, which ignore that a wrapped label needs more lines when it is narrower, so a text that grows after the window opens (a download detail, an error, a longer translation, 125 % or 150 % scaling on Windows) was cut at the bottom. The dialogs sized by their content (AI engine, update, tuner, tap calibration, reprocess) install `ContentHeight` (`ui/content_height.py`), which gives the window the height of its layout at its current width each time the content or the width changes, so it grows and shrinks back. The credits of About wrap their name and license instead of widening the list, and the help popover of a viewer bar follows the width of its scroll area. `tests/test_dialog_fit_e2e.py` opens every dialog and popup with its longest texts (`tests/dialog_fit_cases.py`) at the scales 1, 1.25 and 1.5 on a 1920 x 1080 screen, in English, Spanish, German and Russian, and fails if a label, button or check box is cut or a child lies outside the window.

**One window.** A second launch of the app does not open a second one: it brings the running window to the front and hands it the files it was given (the system's "open with": a `.zapada` package is imported, a media file opens the new work dialog). If the first instance does not answer (it crashed and left its socket), the new one starts normally.

## Startup and splash

`python -m zapada app` ends in `zapada.app.startup.run()`, which stays light on purpose (it imports no settings, no main
window and no viewer). In this order: the `QApplication`, the single instance check (a second launch hands its files to
the first one and exits before any window), the saved language, theme and palette (read straight from `QSettings`, with
the same validation as `AppSettings`), the bundled fonts and the splash. Only then the main window's modules are
imported (`run_main_window`), so the splash is on screen before the slow part.

The splash is a frameless window painted by hand with the theme tokens, the brand wordmark (light or dark with the
theme), the current phase text and a progress bar. The phases (`StartupPhase`) are the real steps: Loading the
interface (importing the modules), Reading your settings, Preparing the background workers, Building the main window,
Preparing the practice area, Opening your library and Applying the theme. Their texts go through `tr()` in the
`Startup` context, in every language. Under the bar two subtle lines are painted in the faint text color: `by` and the author's name (`zapada.project.AUTHOR`), and below it "Made in Argentina" (translatable in the `Startup` context). The main window opens maximized the first time (`window/is_maximized`, default true); the app remembers whether it was maximized and, if not, its position and size (`window/geometry`), which are clamped to the screen's available area on the next start (`app/window_placement.py`), and a window that leaves maximized mode is centered on its screen. It closes right after the main window shows, and `StartupProgress` logs how long The window's minimum size comes from the page it shows (`CurrentPageStack`, not from the hidden ones) and is small enough for a 1280 x 645 client area, and in every screen (library, each viewer, the 2 viewers split, the Tracks panel and the other sidebar pages, spectrogram on) never above 1093 x 574 (a 1366 x 768 laptop at 125 % scaling minus the taskbar), so the placement always keeps the whole window inside the available area, maximized or not (`tests/test_small_screen_e2e.py`). To get there the bars shrink instead of asking for width: the transport sends what is heard and the tuning to its More menu, the notes bar sends the lookahead, the spectrogram controls and Compare to its More menu and elides the audio selectors, and the multitrack bar hides the lane height and the track count; the staff and the piano roll accept a short pane. Also with a work open and the Jobs panel open: the sidebar panels scroll (`VerticalScrollArea`) instead of asking for height, and the Jobs panel starts 250 px high until it is resized.
each phase took.

Measured offscreen (24-core desktop, machine shared, warm file cache; a cold disk cache could not be
measured without root): the splash shows at 0.19 s and the window at 2.1 s. Two rules keep it there. scipy loads
when it is used, not when the main window is imported (through the equalizer, the mix proxy, the spectrogram and the
chord step it would add about 0.8 s of imports). And the app style sheet is applied once to the finished window, in
`run_main_window` just before it shows (`theme.apply_style_sheet`): set before building, it makes Qt polish about 1400
widgets as they are added (2.5 s instead of 0.4 s, with identical pixels in the library and the work view).

## Language and settings

The interface follows the system language by default (English when the system language is not one of the 31 translations; saved as `system`). In **Settings** (`Ctrl+,`, gear button at the top right) another language is chosen ("System", English or one of the 31 translations of `zapada.runtime.translation_languages`) and applied at once, without restarting: each piece of the interface rebuilds its texts with `i18n.install_language` (signal `notifier.changed`, see `live_text.py`), so the open work, the playback, the views and the running jobs are not touched. The language is saved in the key `interface/language`: QSettings writes lowercase keys without a group as `[%General]` and reads them as `General/...`. The global settings are saved with QSettings (organization `zapada`, in `~/.config/zapada/zapada.ini`):

- **Updates**: Automatic (default), Notify only or Off (key `updates/mode`). The installed app asks for `latest.json` of the latest release once a day. Notify only shows a notice with "Download" (the release page). Automatic downloads the installer of the system in the background, checks its size and sha256 and shows "Restart to update"; the app closes (asking about running jobs first), installs it and opens again. If the button is not clicked, the update is installed when the app quits. It only does that for an installed app (AppImage, MSI or macOS `.app`) and for a release whose `latest.json` has a valid signature; otherwise it behaves as Notify only. An app installed from the `.deb` or `.rpm` never replaces itself: it announces the version and says that the system's package manager (apt or dnf) updates it. Off makes no request. The `ZAPADA_NO_UPDATE_CHECK` variable (any value) turns it all off for the installation and disables the setting, for distributions and machines without network. Details of each system and of the signature: docs/formats.md, "New release notice".
- **Library folder**: folder where the projects (`Projects`) and the quick works (`Quick`) live; by default `Documents/Zapada Studio`. A read-only field with the "Choose..." button opens the system's folder picker; below it the real paths of projects and quick works are shown, and that the works that already exist are not moved. Right click goes back to the default one. It is saved in `config.toml` (`[paths] library`, see docs/formats.md, "Locations and configuration"); if `ZAPADA_LIBRARY_DIR` is set, the picker is disabled. The same action is in the command palette ("Choose the library folder"). On saving, the library is listed again.
- **Language**: "System" (follows the system language) plus English and each language with its compiled `zapada_<code>.qm` in `src/zapada/app/i18n/`, with its native name and sorted by it. Right-to-left languages (ar, he, fa, ur) mirror the windows, but the musical canvases (roll, score, strings, winds, drums, keyboard, timeline) stay left to right (`app/ui/layout_direction.py`). `zapada-studio update-translations` generates and compiles a `.ts` per code of `runtime/translation_languages.py`.
- **Theme**: Follow the system (the default), Dark or Light (key `interface/theme`, values `system`, `dark` and `light`). It changes live, without restarting; Cancel reverts it and right click goes back to Follow the system. The command palette has the action "Theme: dark, light or follow the system", which moves to the next one and remembers it. See "Light and dark theme".
- **Default notes source**: the best available (piano-stem, audio, notation, omr, midi, in that order) or a fixed one (key `view/default_source`, `auto` or the source).
- **Falling notes lookahead**: seconds of upcoming notes in the falling notes view, for works that have not saved their own yet (key `view/default_lookahead`, 4 s by default).
- **Transcription processor**: Automatic (GPU if available), the default, or CPU only (key `processing/device`, values `auto` and `cpu`; `ZAPADA_DEVICE` from the environment also accepts `cuda`, `rocm`, `xpu` and `mps`). The app passes it to every engine process in the environment variable `ZAPADA_DEVICE`, in a single place (`JobQueue._start`). See "Transcription without an NVIDIA GPU" at the end.
- **Separation quality**: Fast (1 pass of each separation model), Balanced (at most 2) or Maximum (all the passes of each model) (key `processing/separation_quality`, values `fast`, `balanced` and `maximum`). Without a saved choice it is Fast on the processor and on a graphics card with less than 7000 MB of total VRAM (the 4 and 6 GB cards; `engine_options.default_quality`, read once from `nvidia-smi` or `rocm-smi`), and Maximum on the others; a choice the person saved always wins. Fast also asks the engines for their memory-saving way (see "Running on small graphics cards"). It does not change which separations run, only how many overlapping passes each model makes. The app passes it to the engines in `ZAPADA_SEPARATION_QUALITY`, next to `ZAPADA_DEVICE`, and `zapada.runtime.engine_options.limit_passes` applies it in `separate.py` and in the Mega model.
- **CPU threads**: how many threads the engines may use, a slider with a step for each core from 1 to the number of cores and "All" as the last step, at the right (key `processing/cpu_thread_limit`; the saved value 0 is All, the automatic measured number). The value is shown beside the slider and right click goes back to All. The app passes a limit in `ZAPADA_CPU_THREADS`; `zapada.runtime.device.cpu_thread_count` and `limit_threads` apply it to torch, the lyrics engine and the drum classifier, `transcribe_pitch.py` applies it to its ONNX session, and the queue uses it as the cores a CPU step takes. The SwiftF0 engine does not read it. There is no lyrics model choice: `large-v3` is the only one downloaded.
- **Parallel jobs**: Automatic (based on the machine), the default, or Manual with fixed slots for AI jobs (1 by default) and CPU jobs (3) at once (keys `processing/parallel_mode`, `processing/manual_gpu_jobs`, `processing/manual_cpu_jobs`). The palette has the action "Automatic parallel jobs". See "Parallel queue" and "Resources per step".
- **Split Other at import**: a switch under the separation quality, enabled only when the work runs on the processor (no usable graphics card, or the processor chosen); there it is off by default (key `processing/others_separation_on_cpu`, `false`). Off, an import leaves the separation of "other" (`separate-others`, the slowest step on the processor) on demand: the import records `is_others_separation_wanted: false` in work.json (`fetch --others-on-demand`, docs/formats.md), and the Steps panel shows that row as "On demand" with **Do**. With a graphics card the switch shows on and disabled: every import splits "other". The import request (`NewWorkRequest.is_others_separation_wanted`, `None` follows this setting) can override it per work: on the processor the import dialog shows the box **Separate the other instruments now (slow without a graphics card)** under What to process, starting as this setting says (unchecked, on demand, by default) and right-click goes back to it; with a graphics card the box shows checked and disabled, and a MIDI file or a score disables it (no recording to separate).
- **Colors**: Standard (the usual one, the default) or Colorblind (Okabe-Ito), the palette of data colors (hands, tracks, instrument families, compare) designed for protanopia, deuteranopia and tritanopia (key `interface/color_palette`, values `standard` and `colorblind`). It changes live, without restarting, in every viewer, the statistics bar, the Tracks panel, the multitrack and the docked mixer; Cancel reverts it and right click goes back to Standard. The command palette has the action "Colorblind palette" (checked when it is active). See "Colorblind palette".
- **High contrast**: a switch next to Colors (key `interface/high_contrast`, off by default) for low vision. It raises text, borders and lines to at least 7:1 (WCAG AAA) against every background of the dark and the light theme, thickens the focus outline from 1 to 3 px, draws a light outline around the notes of the piano roll, the falling notes, the tablature chips and the multitrack bars, and drops low-alpha text. It combines with the Colorblind palette. It changes live, Cancel reverts it, and the command palette has the action "High contrast" (checked when active). See "High contrast".
- **Microphone** and **Input latency** (`audio/input_device`, `audio/input_latency_ms`): the microphone of the tuner and of the calibration (by default the system's) and the measured delay between sounding and being heard. They only appear if the machine has an audio input. The "Calibrate" button plays 6 clicks, records them through the same path and saves the median of the delay (right click on the row: back to "Not calibrated"). If at least 3 clicks are not heard it gives a notice instead of saving 0.
- **Keyboard in fullscreen**: hidden, over the keys of the video, floating panel (the default) or below the video (key `view/fullscreen_keyboard`, values `hidden`, `overlay`, `floating` and `below`; the place and size of the floating panel, as fractions of the screen, in `view/floating_keyboard_geometry`). In fullscreen the transport bar always shows the "Piano: …" chip with the current option and a menu to change it; the floating panel has an always visible header with the drag handle, the align-with-the-video button, the reset one and the hide one, and it resizes from edges and corners; its keys take the whole width and height below the header, without a frame or margins, so at full width they reach both edges of the screen. In that bar the speed always keeps the slider with - and +; with little width the other controls are compacted first.

Without a usable graphics card (no supported GPU, or the processor chosen) the first start window says so, and so does the main window once (key `notices/no_gpu_seen`, a notice that stays until dismissed): processing will be much slower. When a card was found but is not used, the first start window says it in the same paragraph, the reason first and the slowness once (`fallback_reason`, never a second notice). Both offer "Use Fast separation quality" unless Fast is already chosen.

Settings is grouped into GENERAL (Language, Theme, Colors, Updates), LIBRARY, NOTES AND VIEW, TRANSCRIPTION AND JOBS, INSTRUMENT SOUNDS (the downloadable sound packs, see "Sound of each instrument") and MICROPHONE AND LATENCY (only with an audio input). Also remembered, per work, are the position, its own speed and whether pitch and tempo are coupled (restored when it opens), with the fine tuning and the reference pitch (keys `works/<key>/position`, `speed`, `coupled`, `fine_cents` and `reference_hz`, where `<key>` is the first 16 hex digits of the SHA-1 of the work folder's resolved path; deleting a work forgets them), and globally the size of the parts of the view (`layout/stage_<notes mode>`), whether the sidebar is folded (`layout/sidebar_collapsed`) and which panel it had open (`layout/sidebar_page`, `tracks` by default), whether the jobs panel is shown and its height (`view/jobs_visible`, `view/jobs_height`), the tuner's reference and instrument (`tuner/reference_hz`, `tuner/instrument`, empty for chromatic) and the karaoke style (`karaoke/<option>`). Every file dialog (open and save) starts in the last folder used for that kind of file, else in the system's folder for it (`app/dialogs/file_folders.py`, `FileKind`): media opened as a work and video export in Videos (Movies), audio export and MIDI (opened or exported) in Music, scores (opened or exported as PDF or MusicXML) and documents (work packages, lyrics files, chord sheets) in Documents. The last folder of each kind is saved as `folders/<kind>` (`media`, `video-export`, `audio-export`, `midi`, `score`, `document`) and, if it no longer exists, the system folder is used. The settings are a QSettings INI file of the organization `zapada`.

Translations: the texts are in English in the code (`tr()`); each language lives in its `src/zapada/app/i18n/zapada_<code>.ts` and is compiled to `.qm` with `zapada-studio update-translations` (pyside6-lupdate and pyside6-lrelease). `zapada_en.ts` holds only the plural texts (`%n works`), for the English singular. When adding or changing a text: run the script, translate the new text in every language with `scripts/translations.py` (export, import) and check that `status` shows 0 unfinished (see CONTRIBUTING.md, "Translations"). The texts of `keyboard.py` and `falling_roll.py` (context `Visualization`) are extracted from `i18n/visualization_strings.py`.

## Library (home screen)

Grid of cards with the projects of `<projects>/*/Transcription/work.json` and the quick works of `<quick>/*` (folders of docs/formats.md, "Locations and configuration"). Each card shows a thumbnail of the video (a frame at 20 % of the work, generated with ffmpeg in the background and cached in `Transcription/analysis/thumb.jpg`), the duration, the kind and the available note sources. A separated work shows its track count instead: the lanes of its multitrack, the same number the work header shows (`works/library.count_work_tracks`), or "not transcribed yet" while none of them has notes; a work without stems.json counts its tracks with notes. In a score work the thumbnail is the top of the first page (title and first systems), cropped to the card's proportion (`library.THUMBNAIL_WIDTH` x `THUMBNAIL_HEIGHT`, 480 x 273) on a white background: a PDF is rasterized with PDFium (`pypdfium2`), an image is read as is (first frame) and digital notation is engraved with Verovio from its MusicXML (`src/zapada/app/library/score_thumbnail.py`). The library builds it in background threads when it loads, for each score work that does not have it yet (the one just imported too); if it fails, it is logged. Double click or Enter opens a work; `Ctrl+F` goes to the search, which filters by title and source. Next to the search, a combo (`LibrarySort`) orders the cards: Recently added (the default), Recently opened (works never opened go last), Title A to Z, Artist A to Z (works without an artist go last) and Longest first. Equal values break by title and then by folder, so the order never jumps between scans; the search filters inside the chosen order. The choice is remembered (`library/sort` in the settings) and the order logic is `library.sort_works`. Opening a work stamps `opened` in its `work.json` (docs/formats.md).

- **New work** (`Ctrl+N`, from a URL): it accepts any site yt-dlp supports (YouTube, Vimeo, SoundCloud...) and Spotify songs (`open.spotify.com/track/...` or `spotify:track:...`). Only one song at a time is imported: a link to a list of songs (a Spotify album or playlist, a YouTube playlist) is rejected with a message, and a video link that also carries a list (`watch?v=...&list=...`) imports only that video. It asks for the URL, an optional name (if left empty the video's title is used) and whether it is a project (in the projects folder) or quick. It downloads the video with progress in the jobs panel (and in a provisional card of the library) and queues only the pipeline as a group: transcribe the audio and analyze as soon as the audio is ready (while the video keeps downloading). See "Progress dialog of an import".
- **Open local file**: the same, from a video, audio, MIDI or score file (PDF, image, MusicXML, MuseScore, MEI, ABC or Humdrum).
- **Drag and drop**: a web link dropped on the library opens the URL dialog; a video, audio, MIDI or score file, the local file one.
- Without works (or without search results) an empty state with what to do is shown.
- **Progress on the cards**: while a work has running jobs, its card shows a thin bar at the foot of the thumbnail and the percentage in the detail line ("working 55%"); an import appears as a provisional card ("Importing · 31%") until the work exists, and opening it only says it is still being imported.
- **Menu of a card**: a three-dot button (`ph.dots-three-vertical`, at the top right of the thumbnail, visible on hover and on the chosen card) or right click opens the same menu (`LibraryView.build_card_menu`). Entries, in order: "Open"; "Show import progress" (only while importing); "Show steps" (opens the jobs panel with that work's steps); "Edit..."; "Recreate..."; separator; "Show in folder"; "Export score..." (PDF, MusicXML and MIDI submenu); "Copy source link" (only if the source is a web URL); separator; "Delete..." (in red). What does not apply stays disabled with a tooltip that says why (work being imported, job running on the work, no transcribed notes).
- **Edit...**: dialog with the title and the artist (written to `work.json` with `library.rename_work`).
- **Recreate...**: after confirming, it imports again from the original source (the URL or the local file of `source_url` in `work.json`) and runs the whole pipeline again with the progress dialog. Before that it saves a copy of the current results in `Transcription/backups/<date>-<step>` (the same code as "Redo"). If the source is gone, it explains it and touches nothing.
- **Show in folder** opens the work folder with the file manager; **Export score...** (PDF, MusicXML and MIDI submenu) asks where to save; the MIDI copies that of the default notes source of the settings if it exists, and otherwise the best available.
- **Deleting a work** ("Delete..." or the `Delete` key on the chosen card): it asks for confirmation with the name of the work (the destructive button uses the theme's `danger-solid` variant and the focus stays on Cancel) and sends everything to the **system trash** with `QFile.moveToTrash`, it never deletes permanently. What a work owns (`library.owned_paths`): its whole folder if it only has `Video/` and `Transcription/` (what Zapada Studio creates, whether project or quick); if the folder keeps something else, only those two subfolders, and the rest stays in place. Added to that are the Optimize proxies of the work and the editing proxy in the proxies folder that `work.json` declares, only if it is in that folder (the thumbnails, the spectrogram and the other caches live inside `Transcription/`). Then the remembered settings of the work (`works/<key>/*`) are deleted. If the work has running jobs, it refuses with a message; if it is open in the player, it first goes back to the library. If the trash fails, an error notice says so and nothing else is touched (the proxy is moved last and, if it fails, it is only logged). The library is read again and the card disappears.

## Audio, MIDI and score works

A work without video (`kind` audio, midi or score, see `docs/formats.md`) opens the same way: the audio or the generated MIDI plays, and the piano roll, the falling notes, the spectrogram and the keyboard work. Instead of the video a plain background with "Audio only: this work has no video" is shown (the video widget stays underneath so that mpv loads the audio); closing the video and fullscreen keep working. The library card uses an icon (notes or piano) instead of the thumbnail; a score work has its own thumbnail (see above). A score work takes its notes from the file (`notation` or `omr` source) and its audio is rendered with the open piano (section "Piano sound"). In the jobs panel, the stages that do not apply appear as "n/a" with their reason. A MIDI without generated audio (FluidSynth or a soundfont is missing) shows its notes and says how to install it.

## Work view

At the top, the header: back to the library, the title of the work with its chips and the Play along switch (see "Tracks and Play along"), video (`Ctrl+1`), Viewer (`Ctrl+6`, opens the Viewer menu of the top viewer), Split (`Ctrl+7`, 2 viewers at once), sidebar (`Ctrl+4`), fullscreen (`F11`), jobs (`Ctrl+J`, with the number running and a progress ring; see Jobs panel), command palette (`Ctrl+K`), settings and About (information icon, no shortcut).

In the center, the video panel on top (see "Video panel") and below it the multitrack or the stage with up to 2 viewers (see "Stage and viewers"). The piano viewer has the keyboard and the notes in a vertical splitter (each part can be hidden and the size is remembered):

- **Scroll view**: video, horizontal 88-key keyboard and a piano roll that scrolls.
- **Falling view**: video, notes that fall towards the keyboard and the keyboard below. The marked bars (or, if there are none, the score's tempo map) are drawn as lines. `Ctrl+wheel` on the notes or the "Lookahead" slider change how many seconds of the future are seen; each work saves its own.
- **Correcting the hand of the notes**: the automatic hand split is sometimes wrong, and it is corrected by hand in the first source (the one painted by hands), both in the roll and in the waterfall.
  - Selecting: a click on a note chooses it; `Shift+click` adds or removes one; dragging with `Ctrl` draws a rectangle (time by pitch) that replaces the selection, and with `Shift` extends it; `Esc`, the button of the bar or a click on an empty spot clears it. Dragging without a key still scrubs through time, and in the roll a click on an empty spot still jumps to that instant (a click on a note chooses it instead). The chosen notes are drawn lighter and with a white border.
  - Changing the hand: `1` left, `2` right, `X` swaps (`L` is already the loop). Also with a right click on a note ("Move to left hand", "Move to right hand", "Swap hands") and with the "Left", "Right" and "Swap" buttons of the selection bar, which floats at the top center of the roll (over the notes, so as not to widen the toolbar) and only appears while there is a selection, and says how many notes there are and how many belong to each hand. `Ctrl+Z` undoes and `Ctrl+Shift+Z` (or `Ctrl+Y`) redoes, up to 200 changes per source and while the source stays open. `Ctrl+Z` is a single one for the work: it undoes the last change of the session, whether of hands or of the mixer (see "Undo in the mixer").
  - Each change is saved at once in `Transcription/midi/<source>.hands.json` (format in `docs/formats.md`), applied again when the work reopens or the hands are split again, and also when transcribing again as long as the note is still there. The keyboard, the waterfall and the source's `.mid` (track 2 = left) always use the corrected hands; the `.mid` keeps its date, because moving a note to the other hand does not change the sound and the audio already rendered is still valid.
- The keyboard lights up the notes that sound with the color of each hand and shows the pedal. Its menu (three-dot button or right click) chooses the width: full or manual alignment ("Align keyboard": the handles are dragged until it matches the video; "Reset alignment" goes back to the full width).

Notes and spectrogram are independent layers: both can be seen, only one or neither. The toolbar of the notes has the source (audio, omr, midi), comparing two sources with two colors, the **Notes** switch (shows or hides the notes of the roll in both views without losing the chosen source; the keyboard keeps lighting what sounds; with notes and spectrogram off only the grid remains), the CQT spectrogram with its opacity (in both views) and, in a work with separated tracks, which audio it comes from (see "Spectrogram of a track"), the Scroll/Falling selector, the lookahead (only in Falling) and the zoom (only in Scroll). At the foot of the notes panel, below the roll and across the whole width, there is a **statistics bar** (`notes_statistics.py`): chosen source, number of notes, split by hand with colored dots (Left, Right and, if there are any, No hand), pitch range (for example "A1 to C7") and duration; with Compare active it adds the second source in compact form. The status messages of the notes ("Loading notes...", "No notes yet...", "Could not load the notes.", the last one in red) go in the same place, on the left, not in the toolbar. It is computed with the numpy arrays of the notes cache and recomputed when the source or the layers change or when `WorkView.refresh_statistics()` is called (the entry point for when the hands change). It is hidden with the "Statistics bar" checkbox of the three-dot menu of the notes panel (right click on the button shows it again) and saved per work.

**Transposition**: the transport stepper (`Up`, `Down`, `Ctrl+0`) shifts everything shown the same way as the audio. `PlayerController.set_transpose` emits `transpose_changed` and `WorkView._on_transpose_changed` distributes it as a display offset (`set_transpose` of each widget), without rebuilding arrays or analyzing again:

- Notes of the roll (`build_roll_notes`, row = pitch + n) and of the waterfall (`build_note_quads` with `transposed_key_index`), with both sources when comparing. Notes that go outside the 88 keys are discarded without an error.
- Lit keys of the keyboard, the keyboard over the video, the floating one and the one to the left of the roll (`KeyboardScene._add_lit_keys`, the compare marker and `PianoRollWidget._keyboard_image`).
- Spectrogram: in the roll, `SpectrogramTiles.placements(..., semitone_offset)` shifts the tile's rectangle n semitones and clips it to the area; in the waterfall, `bin_columns(..., semitone_offset)` reads the columns of the keys n semitones higher, and the bins that leave the keyboard have no width.
- The statistics bar shows the transposed range (`compute_statistics(..., transpose)`).
- The selection and the hand correction use the same drawn rectangles, so the click lands on what is seen, and what is saved keeps the original pitch: the notes, `<source>.hands.json` (keyed by original pitch), the `.mid` and "Export MIDI...". Opening another work sets the transposition back to 0.
- The recording is transposed by the track mixer and the MIDI by the live piano, which plays the transposed notes (or, without the live piano, by the mixer too, which carries the rendered MIDI as one more source; in mpv's fallback its `pitch` property transposes the original and the rendered MIDI together), so the rendered MIDI is not generated again: the WAV in `Transcription/midi` stays at the original pitch.

The spin boxes (`QSpinBox` and `QDoubleSpinBox`) share the global style sheet of `theme.py` with combos and text fields: same padding, height, border, hover and focus, with their own up and down buttons; their arrows are PNG files that `theme_images.py` draws with the theme's color in the cache folder.

The keyboard mode, the manual alignment, the lookahead, the notes view, the visible parts, the statistics bar (`roll.statistics_visible`) and the viewers of the stage with their part and their proportion (`stage`) are saved per work in `Transcription/view.json`.

At the bottom, the transport: progress bar with markers, loops and bars (on hover it shows the time), playback buttons, time with tabular figures, speed always visible (minus, slider from 25 % to 150 % in steps of 5 %, the value and plus; a click on the value goes back to 100 %; the pitch is preserved), transposition by semitone with minus and plus buttons and, next to it, the link button that couples pitch and tempo (see "Pitch and tempo"), loop A, B and remove, what is heard for all the tracks at once (Original or MIDI; with different sources per track no option is checked) and volume with mute. Between the transposition and the loop go the chips for fine tuning, Metronome, Count-in and Tuner (see "Interface conventions").

On the right, the foldable (animated) sidebar with a column of icons for its panels: Tracks, Loops, Markers, Annotations, Practice, Audio, then (after a small separator) Work and Export. The panels to practise come first and the ones about the work itself last. Export (`Ctrl+E`) holds everything that leaves the work as a file (see the Export panel below). Tracks only appears in works with more than one track (see "Tracks and Play along"). Tracks is the section open by default (new work and first time); if the person chose another section or folded the bar, what they did by hand is respected (`AppSettings.has_sidebar_page`), and what the app moves on its own (a work that comes to have several tracks) does not count as a choice.

- **Bars (downbeat)**: with the video playing, at any speed, `B` marks the first beat of each bar at the current position; `Shift+B` undoes the last one and `Ctrl+Shift+B` (or "Clear bars" in the Markers panel) deletes them all, with confirmation. They are drawn as faint violet marks on the progress bar and the panel shows how many there are. They are saved in `markers.json` (field `downbeats`) and the score reads them when it is generated. The bar lines of the viewers (falling notes, stage, multitrack ruler and the exported video) and the tempo of the MIDI export come from the beat map: the detected beat of the song (`analysis/beats.json`) with these bars winning over the tracker's; they follow it as soon as the beat step ends. Without a detected beat, the bars marked by hand or the tempo map of the score draw the lines, and the MIDI takes one fixed tempo.
- **A-B loop**: one key marks A, the next B, the next removes it. Loops are saved with a name (Loops panel).
- **Progressive practice**: Practice panel. On the current loop, it starts at a low speed and goes up one step every N repetitions until 100 %, with a lap counter.
- **Listening to the transcription**: choosing MIDI for the tracks renders the MIDI of the chosen source with the open piano (see "Piano sound") to `Transcription/midi/<source>.wav` (reused as long as the MIDI does not change).
- **Original or MIDI per track**: each track chooses what it plays with a compact **MIDI** button on its mixer strip (under M and S) and on its row of the Tracks panel; checked, the track plays its MIDI audio and not its recording, and the other tracks keep theirs. Right click on the button goes back to Original. There is no global balance: the choice is saved per work in the `mix` block (`source`, see docs/formats.md) and goes through the same undo history as M, S and volume. The transport bar and the Audio panel only offer two shortcuts, **Original** and **MIDI**, which set the source of every track at once; when the tracks differ, no option of the bar is checked and the Audio panel says how many tracks play as MIDI (`%n`). A work without separated tracks (a score or a MIDI) has a single source, so there the bar and the panel choose it directly. Lane headers of the multitrack view have no source control: it lives on the strips and the rows.
- **MIDI on demand per track**: choosing MIDI on a track renders only the MIDI of that track (`zapada-studio render-parts <work> --part <track>`), not the whole work. Its row in the Tracks panel shows a thin progress bar with "Loading the MIDI sound..." (or "Loading the MIDI sound: 1 of 3" when several tracks load at once, `PartRenderer.loading_changed` and `progress`). While it loads the track keeps playing its recording (or stays silent if it was muted) and the transport never stops; when its render exists it replaces the recording without a jump, and a track that finishes early plays without waiting for the slower ones. Tracks asked while a render runs are queued and rendered in one more run.
- **Change sound**: a track that plays MIDI shows a small speaker button on its row. It opens a menu with "Its own sound" (the sound of its instrument) and the sounds of the other instruments of the same family (for a guitar: bass, fretless bass, ukulele, banjo; `instrument_sounds.sound_choices`); the chosen one is checked. Choosing one saves it as `sound` of the track in the `mix` block, goes through the undo history, and renders that track again with the new sound while the old one keeps playing.
- **Measured** (synthetic 4-minute work with 6 tracks, loaded 24-core machine, `render_part` per track): vocals (General MIDI) 3.3 s, bass 5.2 s, guitar 9.4 s, other (piano) 12.7 s, drums 17.2 s; all the parts together 16.2 s. Before, choosing MIDI on any one track re-rendered all of them (about 16 s whatever the track); now the track alone takes 3 to 17 s depending on its sound and the other tracks are not touched.
- **Live sound of every instrument**: choosing MIDI on a cheap track sounds at once, with no render. The live host (`audio/live_voices_host.py`, its own process like the live piano) runs one streaming sfizz synthesizer per live track, 64 voices at resampling quality 2, summed into one output with the gain, pan, mute and solo of the track and the master volume, and follows the playback clock, loops, the whole-semitone transposition and the fine tuning (the host sets the A4 of the sfizz synthesizer to `440 * 2^(fine / 12)`; the drums keep their A like they keep the transposition). Each voice is levelled like its render: when it loads, the host plays all its notes once offline with a second synthesizer and gives the voice the gain `part_audio.level_gain` would give the render (same RMS as the track's audio, same peak limit), so the level does not jump when a track goes from live to rendered. `audio/live_voices.plan_midi_playback` decides per track: live while the sum of the measured costs stays under 60 % of one core (the tracks already live keep their place, then the cheapest first), rendered otherwise. Always rendered: the synthesizer (26 s to load) and timpani (block over the budget), tracks with an EQ on their lane, tracks whose voice failed or whose host is not available, and any sound without SFZ. A track keeps playing its recording until its voice is loaded, and its row shows the loading bar meanwhile. Measured costs per voice (60 s of dense notes, 5.33 ms budget): bass 2.4 %, guitar 1.9 %, drum kit 4.8 %, glockenspiel 9.4 %, marimba 8.1 %, vibraphone 12.9 %, piano 11.2 %, harp 14.1 %, orchestral strings, winds and brass 1.2 to 3.9 %. The whole host: bass, guitar and drums live 13 % of a core; those three plus harp, marimba and vibraphone 40 %. What is heard is what is exported: exports (video, audio) and Optimize mix the rendered MIDI audio of a live track, never its recording. If that render does not exist yet it is made on demand first (a second `PartRenderer`, `export_renderer`, whose result is not attached to the mixer), with its progress in the audio panel status, and then the dialog opens or the Optimize job is queued; while the Optimize proxy plays, the live voices are silent because the proxy already holds the render. The Change sound control of a strip is a button under MIDI that shows the name of the sound in use (the track's own one while it is not changed, elided to the strip) with a chevron. Limits: live lanes have no level meter (the host does not report block peaks). The Optimize key includes the sound chosen for each track that plays its MIDI and the fine tuning, so changing either never plays a stale proxy; the live piano follows the fine tuning like the other voices.
- **Audio panel** (sidebar): two sections in the style of Settings, each with a heading and a help line. ALL TRACKS holds the Original or MIDI shortcut and the summary of what plays; STATUS says what the audio is doing (rendering the MIDI of the parts, ready, why it is silent).
- **Work** (panel): run each step of the pipeline (the same jobs as the jobs panel, with a copy before redoing), import a score (the same formats as the file dialog), change its tempo with "Tempo..." (only in score works) and, in quick works, "Convert to project..." (asks for the name and moves the folder to the library's projects folder; it never overwrites an existing one).

Markers and loops are saved in `Transcription/markers.json` (atomic write). If the file changes from outside, the app reloads it.

Notices appear as notifications at the bottom right that go away on their own (they stay while the mouse is over them).
### Video panel

The video of the work is a panel of its own at the level of the multitrack (`stage.py`, `video_splitter`): a vertical splitter with the video on top and, below it, the work area (the multitrack, the stage with its viewers or both, with the docked mixer). It is there with the multitrack, with any viewer open and with both, so the video never depends on a viewer being open. The Video button of the header (`Ctrl+1`, also the Viewer menu and the palette) shows or hides it, and the handle between the panel and the work area changes its height (a double click goes back to the default proportion). While the work has no saved share the video takes at most 40 % of the height it shares with the work area (`stage.MAX_DEFAULT_VIDEO_SHARE`), so the multitrack keeps the larger part even if the app saved a taller video before. Both are saved per work in `view.json` (`panels.video` and `stage.part_shares.video`, docs/formats.md) and come back when the work is reopened. A work without video (audio, MIDI or score) has no video panel: the Video button says "This work has no video". The video widget (`MpvVideoWidget`) is never reparented: only the panel around it changes size or goes to full screen, so mpv keeps a single player and stays in sync with the mixer clock.

### Stage and viewers

The stage (`stage.py`) shows up to 2 viewers below the video panel. Each viewer has its bar: "Part in Viewer" (2 buttons, `Bass in Tablature`), the viewer's notice, its options, "Back to my part" (only if it shows a part other than the user's), Split, the "?" help button and the X. `stage_slots.py` (`StageSlots`) decides which viewer and which part each place shows; the catalog of viewers, without an interface, is in `viewer_catalog.py` and the menus in `viewer_menus.py`.

**Help in every bar**: each selector and toggle of every viewer bar and of the notes toolbar has a tooltip that says what it does and when to use it (`explain()` in `app/ui/bar_help.py`, which also keeps the shortcut and the "Right click: reset" line). The "?" button of each bar (`HelpButton`) opens a popover (`HelpPopover`) that lists the controls the bar shows at that moment, in the bar's order and also those that went to its More menu, each with the same explanation; the controls that are hidden in that state are not listed.

- **Viewers**: Piano (the keyboard with the roll or the waterfall, with its usual bar: Source, Compare, Notes, Spectrogram, Lookahead and Scroll or Falling), Staff (the staff, see "Score view"), Roll (a roll of any part, with zoom), Tablature (string lanes with the fret of each note, with the instrument it is read with and zoom), the string and fingering ones (below), Drums (the drums), Voice (the voice) and Karaoke (the lyrics). The Viewer menu first lists the part's native one ("(its own viewer)", by the data entry or the instrument family: keyboards, mallets and symphonic timpani in Piano, guitars in Guitar, basses in Bass, ukuleles and other small plucked strings in Ukulele, bowed strings in Bowed strings, woodwinds in Keys, brass in Valves or Slide, harmonicas in Harmonica, the bandoneon in Bandoneon, voices and choir in Voice, the drums in Drums, the other unpitched percussion and the rest in Roll) and then, under "Read in another instrument", the others. A viewer that does not suit the part (the drums in Piano, Staff, Tablature, Voice or the string and fingering ones; a pitched part in Drums, "this part has no drum hits to read here") or that is already in the other place comes out disabled with its reason. Choosing a part the viewer cannot show moves to its native viewer; if the viewer suits it, it stays (the voice chosen in Piano stays in Piano until Voice is chosen).
- **View as**: every viewer bar has a "View as" button (next to Viewer) with the instrument the part is read as; it opens a menu of every pitched instrument of the catalog, one submenu per family (keyboards, strings, woodwinds, brass, voice; `viewer_catalog.read_as_groups`). Choosing one opens the part in the own viewer of that instrument, set to its sheet (flute in Keys with the flute fingerings, violin in Bowed strings...), so any melodic track, even a transcription labelled as another instrument, can be read as a flute or a clarinet. It is saved per track (`stage.read_as`, docs/formats.md), so the track opens like that again from the multitrack, Play along or the Part menu; choosing the own instrument of the part goes back. The header of each lane in the multitrack has the same picker (a small note icon next to Open): choosing an instrument reads that track as it and opens it in the viewer of that instrument.
- **Drums** (`drum_viewer.py`): the hits of the drums part run from right to left towards the playhead, in 6 lanes (Crash, Ride, Hi-hat, Toms, Snare, Kick; each GM note goes to its piece with `instruments.percussion.piece_for_gm_note`) or, with "Staff", on a drum staff (percussion clef, cross note heads for cymbals and hi-hat, ledger lines). The size and the opacity follow the velocity; ghost notes (velocity under 45) are a ring; the open hi-hat carries a small ring on top; each tom carries its number (1 is the highest of the work). At the top, a ruler counts "1 & 2 & 3 & 4 &" from the bars of the work (if there are none, no ruler) and keeps it after the last one. The column of labels stays on top: what already passed hides underneath. Options in the bar: Lanes or Staff, "Kit", "Pieces" (a menu with a checkbox per piece and "All pieces") and zoom (wheel or magnifiers, from 1.5 to 16 s); a click on the viewer seeks to that moment. They are saved per work (`stage.viewer_options`, see docs/formats.md). **Kit** (`drum_kit.py`): on the left, with the lanes or the staff running towards it (like the piano keyboard in Scroll), the vector drawing of the drum kit from the front (kick, snare, as many toms as the work detected with their number, hi-hat, ride and crash) with QPainter. Each piece lights up at the instant of its hit with a brightness that comes from the velocity (from 25 % to 100 %) and fades linearly: 0.18 s kick and snare, 0.22 s toms, 0.15 s closed hi-hat, 0.40 s open hi-hat (which also opens the gap between its 2 cymbals), 0.30 s ride and 0.45 s crash. The pieces hidden in "Pieces" are shown off and dimmed. The "Kit" switch (action "Show or hide the drum kit" in the palette, `stage.viewer_options.drum-kit.kit`, visible by default; right click makes it visible again) shows or hides the drawing and the lanes take its place. The exported video draws it the same way (`OffscreenDrums`). The drawing is an image that is redone only if the lighting (quantized in 8 steps), the hidden pieces, the color or the size change; at rest it is not repainted.
- **Voice** (`voice_viewer.py`, `voice_panel.py`): on the left, a vertical keyboard aligned with the rows of the grid (white keys full width, black ones shorter; the C labeled on its key and all the naturals if the row is tall) that lights up, with the part's color, the keys of the notes that sound; next to it, the notes of the voice as bars on the pitch grid, with the note that sounds highlighted and those already passed dimmed. Outside the range of the instrument (tenor, soprano, choir) the grid darkens and a light blue band marks the range on the left; if the part does not fit, it is shifted whole by the octaves that leave the most notes inside and the bar says so ("Octave shift +1: the part does not fit this voice"). The original pitch curve (`pitch_curve` of the `.notes.json`, see docs/formats.md) is drawn as a dotted line with its gaps. Each syllable of the lyrics goes over its bar (the current one in the accent color); one that does not fall on any bar goes in a band at the bottom. Options: a "Roll", "Karaoke" and "Both" selector, "Lyrics", "Original curve", "My voice" (the microphone pitch over the bars, see "Microphone in practice"; off when opening and not saved) and zoom; they are saved per work (`stage.viewer_options`). The selector chooses what is shown: the roll with its keyboard, only the karaoke (the same `karaoke.py` component as the Karaoke viewer, with the app's settings) or both, the karaoke on the right with 38 % of the width and an adjustable splitter (going back to Both restores the proportion). By default, Both if the work has lyrics and Roll if not (right click on the selector goes back to that; so do the 3 palette actions "Voice viewer: ..."). Without lyrics, Karaoke and Both leave the usual notice in the bar ("No lyrics yet: transcribe them from the Jobs panel"). With only the karaoke, Lyrics, Original curve and the zoom are disabled. The exported video respects the mode (`SplitFrame` in the viewer engine).
- **Karaoke** (`karaoke.py`): the lyrics of `lyrics.json` in several lines, with the current one centered, bigger, and filled syllable by syllable (within a syllable it advances from left to right with time). When the line changes the text moves up with a 0.5 s transition and the lines that come in or go out fade. The empty times of the stanzas without alignment per syllable are spread by number of letters (`lyrics/timeline.py`). The lines are not the verses as they are: a single rule (`lyrics.timeline.arrange_lines`, docs/formats.md, "Lyrics") joins the tiny verses with their neighbor and splits the lines that are too long, the same in the karaoke, the voice viewer, the multitrack and the exported video. It works for any part (it shows the lyrics of the work) and is shown or hidden with `Ctrl+9` or the palette. The settings button of its bar (and "Karaoke settings" in the palette) opens a non-modal dialog with lines before and after the current one (0 to 3 and 0 to 4), size of the current line and of the others, and 5 colors (what was already sung, what is left to sing, lines already sung, upcoming lines and background); each change is seen at once, saved in the app settings (`karaoke/...`, not per work), each control returns to factory with a right click and "Reset" returns everything. Without lyrics, the bar says "No lyrics yet: transcribe them from the Jobs panel".
- **Part menu**: the parts of `parts.available_parts` (a single one, "Full mix", in a work that is not separated; in a separated work also the curated units of Other, such as Sax, Trumpet, Organ or the Winds family, with their name, after Other), in the tree of the Tracks panel (`parts.part_tree_rows`, built from `audio/track_tree.py`): each child indented under its family, and a family that is not a part itself (Vocals when it is split) as a title that cannot be chosen; each part with the icon of its suggested instrument, the instrument, whether it has notes ("Has notes", "No notes yet", "Transcribing..." or the reason it cannot) and "Transcribe" if it has no notes and it can (if it is already being transcribed, the status bar says so). "Transcribe" queues `transcribe-track` of that track with its instrument (the piano and the mix run their usual step); the job is shown in the jobs panel with its progress, its log and Cancel, and when it ends the menu and the viewer update on their own. A viewer with a part without notes is never left empty without a reason: a card centred over the drawing area of its viewer (any of them: roll, piano, the accordions and the bandoneon, winds, strings, drums; `EmptyPartNotice` in the pane, shown by `StageSlots.refresh_empty_states`) says "No notes yet for this part" with a "Transcribe" button that queues the same job, and while it runs shows its progress ("Transcribing... 40 %") instead of the button; when the notes arrive the card disappears. The bar keeps the short "No notes yet" notice.
- **My part**: a place without a chosen part shows the user's, the Play along one or, without it, the piano (or the mix). If Play along changes track, those viewers follow it. "Back to my part" (`back_to_my_part` in the palette) goes back to it. The notes button of a track in the Tracks panel opens it on top in its native viewer.
- **Split**: the Split button of the header or of a viewer's bar (`Ctrl+7`) adds a second viewer below, with the same part (the staff next to the piano); with 2, it closes the bottom one. Each viewer has its X. The proportion between the 2 is dragged and saved per work (`stage.split_sizes`) even if one is closed.
- **Header**: Video, Viewer, Split and sidebar. Keyboard (`Ctrl+2`), Notes (`Ctrl+3`) and Staff (`Ctrl+5`) stay in the palette and with their shortcuts: without the piano on the stage, Keyboard or Notes add it with that part alone, and hiding the last part of the piano removes it from the stage.
- **Resizing**: every boundary on the stage has a visible handle (`ui/resize_handle.py`: `ThemedSplitter` for the splitters, `ResizeHandle` for the boundaries a viewer draws itself): between the video panel and the work area, between the 2 viewers, between the keyboard and the notes of the piano, between the roll and the karaoke of the voice, and inside the string, fingering and drum viewers (fingerboard against lane or roll, kit against lanes, kit width). The cursor becomes a resize arrow over a handle, the handle lights up in the accent color on hover and while dragging, and a double click returns that boundary to its default proportion. Each part keeps a minimum size that leaves it readable, so a drag stops there. The video and the parts inside a viewer are saved per work in `stage.part_shares` and the proportion of the 2 viewers in `stage.split_sizes` (docs/formats.md), and come back when the work is reopened.
- **Showing again what was closed**: the video and a closed viewer come back with a visible click. (1) The Viewer menu lists under "Parts on the stage" Video and, if the menu belongs to the piano viewer, Keyboard and Notes, checkable and with their shortcut (`ViewerMenu.part_toggled`, which `StageSlots` forwards to `WorkView.toggle_part`, the same logic as the shortcut and the toggles of the bar). (2) On the stage itself, a small, discreet band (`RestorePartButton`, icon and tooltip with the header's shortcut) appears above the video ("Show the video") and, at the bottom, when the last viewer was closed ("Show a viewer", opens the Viewer menu). The bands are outside the piano's splitter, so they do not change the saved heights; they are not offered in fullscreen nor for the video of a work without video. The state is saved in `view.json` (`panels`).
- **Parts of the piano viewer are toggles**: the keyboard and the notes have no X. The bar of the piano viewer carries 2 toggle buttons, "Keyboard" and "Note roll" (`PianoPartsOptions`, with their shortcuts `Ctrl+2` and `Ctrl+3`), that show or hide each part and are saved in `view.json` (`panels`) as always. At least one part stays visible: the toggle of the only visible part is disabled (its tooltip says so) and `WorkView.toggle_part` ignores the request, so the shortcuts and the Viewer menu obey the same rule; the viewer itself is closed only with its own X.
- **Out of range**: the tablature puts each note on the most comfortable string and fret (`instruments.fretted.assign_frets`, in stretches of up to 48 attacks) and what does not fit the instrument is shifted by an octave and the bar says so ("Octave shift +1: ..."); of a chord with more notes than strings the highest ones stay. The instrument it is read with is chosen in the bar and saved per work (`stage.tablature_instrument`).
- **Fingering viewers** (the woodwinds and brass): Keys (woodwind keys), Valves (valves), Slide (trombone slide), Harmonica and Bandoneon. On top, a panel with the big note and the fingering diagram; below, the time lane, a piano roll by default (see "Notes in each viewer") with the fingering inside each block (Compact in the Notes option shows the short chips lane instead; click to go to that moment, wheel for zoom). The line of each viewer comes from the melody of the part (the highest note of each attack) with the data entries and fingering algorithms of the instrument catalog (`fingering_lines.py`, without an interface): the woodwind's fingering table, `piston_fingerings` and `slide_fingerings` (with 1-2 before 3 alone), `harmonica_options` (without bending or slide first and then the hole closest to the previous one) and `assign_bandoneon`. What the table does not cover (the oboe and the English horn from C#6, the bassoon from Eb4, the altissimo) comes out as "Not in the fingering table" with a "?" over the diagram, without marked keys; a doubtful fingering is shown hatched and with its reason. The bandoneon lights the suggested button of each note that sounds with the color of the bellows direction (green opening, violet closing), the alternatives in the same direction as a dashed ring and those in the other direction as a dashed ring with "↔", each one in the direction of the lit note it belongs to (an alternative exists only while its main note is lit, so the next step shows none: `bandoneon_lit`); the bellows in the middle opens or closes. The harmonica writes blow `4`, draw `-4`, each semitone of bending with `'` and the slide of the chromatic with `<` (a provisional notation).
- **Button viewers**: Bandoneon, Button accordion and Piano accordion. Their bottom lane is a button tablature and not the label lane of the other viewers. It is built as a separate, replaceable component, the time lane (`time_lane.py`): it receives the notes already resolved (`LaneNotes`: row, start, end, label and color of each one), the time window and the rectangle, draws into the frame's batch (`paint(batch, renderer, rect, now, window_seconds, ratio)`), returns the time of an `x` (`time_at_x`, for the click that seeks) and gives its preferred height; it knows nothing about buttons, so a piano roll (`RollLane`) can replace it without touching the viewer. What feeds it is `button_tablature.py`.
  - Bandoneon: 4 rows (right hand on top, left below, opening and closing, with the colors of the bellows) and on each bar the button number, with the duration as length. **Numbering**: there is no established numeric numbering of the bandoneon; Fiorio's writing (bandoneonist.ch) is on a staff and the diatonic "push/pull" tablature of other bellows instruments only gives the bellows direction. So the numbering of Caccia's layout (`data/layouts/bandoneon_142.toml`) per hand is followed, and the row gives the bellows.
  - Button accordion: System C or System B, 3 or 5 rows. One row per row of buttons (it is unisonoric: opening and closing give the same note) and the number of the button within its row, from 1 at the lowest. Each column goes up a minor third: the button of row `r` and column `c` sounds `53 + 3c + offset[system][r]` with offsets C `(0,1,2,3,4)` and B `(2,1,0,5,4)`; rows 4 and 5 repeat rows 1 and 2 one column higher. With 3 rows, each note has 1 button; with 5, 1 or 2 (the repeated ones come out as "(also row N)"), not "3 or more". The range is from F3 to A#6. The button is chosen by minimum-cost path (Viterbi, `assign_buttons`) with the distance between the hand's buttons. Sources of the layout: Wikipedia "Chromatic button accordion" (systems C and B, 3 rows plus 2 repeated), Dan Lindgren (on that same page), Nydana (CBA-C against CBA-B) and Ian Henry (keyboardion).
  - Piano accordion (the native viewer of the piano accordion and of the Stradella bass; in "View as", Keyboards): on top the treble keyboard of the instrument's range (F3 to A6, 41 keys), drawn horizontally with each C named, and below the left-hand Stradella bass grid, 6 staggered rows of 20 buttons (counterbass, bass, major, minor, 7th, diminished) with the C bass marked. The notes of the right hand light their keys in the right-hand color (shifted by octaves into the keyboard if needed); those of the left hand light the button that plays them in the left-hand color: a single low note its bass (or counterbass) button, a chord its chord button with its root. The big note column gives the top keys and the bass buttons ("Bass C", "Major chord G"). The lane has 4 rows: R, CB (counterbass), Bass and Chord; in the default Scroll mode the right-hand blocks carry no label, like the other viewers without a fingering, and the left-hand ones carry their button (`C`, `GM`, `Dm`, `G7`, `Bd`). The hand split and the button rules are in [instruments.md](instruments.md#piano-accordion-and-stradella-bass).
  - Bar options: System C | B and 3 | 5 rows (only the button accordion), Written or Concert, and Rings on both. All per work in `stage.viewer_options` (`system`, `rows`, `rings`), with a right click that returns them to their value (C, 5 rows, no rings) and actions in the command palette, without a shortcut (View group): "Button viewers: rings over the buttons", "Button accordion: system C", "Button accordion: system B", "Button accordion: 3 rows" and "Button accordion: 5 rows".
  - Rings: a hollow ring in the color of the bellows (bandoneon), of the part (button accordion) or of the hand (piano accordion, on keys and buttons) surrounds the button and shrinks until it reaches its exact size at the attack; with a chord there is one ring per button. It starts 1.5 s before (`RING_LEAD_SECONDS`): less than 1 s does not let the hand read and more than 2 s overlaps rings of neighboring notes in a fast melody; 1.5 s sits in the middle (a design criterion, not measured with a musician: tune it by ear). The ring starts at 3.2 times the button with the opacity growing from 0.2 to 1. It is a precomputed image scaled per frame (the shaders are already compiled).
  - Offscreen (`OffscreenFingering`) they draw the same way for the exported video.
  - **Options** (in the bar, per work in `stage.viewer_options`, right click goes back to the default): the entry it is read with, if the viewer reads more than one (in Keys the part's, or the sax suggested by timbre and register if the part is a sax or is not a woodwind: the brightness of the notes of its track against that of each saxophone, see [instruments.md](instruments.md#saxophone-suggestion)); Written or Concert in Keys and Valves (big written note and the real one small, or the other way around); the key of the harmonica ("Auto (C)" is the one suggested by the notes).
  - **Bar notice**: the suggestion with "calculated, may have errors" (the sax or the key of the harmonica), the shifted octave (the tablature rule) and how many notes were left without a fingering.
  - **Drawing**: the panel is painted with QPainter only once per step and size (cache of 48) and uploaded as a texture; the lane is rectangles of the same batch. `OffscreenFingering` is the offscreen scene of each one.
- **Transposition**: Roll, Tablature, Staff, Voice and the string and fingering viewers shift the same way as the piano (Voice readjusts the octave with the transposed pitch); the drums and the karaoke have no pitch.
- **Written pitch**: with a part of a transposing instrument (saxes, clarinet, trumpet, horn; guitar, bass and the tenor voice, which sound an octave below what is written), the staff bar has "Written" (the default, the notes as the player reads them: shifted by what the instrument's entry asks, `-transposition`) and "Concert" (as they sound). With an instrument that sounds as written, the 2 options stay disabled ("This instrument sounds as written"). It adds to the work's transposition and is saved per work (`stage.viewer_options`, `staff.pitch`).
- **Drawing**: Roll, Tablature, Drums, Voice and Karaoke are `RhiCanvas` like the piano roll, with a single batch of rectangles per frame. The texts go in an atlas (`TextAtlas`); since the atlas can grow in the middle of a frame, each scene first asks for the entries it is going to use and then draws.
- **Viewer engine** (`viewer_engine.py`): each scene (keyboard, waterfall, roll, tablature, strings, fingering, drums, voice, karaoke) is also drawn offscreen, without a window and given a time, with QPainter on a `QImage` (`OffscreenKeyboard`, `OffscreenFallingRoll`, `OffscreenPianoRoll`, `OffscreenTablature`, `OffscreenStringViewer`, `OffscreenFingering`, `OffscreenDrums`, `OffscreenVoice`, `OffscreenKaraoke`, each with its own clock; `render_frame` and `render_stage_frame` stack the viewers with the splitter's proportion). It is the input of the video exporter. The fixed staff (Notes) has its offscreen frame in `staff_frame.OffscreenStaff`: a hidden notes view of its own that is resized, set to the requested time, finishes its pending layout and is drawn with `QWidget.render` (the same time gives the same image). Pages and Strip do not have an offscreen frame: in the video the staff always comes out in Notes.
- **Scrolling scene** (`scrolling_scene.py`): Drums and Voice share the time window with the playhead at 22 %, the zoom with the wheel and the click to seek.
- **String viewers** (`string_viewer.py`, `string_viewer_controls.py`; the notes on the strings, `zapada/instruments/string_notes.py` and `tablature.py`): Guitar, Bass, Ukulele and Bowed strings. Each one is a scene of the engine (`StringViewerWidget` on screen, `OffscreenStringViewer` offscreen) with 3 areas: the horizontal neck (lowest string at the bottom, frets with their markers; on the bowed ones, without frets, the guide tapes of the 1st position and the band of the hand position), a panel on the right (a guitar or ukulele part without any chord and without a suggested strum has nothing to put in it, so the neck takes its width) and a time lane below. On the neck what sounds is filled with its finger; each open string has its chip with the name to the left of the nut (always visible, with the chosen tuning), which fills and lights the string up to the nut when that string sounds open; what comes next, as a faint dot with a thin solid ring (the "Next" swatch of the legend), never dashed; all the frets are numbered and, if what sounds asks for frets beyond 15 with an open string between them, the neck is lengthened so as not to lose the nut; and with 1 or 2 notes sounding, the other places that give the same note as dashed rings in the same color, without fill. An alternative is lit only while its main note is lit and drawn on the neck: both come from the same `lit_state` of the instant, the neck window never leaves a sounding note out for the next attack, a chord wider than the window stretches the neck so every note is drawn at its own fret (never as a false open string), the next notes are drawn only where they fit, and a main that does not fit the window or an alternative at or below its first fret (which would be drawn as a false open string) is not drawn.
  - **Guitar**: panel with the chord that sounds (its name, its quality and its diagram with fingers, open and muted strings) and the next one; tablature lane with the chord names. **Bass**: panel with the note, its string, fret and finger and its function in the chord of the work's harmony (the main source, as in Compare). **Ukulele**: like the guitar, with the strumming lane (down and up arrows taken from the attacks, with the stroke that sounds lit and the suggested pattern in the panel) or the tablature one. **Bowed**: panel with the note, its string and finger and the position; lane with string and finger of each note.
  - **Fingering**: frets with `assign_frets` (Viterbi) within an area of the neck when a position is chosen; one finger per fret from the hand position (`hand_positions`, `event_fingers`, with a barre of finger 1 with more than 4 fretted notes). The bowed ones use `assign_bowed` with the semitones each finger reaches (`FINGER_REACH`). Violin, viola, cello and double bass use the same finger distances as the violin.
  - **Viewer menu**: the native one comes from the entry (`viewer_catalog.string_viewer_of`): bowed strings in Bowed strings, fretted ones with the lowest string at E1 or lower in Bass, those with 6 strings or more in Guitar and the rest (ukulele, mandolin, charango) in Ukulele. Any pitched part can be read in any of the 4.
  - **Options** (viewer bar, each one returns to the default with a right click): instrument of the family it is read with (7- and 12-string guitar, 5- and 6-string basses, fretless, mandolin, charango and the others with an entry), tuning of the entry, capo (guitar and ukulele), position, what each dot says (finger, note or degree in the chord), strumming lane and pattern (ukulele) and compact. They are saved per work in `stage.viewer_options`, like those of the fingering viewers (see `formats.md`).
  - **Compact**: only the neck, without panel or lane; also with "Compact string viewers: only the neck" in the palette; a viewer shorter than 250 px becomes compact on its own.
  - **Transposition and octave**: the notes shift with the transposition; what does not fit the instrument is shifted by an octave and the bar says so, as in Tablature.
- **Extension point of the viewers**: each new family viewer adds its id to `view_state.VIEWERS`, its entry in `viewer_catalog.NATIVE_VIEWER_BY_FAMILY` (or per entry in `family_viewer_of`, like the string and fingering ones) and its rule in `viewer_block_reason`, and its panel in `Stage`, with its widgets and options gathered like `StringViewers` and `FingeringViewers` (`canvases`, `option_widgets`, `options()`, `set_options()`, `options_changed`, `apply`, `repaint`; the drums, the voice and the karaoke have their widgets in `Stage.song_canvases` and their data and options in `SongViewers`, with the same `options()`, `set_options()`, `options_changed` and `repaint`) and its options in `stage.viewer_options`, and its frame builder in `video_frames.OFFSCREEN_VIEWERS` to export it to video; the Viewer menu, the saving per work and the engine take it from there.

**Measurements** (12-core CPU (24 threads), 1 thread): the Drums kit with "a rock work" (2594 hits, 3 toms) at 1920 x 540 (8400 frames at 60 per second, with other processes running): the batch of a frame takes 2.4 ms without the kit and 6.8 to 8 ms with it; repainting the kit image (675 x 540) costs 5.7 to 7.3 ms and happens in 57 % of the frames of this work (there is almost always something falling), below the 16.7 ms of a frame. Building the tablature of 3000 notes takes 57 ms and is done only when notes, instrument or transposition change; the batch of a tablature frame, 2.4 ms. With a band work at 1920 x 1080 (median of 230 frames): the batch of a Drums frame takes 1.9 ms in lanes and 2.3 ms on the staff, Voice 3.3 ms (with lyrics and curve) and Karaoke 0.75 ms, all below the 16.7 ms of a frame at 60 per second. Offscreen, a 1920 x 1080 frame takes 6 ms (Drums in lanes), 9 ms (Drums on the staff), 8.6 ms (Voice), 2.1 ms (Karaoke) and 1.2 ms the fixed staff (7.5 ms the first one, which engraves with Verovio). An offscreen 1920 x 1080 frame takes 9 to 80 ms depending on the viewer (the first one of each scene is the most expensive because it builds its fixed images), so a minute of video at 30 frames per second is 16 s to 2.4 min of CPU per viewer on 1 thread (the video export can spread the frames among processes).

**Measurements of the fingering viewers** (12-core CPU (24 threads), 1 thread, offscreen at 1920 x 400): a frame with the same note as the previous one (only the lane) takes 0.8 to 1.3 ms in the 5 viewers; the first frame of a new note, which paints the panel, 4.3 to 6.2 ms (Keys 4.3 to 5.9, Valves 4.7 to 5.3, Slide 4.5, Harmonica 4.7 to 5.7, Bandoneon 6.2), within the 16.7 ms of 60 frames per second. Building the line of 3000 notes: Keys 10 ms, Valves and Slide 14 ms, Harmonica 13 ms, Bandoneon 80 ms, and the sax suggestion 13 ms; it is done only when notes, entry, options or transposition change.

**Measurements of the string viewers** (12-core CPU (24 threads), 1 thread, a dense part of 3000 notes): building the notes with their fingering takes 70 to 120 ms and is done only when notes, instrument, options or transposition change. The batch of a frame on screen at 1920 x 560: guitar 4.3 ms, ukulele 2.4 ms, bass 1.8 ms and violin 1.6 ms, within the 16.6 ms of 60 frames per second (the GPU does the drawing). Offscreen at 1920 x 1080: guitar 15.5 ms per frame, ukulele 8.6, bass 8.8 and violin 9.5 (the first one, 12 to 59 ms); at 1440 x 560, 4 to 8 ms and the compact one 2 ms.

### Notes in each viewer: Scroll and Falling

Every pitched viewer has the **Notes** option in its bar: the viewer's own (the usual representation; its label names it, for example the tablature, and on the fingering viewers it is called Compact, the chips lane), Scroll (the horizontal piano roll) or Falling (the falling piano roll). The viewers with a time lane (Keys, Valves, Slide, Harmonica, Bandoneon, Button accordion, Piano accordion, Tablature and the strings) open in Scroll (`view_state.LANE_ROLL_VIEWERS`); the piano, the voice and the drums open in their own. It replaces only the time lane (`roll_lane.py`, `RollLane`); the neck, the keyboard, the fingering panel and the lyrics do not change. It is saved per work in `viewer_options` (`notes`) only when it differs from the viewer's default, right click goes back to the default, the V key moves the focused viewer through its 3 modes and the palette has 3 actions ("Notes in the viewer's own representation", "Notes as a piano roll scrolling sideways" and "Notes as a piano roll falling"). A section with N lines (Trumpet 1 to 3) draws a single roll with N shades. The Drums in Falling have 1 column per piece falling towards their kit. The exported video draws the chosen mode (`video_frames.show_notes_mode`). The family that saves the choice is `notes_modes.py`.

**The roll in Scroll** reads like a piano roll with the fingering written on it, so a section (Trumpet 1, 2 and 3) can be followed without knowing the instrument:

- **Pitch by height**: each semitone is a row, the higher the note the higher the block, over soft rows, octave lines and the 10 lines of the treble and bass staves (`STAFF_PITCHES`). The left edge names the notes in sight first and then each C, never 2 names closer than a label (`edge_label_pitches`).
- **Blocks**: each note is a block from its start to its end (rests are empty space), 14 px tall when it carries a fingering (`block_height`). Inside goes the fingering (the valves `1-3`, the slide position, the harmonica hole, the button number, the fret or, on the bowed strings, the finger) when it fits (`label_x`), in a dark or light ink by the block color (`ink_for`); beside it the note name, when it fits before the next block of its row (`name_x`). An uncovered brass or harmonica note is an empty block. The bandoneon paints each button in the color of its bellows direction.
- **Time**: bar lines and beat lines from the bars of the work (`grid_times`, `set_measure_times`), the playhead in red with a "Now" pill, the past dimmed and the next note of each line with a glow ring (`next_positions`).
- **Lines**: each line keeps its shade of the part color, and with 2 or more lines a legend at the top right names each one (Trumpet 1, Trumpet 2).
- **Harmonics**: on Valves and Slide the Harmonics chip of the bar (off by default, saved as `harmonics: "on"` in `viewer_options`, right click turns it off) writes the harmonic number after the fingering (`1-3 h4`), a guide for the lips.
- **Tooltip**: pointing at a block shows its note, its line, its fingering in words ("Valves 1-3", "Slide position 2", "Hole -4", "Button 12", "String 1, fret 3"), its harmonic and how long it lasts (`RollLane.tooltip_text`, `RollLaneScene.hover_text_at`).
- **First time hint**: until the first note is pointed at, a hint at the bottom right explains how to read the roll; pointing at a note hides it for good (`notices/roll_help_seen` in the settings).

The layout without drawing is pure functions in `roll_lane.py` (`pitch_top`, `time_x`, `block_rects`, `label_x`, `name_x`, `next_positions`, `edge_label_pitches`, `staff_line_pitches`, `grid_times`, `note_at`, `block_text`). Falling keeps its falling blocks without labels. `tests/test_roll_lane_layout.py` proves the layout, the notes of each lane viewer and the tooltip; `tests/test_note_lanes_e2e.py` (real clicks) the hint, the tooltip, Compact and back, and the Harmonics chip.

**Painting cost**: batch per frame (`paint_scene`, target 16.7 ms), median of 60 frames, 3000 notes in 40 s, 1920 x 560, offscreen:

| Viewer | Scroll | Falling |
|---|---|---|
| Guitar | 4.04 ms | 5.28 ms |
| Winds (valves) | 0.77 ms | 0.83 ms |
| Drums | 14.21 ms | 8.87 ms |

All under 16.7 ms. Peaks: the Drums in Scroll reached 19.7 ms and the first frame of the guitar 37.5 ms (building the geometry, once per work).

### Multitrack view

A work with more than 1 instrument always opens in the multitrack (`multitrack_section.py`, `multitrack_view.py`, `multitrack_canvas.py` and the drawing of each lane in `multitrack_lanes.py`), with no viewer open, whether it comes from the library, from Recent or from the app restoring the last work at start; one with 1 instrument opens in its viewer. A work whose `curation.json` was written by an older version (see "Reprocess notice") still opens in the multitrack: its lanes and parts are the tracks of `stems.json`, as in the mixer, until Reprocess curates it again (`curated_tracks.read_current_curated_tracks`); a broken file still shows its error. What is kept per work still comes back: the track mix, the position, and the viewers of the stage with their parts and options (`view.json`), which show again as the person left them when a part is opened. A viewer chosen while the multitrack shows all the parts (shortcuts, the palette, the Viewer menu) opens the part that viewer shows. There is one lane per track, in the order of the Tracks panel, grouped as the same tree of families (`audio/track_tree.py`, `multitrack.lane_rows`): a family split into children (Vocals into Lead vocal and Backing vocals, the curated Other and its Winds) is a lane of its own, first, with the waveform of its whole track and its M, S, volume and "I play" (they act on the whole track, as in the Tracks panel), and its children go indented under it; no track has 2 lanes. The caret of a family lane ("Show or hide its parts") hides or shows its children; what is closed lasts while the work is open (it is not saved and is not shared with the Tracks panel). A family lane has no notes, Open or View as, and a double click on it opens nothing; the docked mixer and the chips keep one strip per child, and the row of a family in the Tracks panel keeps its M, S and volume.

- **Bar**: "All parts", the number of tracks, zoom in and out (also `Ctrl+wheel`, `+` and `-`), "Follow playhead" and the height of the lanes (40 to 140 px, 56 by default). Following the playhead moves the time window on every frame while it plays.
- **Ruler**: bars (or seconds if the work has no bars) and the Chords and Sections rows, always visible; when empty they offer to read the chords or find the sections (see "Interface conventions"). Dragging on the ruler sets the A-B loop (emitted on release); a click jumps.
- **Header** (290 px, or more if the name and the instrument of some lane do not fit: the column takes just the width needed so they are not cut): color, icon, name, instrument and Open; below, M, S, the volume with its meter and the "I play" switch (exclusive among lanes and in sync with the bar's). Under 50 px of height it becomes 1 line without volume. M, S and volume operate on the mix state of the Tracks panel, with `Ctrl+Z`; a track that is not in the mix has its controls disabled.
- **Drawing per family**: voice with roll, pitch curve and syllables; keyboards with the 2 hands; guitar with roll, chords and strums; bass, winds and strings with roll; drums in rows with dots. The lane the user plays is tinted and says "Muted: you play it".
- **Without notes**: the waveform of the track and its state, with the button drawn in the lane: "Queued for transcription", "Transcribing... N %", "Could not transcribe" with "Retry", or "No notes yet" with "Transcribe" (on the tracks that can be transcribed).
- **Waveform**: the peaks of each track (200 per second) are computed in a separate thread and stay in `peaks/<track>.npz` of the analysis. In a band work, 1 track takes 0.70 s and the 9, 2.03 s.
- **Opening a part** (double click on the lane or Open): the multitrack stays as a strip of lanes on top and the stage shows the part in its family viewer. The viewer's bar says "All parts › Part in Viewer" (the part chip is still the Part menu, the viewer the Viewer menu) and Split keeps working. `Escape`, the X or "Multitrack: back to all the parts" go back to all the parts. The open part, the height, the zoom and the following are not saved: reopening the work shows all the parts. The strip shows all its lanes if there is room; with little height (split viewer and jobs panel open) it shrinks down to 1 lane and the rest is reached by scrolling, without enlarging the window. No saved boundary (`stage.part_shares`) or mixer height takes it below that lane, and the breadcrumb stays on the top viewer's bar (only its icon at the narrowest widths). Each row of the strip keeps M, S and a small volume (without a meter) that fit in the 15 px row: they are the same controls as the full lane (`LaneHeader.set_layout_mode`), emit the same signals and write the same mix (a single source of truth), with the same translated tooltips and the right click that resets them; a click on them does not change the part. Recovering or removing a unit of Other rebuilds the lanes and the Part menu. Notices are placed over the multitrack and the stage together.
- **Measurements** (12-core CPU (24 threads), offscreen 1920 x 1080 window with a 1238 x 885 canvas, a 306 s band work playing and following the playhead): the batch of a frame with the 9 real lanes takes 6.30 ms median and 7.43 ms at the 95th percentile (257 frames, 12334 rectangles); with 10 lanes (one repeated), 6.48 ms and 7.11 ms, against a budget of 16.7 ms per frame at 60 per second. The batch draws the bar lines and the chord cells as rectangles and caches the width of each text.

### Docked mixer

A DAW-style mixer below the multitrack (and below the stage with a part open), above the transport (`mixer_dock.py`, `mixer_controls.py`). It opens and closes with the "Mixer" chip of the multitrack bar, with the palette ("Show or hide the mixer") or with `Ctrl+Alt+M`; the splitter between the work and the mixer changes its height (minimum 230 px); the button of the mixer bar maximizes it (the work is hidden) and restores it, also from the palette. Open, height and maximized are saved in `view.json` (`mixer`).

- **Strip per lane** (about 78 px, with horizontal scrolling): color bar, icon, name with a tooltip, horizontal pan (double click or right click centers it; "L 30", "C", "R 30"), vertical fader with a dB scale (double click or right click to 0 dB), stereo meter with peak hold and a clip light (a click turns it off), M, S, Play along and Open. They are the same controls as the lane and write the same mix (with `Ctrl+Z`): what moves in a strip moves in its lane and the other way around.
- **Master strip** on the right: the player volume (the same slider as the transport, cubic curve) and the output meter.
- **Lane header**: a thin stereo meter and a compact pan (the strip with a part open keeps M, S and the volume).
- **Pan**: from -100 to 100 per track; constant power on a mono track and balance on a stereo one, with a ramp, in the live mix, the Optimize proxy and the exported video. The mono law uses the square root of 2 (a track in the center stays the same and sounds 3 dB louder at the extreme). A curated unit adds its pan to its parent's and sounds even if its gain does not exceed the parent's: if its pan differs from its base's, the file is read twice (its own term and, subtracted, the base's with the base's pan; key `base_term` in the gains and the pans).
- **Meters**: the mixer reports the peak of each channel of each track and of the output about 30 times per second; they fall at 0.7 per second, hold the peak for 1.2 s and the zone (green, amber, red) is set at -12 and -3 dB. Paused, they go back to zero.
- **Measured cost** (a 306 s band work playing with the mixer open, offscreen 1920 x 1080 window, the same method as the Multitrack view): measured with a band work, the mixer open and playing, offscreen (median / p95): with 9 lanes, the canvas batch 6.1 / 6.7 ms; with 10 lanes, 6.4 / 7.0 ms. Each level report (about 30 times per second) costs 0.10 ms (p95 0.12 ms) in the interface. Repainting the whole mixer costs 6.8 / 7.5 ms.

### Score view

It is the Staff viewer of the stage: it is chosen in the Viewer menu, shown or hidden with `Ctrl+5` or the palette ("Show or hide the staff") and hidden again with the same toggle or the X of its viewer bar (the score bar has no X of its own); with Split it is seen next to the piano, so video, notes and staff can be seen at once. The video is not hidden if no viewer is left. It starts hidden. With a part of a track (Part menu) it shows the fixed staff of that part, with Pages and Strip disabled because it comes from transcribing audio. It shows the score engraved with Verovio, read only, synced with the playback. The notes, comparison, spectrogram, lookahead and zoom options of the roll are shown whenever the roll is shown. The score bar (Notes/Pages/Strip, previous and next page, zoom, in Notes the "Use <key>" button and the key selector) goes inside the panel's header.

- **Three views**: a "Notes | Pages | Strip" control in the panel's header, with Notes first and by default. It is saved per work (`score_layout` in `view.json`). In Notes the pages, the zoom and the page buttons are hidden; Verovio does not load the whole score until Pages or Strip is chosen. If the saved view is disabled for the work, it opens in Notes without overwriting what was saved.
- **When Pages and Strip apply** (`score_reliability.py`): a score work is reliable; a MIDI work only if the original MIDI is quantized (`midi_quantization.is_quantized`, cached per file; an error from `mido` is logged and counts as not reliable); audio and video are not. If it is not reliable, Pages and Strip stay disabled with their explanation: "Audio transcription does not give reliable measures, meter or key." or "This MIDI was played live, not exported from notation software, so its measures and meter are not reliable.". The review notice of the optical reading is shown as usual.
- **Annotated chord (Notes)** (`notes_view.py`): 3 areas in a row separated by thin lines. On the left the huge chord symbol (104 px, 120 px if the panel is 500 px tall or more, 72 px if it is under 1400 px wide; it shrinks if it does not fit) with the quality below ("Dominant", "Major"). In the middle the fixed staff, as big as fits, with each note annotated on the right: a guide line in the color of the hand up to its name ("C#4") and its function in the chord ("R", "3", "5", "7", "9", "#11"); the annotations stack with at least 24 px between them. On the right 4 facts: Root, Bass, Position ("Root position", "First inversion") and Sounding ("1 played · 4 with pedal", "7 played"); one without a value (the root of an interval) is not shown. Without notes, "No notes" and "Play the work.", with the staff empty and without facts (never dashes). In a narrow panel everything is compacted (300 px label, 220 px facts, 24 px gaps).
- **Fixed staff**: a grand staff (treble and bass, with a brace) without meter, bar lines, cursor or rhythm. Right hand on top and left hand below; a note without a hand goes by pitch (middle C and above, on top). The color is that of each hand, and the neutral ink if the hand is not known. It is a minimal MEI engraved with Verovio in the same process (about 3 ms the first time) and passed through `QSvgRenderer`, with an LRU cache per notes, sustained notes, key, ink and spacing (`staff_mei.py`, `static_staff.py`). Below there is always room for the "Ped." of the sustain pedal, which is drawn while it is pressed. The key signature is drawn and only the accidentals the key signature does not cover are written. It respects the transposition. No note is lost for being short (`sounding_notes.py`): each one lasts on the staff at least its minimum figure, a sixteenth note at the work's tempo (the median between beats of `score/<source>.tempo.json`, or 120 quarter notes per minute without a tempo map), so the staccato of a transcription (a band work: notes of 30 to 50 ms) is seen as the keyboard lights it. In an audio transcription notes with a very low known velocity (under 20) are ignored while others sound; if they are the only ones, they are shown, so the staff never says "No notes" with the keyboard lit. A 0.1 s tail is kept and it is only redrawn if the chord changes.
- **Pedal notes**: with the sustain pedal pressed (`pedal` stretches of the main source, passed by `work_view.py`), the notes released since it was pressed keep sounding: they are drawn with the color of the hand mixed at 40 % with the background, their name in a muted tone and their function with a faint border, and they count for the chord (`find_held_notes`). In Chopin's Ballade No. 1 at 0:54.7 E4 sounds and the pedal holds A2, G3, A3 and C#4: the chord is A7.
- **Key** (`key_picker.py`): the selector of the bar shows "Key" and the chosen one ("No key", "G major"), with a check mark if it is the one suggested by the work (tooltip "This is the key suggested by the work"). Next to it, the "Use G minor" button applies the suggested one; it only appears if there is a suggestion and it is not the chosen one. The suggested one is estimated once per load of the main source with `estimate_key` on the notes weighted by duration. The selector opens a 400 px grid: "No key", the "Suggested by the work" row with its "Use" button, and the 24 keys in 12 rows by key signature (the number of sharps or flats, the major and its relative minor), with the suggested one in the accent color and the label "Suggested". It is fully operable with the keyboard: arrows to move, Enter to choose, Escape to close without changing. Choosing one rewrites the staff and the chord at once and is saved per work (`staff_key`). With transposition, the key used to write is transposed too (`key_names.transpose_key`) and the saved one stays in terms of the work.
- **Layout of the stage**: from top to bottom, the video and the viewers in the order of their places (see "Stage and viewers"). The viewers are saved per work in `view.json` (`stage`) and the heights per notes view in the settings (`layout/stage_scroll` and `layout/stage_falling`, 4 values: video, viewers and the 2 parts of the piano in the order of the view; hidden parts keep their height).
- **Work only if it is visible**: with the panel hidden the score is not engraved and the cursor and highlights do not move; when it is shown it is engraved (if needed) and catches up with the playback.

- **Layout**: "Pages" (pages of 1500 x 2100 units with previous and next page buttons) or "Strip" (a single continuous strip with horizontal scrolling). The SVG is engraved once per work, layout and transposition, in a background thread, and cut into tiles drawn on demand; the highlights, the cursor, the markers and the loop are items on top, so it is not engraved again while it plays. The zoom (buttons or Ctrl+wheel) scales the view.
- **Sync**: `score_timing.py` turns Verovio's timemap into seconds of audio with `tempo.json` (bars and beats) or, if it does not exist, with the MIDI's tempo. In an imported score work (`omr` or `notation`) the notes that light up and those a click jumps to come from the entries with `score_id` of `notes.json`, that is, the same ones the piano roll draws; a tie without its own entry jumps to the bar. If the ids of `notes.json` are not in the score (another version of Verovio) it is noted in the log and the timemap is used as in the works built from the transcription. The cursor is a vertical bar over the current system; the notes that sound are highlighted with the colors of the hands (right hand on the top staff, left on the others). In "Pages" the page changes on its own when the cursor moves to another. In "Strip" the strip advances on its own and continuously: while it plays, the cursor stays fixed at the same fraction of the width as the playhead of the roll (`PLAYHEAD_FRACTION`, 22 %) and the strip scrolls under it on each clock frame, interpolating x between the note start points of the timemap (`interpolate_anchor` in `score_timing.py`), so it does not jump from note to note. Only the scroll bar moves, without engraving again. A jump or a drag of the timeline takes it to that position even when paused; while paused the user can scroll it by hand and on resuming it follows again. At the start and the end the strip stops at its edges (it does not leave half a screen blank like the roll).
- **Click**: a click on a note takes the audio to the start of that note; on the rest of the bar, to the start of the bar.
- **Syncing with the recording** (`score_sync.py`): the palette (Ctrl+K, "Score sync" group, only with Pages or Strip in view) has "Sync the score with the recording", "Mark the next measure as starting now", "Arm the sync from the detected beats", "Clear the sync anchors", "Undo the last anchor change" and "Redo the last anchor change". With the mode active a click on a bar does not jump: it sets an anchor (bar, instant of the playback), and the `D` key marks the bar after the last one tapped, so each bar can be tapped while it plays. Each anchor is shown as a bar at the start of its measure (faint if it came from the automatic build): it is dragged sideways (it does not cross its neighbors) and right click removes it. With the table empty the mode builds itself from the tempo map or the downbeats of `markers.json`. The undo shares the work's Ctrl+Z with the hands and the mixer. Each change redoes the score's time without engraving the SVG again (the cursor, the lit notes and the markers are repositioned at once) and is saved in `score/<source>.sync.json` (docs/formats.md).
- **Cost of the sync** (a score of 200 bars and 17 pages, `tempo-changes` repeated, with the suite's tests running in parallel): tapping a bar, with the clock, the reframing of the cursor and the saving, takes 4.1 ms median (5.4 ms at the 95th percentile; the maximum, 45 ms, was the first pass); redoing the time with the whole table, 4.3 ms; a cursor frame, 0.45 ms. Memory: +1 MB (253 MB RAM peak with the score and 200 anchors) and the file weighs 14 KB. It runs on the CPU, without a GPU. With strong rubato (tempo between 60 and 140 per minute) building from the downbeats leaves the cursor at most 0.008 bars from its real position; without building (a single straight line of constant tempo over that recording with rubato) the error reaches 2.85 bars, and built over a truly constant tempo it is under 0.05 bars.
- **Transposition**: the transport's transposition is passed to Verovio (option `transpose`), so the score is engraved again with the notes shifted.
- **Markers and A-B loop**: drawn as lines and a band over the score.
- **Without a score**: a message and the "Create score" button are shown, which queues the score step with the usual progress dialog and, when it finishes well, loads the viewer. If the engraving fails, the error comes out with a code (`score-render-failed`).
- **Full score** (score-all): the score built by the `score` stage carries one part per transcribed instrument (`score_parts.py`, the engine in `engines/omr/omr_tools/full_score.py`), in score order, with clef, transposition and staff per family, the drums with their percussion clef and the lyrics of the voice (see `docs/formats.md`, "Full score"). A work without tracks is built with the piano alone. In Pages and Strip the bar has an "All instruments / <instrument>" selector (visible with 2 or more parts, `ScoreView.part_selector`): choosing a part engraves only those `<part>` elements of the MusicXML (`score_engraving.select_parts`, the piano's brace is kept if its 2 staves remain) and right click goes back to all. The viewer's cache keeps each part separately. The Export panel's "Score..." exports the whole score or only the parts you choose (see Export score below); the stage bar's Score menu and the library card still export the whole score.
- **Cost of building the score** (a band work, 156 bars, engine + PDF with Verovio, measured with `/usr/bin/time -v zapada-studio score`, with another suite running on the machine): 1 part (`piano-stem`, 1146 notes) 3.0 s and 203 MB maximum RAM; 5 instruments (drums, voice, piano, guitar and bass; 6538 notes, a 33-page PDF) 9.4 s and 237 MB. It runs on the CPU, without a GPU.

## Pitch and tempo: independent mode and coupled mode

The link button next to the transposition chooses how pitch and tempo relate (`pitch_speed.py` keeps the logic of the modes and `PlayerController.set_coupled` applies it):

- **Independent** (the default, the usual mode): the speed is the user's (25 % to 150 %) and the transposition changes only the pitch. The track mixer stretches with Signalsmith Stretch (`audio/stretch.py`, its default preset, the speed as the ratio between input and output and the transposition in semitones, the fraction carrying the cents; the formants move with the pitch). It was chosen in a blind test against the other real-time stretchers and won every round.
- **Coupled** (like a record player): the transposition of one semitone per step, in the same usual range (-12 to +12), also governs the speed, which becomes 2^(semitones/12): -1 semitone is 94 %, +1 is 106 %, and the range goes from 50 % to 200 %. Nothing is stretched, so there are no stretching artifacts: the mixer resamples with soxr at very high quality (`ResampleStage` in `mix_pipeline.py`). The speed control shows the resulting percentage, stays disabled and its tooltip explains that it follows the transposition.

What stays in sync: the visual clock runs at the exact speed (not the rounded one shown), so roll, waterfall, keyboard, A-B loops and practice follow the same time; the transposition is seen in the keyboard and the roll as always, and the live piano plays the transposed notes at the clock's speed.

Rules:
- What is heard always comes out of the track mixer (see "Track mixer"), which applies the speed and the transposition after summing the tracks, so there is a single stretcher however many tracks sound. mpv's audio stays muted and only follows the speed, because it drives the video clock (`audio-pitch-correction=no`, `pitch` = 1.0, no `af` chain).
- While the mix is loading, or if it cannot sound (a work whose tracks failed to open, an output device that does not open), mpv plays the original audio with its own stretcher, scaletempo2 (`audio-pitch-correction=yes`, `speed` and `pitch` = 2^(semitones/12)), and in coupled mode it resamples with soxr (`audio-swresample-o=resampler=soxr,precision=33`). Measured with `ao=pcm`: +2 semitones turn 440 Hz into 494 Hz and 70 % keeps 440 Hz.
- Changing mode does not reload or move the position: the mixer swaps its stage (stretcher or resampler) from the position that sounds and the clock changes speed from there.
- Moving the speed or the transposition changes the stretcher live, without restarting it, so there is no need to delay or group those changes (unit tests: a sine keeps its phase across block boundaries and live changes).
- Latency: the stretcher holds 2646 frames of input and 2646 of output at 44.1 kHz (120 ms in all). After every jump it is primed with that much real audio before the jump's position (`outputSeek`), so the first sample that comes out is the one at the jump and an impulse comes out within 2 ms of where it went in. At the end of the work the stretcher is flushed, so the output lasts the input divided by the speed (to 2 frames).
- Measured cost on a 24-core desktop (60 s of a song, 512-frame callbacks, 1 core): 1.4 % of a core at 100 %, 1.5 % at 100 % with -2 semitones and 1.6 % at 50 % (63 to 72 times real time).
- On uncoupling, the user's own speed comes back (it is remembered meanwhile: the speed shortcuts in coupled mode do nothing, but they save the value).
- Progressive practice needs its own speeds: starting it uncouples, and coupling with a practice running stops it.
- The transposition is not remembered per work (it always opens at 0), so a coupled work opens coupled and at 100 %.
- mpv's side (correction, pitch and speed) is isolated in `apply_audio_settings` and the constants of `pitch_speed.py`, and the mixer's in `StretchStage` and `ResampleStage` of `mix_pipeline.py`: changing either does not touch the logic of the modes.

## Fine tuning, tuner and input calibration

**Fine tuning** (chip to the right of the transposition, `tuning_control.py`): it opens a panel with 2 steppers, **Cents** (-50 to +50) and **A =** (reference A, 415 to 466 Hz; 440 by default). Works are assumed to be at 440 Hz: bringing the audio to 432 or to 415 (baroque) or correcting an out-of-tune recording does not move the notes of the viewers, which keep moving by whole semitones. The total shift received by the mixer, mpv, the Optimize proxy and the video export is `transposition + (cents + 1200 * log2(A / 440)) / 100` semitones, in floating point (`PlayerController.pitch_shift_semitones`); the live piano and the live voices of the other instruments also follow the cents and the reference A (the A4 of the sfizz synthesizer moves), while the keyboard and the score use only the whole transposition. The chip stays empty at the default values and, otherwise, says for example "+12¢ 432". It is saved per work (`works/<id>/fine_cents`, `works/<id>/reference_hz`). Right click on a stepper returns it to its value; on the chip, both (action "Reset fine tuning", `Ctrl+Shift+0`).

**Tuner** (action "Tuner", `Ctrl+T`, `tuner_dialog.py`): it listens to the microphone chosen in Settings only while the window is visible and shows the closest note, the cents and a needle. With an instrument and a tuning (the instrument entries with tunable strings) it points to the closest string and lists them. It has its own reference A (415 to 466 Hz, right click: 440). The pitch is found in stages (`tuning.PitchDetector`, `ANALYSIS_STAGES`): the coarse pitch is the periodicity of the latest audio (McLeod's normalized square difference function computed with an FFT, `tuning.coarse_period_hz`) on the shortest window that holds at least 12 cycles: 60 ms from 200 Hz, 100 ms from 120 Hz, 160 ms from 70 Hz and 300 ms below that (down to a 5-string bass's low B). The stage is the one of the last note heard, and a stage that finds a pitch below its range hands over to the next one, so a high note answers in a few tens of milliseconds and a bass string still gets its cycles. When the periodicity is under 0.7 (a voice, a noisy room) SwiftF0 (CPU, ONNX) decides on the whole 0.3 s window, and not more often than every 4th reading while it hears nothing. Either way the coarse pitch only says roughly where the note is; the FFT of the same window (Hann window, zero padding, a parabolic peak on the logarithm) decides the rest (`tuning.measure_fundamental`). First the octave: a peak counts as a partial only if it is a local maximum 10 times above the noise floor (the median of the spectrum up to 5 kHz); with 2 or more of the half partials (0.5, 1.5, 2.5 and 3.5 times the coarse pitch) present the note is an octave lower (a weak or missing fundamental), and with the odd partials under 3 % of the even ones it is an octave higher. Then the frequency is measured on the lowest partial that stands out, divided by its number, so the stretched high partials of a stiff string do not pull it sharp. A window where nothing stands out above the noise gives no reading. The readings (every 30 ms, from a fixed ring of the latest 0.5 s of microphone, `tuning.SampleRing`) go through `tuning.PitchTracker`: a new note is shown only after 2 consecutive readings past the middle between the two notes plus 0.2 semitones (16 readings for an octave jump), a single stray reading is ignored, the cents are the trimmed mean of the last 15 readings of the note, and when the 3 latest readings are all more than 6 cents to the same side of the older ones (a peg being turned) the mean starts over from them. The number only changes when the mean moves 0.75 cents or more, and the needle and the labels are only repainted when something visible changed. With no reading for 16 readings (about 0.5 s) the note is cleared. Measured with synthetic signals (`scripts/measure-tuner.py`, `tests/test_tuning.py`): sine, sawtooth and plucked-string tones at 41, 82, 110, 440 and 1318 Hz, clean and at -30 dB of noise, never read an octave away on the needle and stay within 1 cent (3 at 41 Hz); a pitch change reaches the needle in 50 to 110 ms for plucked tones and in 80 ms for a pure tone above 200 Hz (140 to 260 ms for a pure sine below 120 Hz, which has no partials to settle on); a decaying plucked string with noise at 7 pitches from E1 to E5 always shows its note; a tone with its fundamental missing never shows the octave. A reading is valid if the level is -55 dB or more and the periodicity (0.7) or SwiftF0 confidence (0.3) says there is a pitch.
Cost of the tuner, measured with `scripts/measure-tuner.py` on a 24-core desktop at 48 kHz and a single thread: 0.6 ms per reading on a 440 Hz tone, 1.0 ms at 110 Hz and 1.5 ms at 41 Hz (2, 3 and 5 % of a core at 33 readings per second), 3 ms on noise alone (10 %; it was 4.6 ms, 9 % at 20 readings per second, whatever the sound), and 0.09 ms per painted needle frame. Only while the tuner is open. Closed, the audio input is stopped and costs nothing.

Tests: `tests/test_audio_input.py` (detector, calibration, shared input) and `tests/test_tuning_e2e.py` (real clicks with a fake microphone, `tests/fake_audio_input.py`; no test opens a real microphone).

## Microphone in practice

Singing or playing a single-note instrument against the work, with the audio input of Settings (`audio_input.py`, a single one open: the tuner, the calibration, and "My voice" share it). The analysis is `audio/voice_pitch.py` (without Qt) on the tuner's detector (`tuning.PitchDetector`): every 50 ms or more it measures the pitch of the last 0.3 s window (the detector without stages, `PitchDetector(is_staged=False)`: SwiftF0 decides the coarse pitch on the whole window).

**My voice** (chip of the voice viewer, palette action "My voice: on or off", right click turns it off): it draws the microphone pitch as a thick line over the bars, green if it is within 50 cents of the bar that sounds, red if not, white where there is no bar. Each reading is placed where it was sung: the center of its window minus the calibrated latency (`audio/input_latency_ms`, which is the round trip), brought to the work's position with the player's speed. The pitch is drawn in the bar's octave (a man's voice sings the melody an octave lower and it counts the same). It is only drawn while it plays, with up to 60 s of trail; a jump back (loop, click on the timeline) starts a new trail. Only on the grid (Roll, Karaoke and Both); not on the Scroll or Falling piano roll. If the microphone cannot be opened, the chip turns off and the notice bar says why.

Palette action without a shortcut: "My voice: on or off".

Measured cost, on a 24-core desktop, 0.25 s window at 48 kHz, a single ONNX thread, blocks of 1024 samples: ~15 readings per second at 4.3 ms of CPU each = 6.6 % of a core with a voice with vibrato. The model is loaded once (0.09 s) and stays loaded; memory goes up ~18 MB over a process with the libraries already loaded (90 MB). Latency of the analysis: the reading comes out ~0.13 s after the sound (half the window plus the step, 4 ms of computation), and it is subtracted when placing it in time; with the device latency calibrated the note falls within 0.08 s of where it was sung (`tests/test_voice_pitch.py`).

Tests: `tests/test_voice_pitch.py` (generated melodies, sine waves and a synthetic voice with vibrato, in tune and out of tune: hits, deviation in cents, latency compensation), `tests/test_voice_viewer.py` (the My voice line) and `tests/test_microphone_practice_e2e.py` (real clicks with the fake microphone of `tests/fake_audio_input.py`). No test opens a real microphone.

## Instrument separation and solo instrument

Every recording is separated. The import dialog
offers only where to save the work, the video or audio only and the lyrics; "Quick, without a project" is the default
(right click on that option goes back to it). As soon as `audio.wav` is ready (it does not wait for the video) the
import queues `separate-stems`, `curate-stems`, `analyze` and `beats` (`pipeline.import_steps`; the beat of the song for
the metronome and the score, see "Metronome"). When the curation of the 6
tracks ends, `ImportSession` queues what follows from the tracks that stayed (`pipeline.steps_after_separation`):
`separate-vocals` and `lyrics` only with vocals, `separate-drums` only with a drum kit, `separate-others` only if
"other" stayed (and the person did not leave it on demand), `analyze-tracks` (the spectrograms of the separated tracks)
and `transcribe-tracks`. `analyze-tracks` and `transcribe-tracks` start with the tracks the curation already
made final and run again, in the same row, as each separation adds tracks. The score is not queued: it is made on
demand. The progress dialog shows from the start those steps as pending
(`TaskSession.expected_stages`); when the curation ends the announcement is replaced by the real steps, the "N of M"
count adjusts and the overall bar does not go back (`ImportSession.overall_fraction`). The work does not become a
project while it waits for the curation (`has_follow_up`).

A split the curation leaves out never vanishes from the dialog (`pipeline.held_after_separation`, `TaskSession.held_stages`).
Programmed drums (808s, drum machines, trap hats) count as a drum kit, so they are split. When the drums are doubtful, the
row of "Fine separation: drums" stays with a question mark, the state "Waiting for you" and the line "Waiting for your
answer: drum kit or percussion?" with the buttons Drum kit and Percussion: Drum kit records the decision in
`curation.json` and queues DrumSep; Percussion leaves the row skipped with its reason. Discarded drums and percussion show
the row as skipped with its reason. The footer says "Everything else is done. Answer the question to split the drums."
while only the answer is pending.

**Solo instrument** (`zapada.works.parts.solo_part`). After the separation, the parts with sound are the ones
`transcribe-tracks` reads (`parts.sounding_parts`: without the lines of a section and without "other" when its curated
units cover it). The work is of a solo instrument when:

- a single part has sound, or
- one part carries almost the whole mix (its SW track at -1.5 dB or more against the mix, `SOLO_DOMINANT_MIN_DB`) and
  every other part sounds at least 12 dB below it (`SOLO_LEAK_GAP_DB`): what the separation leaked from the soloist (a
  solo guitar left a phantom bass at -16.8 dB from its low strings, with the guitar at -0.3 dB). In a band the loudest
  track is between -4 and -24 dB from the mix, so it never qualifies. Two parts of the same SW track (lead and backing
  vocals with sound) are not a solo.

A solo instrument is transcribed from the original mix (`audio.wav`) with the engine of its instrument, not from its
separated track: the piano with Transkun through `transcribe-tracks`, which runs `transcribe-piano-stem --audio mix` (its notes keep
the `piano-stem` source); any other instrument with its family's engine through
`transcribe-tracks` or `transcribe-track`, which read `audio.wav` instead of the track (`tracks.json` records the origin
`mix`, docs/formats.md). `transcribe-tracks` reads only that part. A drum kit keeps its DrumSep pieces. The view of a
work without a saved `view.json` opens on that instrument's own viewer (`viewer_catalog.default_slots`: a violin on
Bowed strings, a voice on Voice, a piano on Piano) and not in the multitrack, even with a faint leak in another track;
the solo part is the person's part (`user_track`) and the Work panel says "Solo instrument: <instrument>" under the
steps, with the tooltip "A single instrument plays in this recording: its notes are transcribed from the original audio
with the engine that suits it". The Part menu and the mixer list every part, the leaks included.

With several parts each one is read from its own track with its family's engine. There is no transcription of the
mix: a recording that is not separated yet has no notes until its tracks exist.

Measured with `scripts/measure-solo-instrument.py` to choose between the mix and the separated tracks (first 40 s of 8 solo recordings with
annotated notes: 2 synthetic piano pieces rendered with the Salamander Grand Piano, 2 takes of Guitar-TECHS, 2 solo
violins of URMP and 2 solo voices of vocadito; note F1 of mir_eval with onsets within 50 ms and pitch within 50 cents):

| Recording | SW tracks kept | Solo part (instrument, engine) | F1 from the track | F1 from the mix |
|---|---|---|---|---|
| Piano, chorale | piano | piano (piano, Transkun) | 1.000 | 1.000 |
| Piano, arpeggios | piano | piano (piano, Transkun) | 1.000 | 1.000 |
| Guitar, take 1 | guitar (-0.3 dB), bass (-16.8 dB) | guitar (guitar, Basic Pitch) | 0.662 | 0.679 |
| Guitar, take 2 | guitar | guitar (guitar, Basic Pitch) | 0.694 | 0.692 |
| Violin, sonata | other, unit violin | other/violin (violin, YourMT3) | 0.892 | 0.960 |
| Violin, symphonic excerpt | other, unit violin | other/violin (violin, YourMT3) | 0.887 | 0.946 |
| Voice 1 | vocals (lead vocals; silent backing) | lead vocals (tenor, SwiftF0) | 0.703 | 0.703 |
| Voice 2 | vocals (lead vocals; silent backing) | lead vocals (tenor, SwiftF0) | 0.408 | 0.408 |

Every recording comes out as a solo of its instrument (the guitar take 1 thanks to the dominance rule; with a single
part alone it would have been read as 2 parts). The mix gives the same notes or better, except the guitar take 2, 0.002
below (2 notes in 40 s). A solo piano is transcribed by Transkun over the mix, the same engine on the same audio, so
its notes are the ones the mix gives. Separating a 40 s clip took 9 to 15 s (`separate-stems`) and up to 25 s with the Mega.

**Works without separation.** A work that is not separated has no notes; its separation stages and
`transcribe-tracks` are pending until the separation steps run (every step
has Do or Redo in Steps). Notes of the mix made by older versions (`midi/audio.notes.json`) are not read.

**Order**: `fetch`, `separate-stems`, `curate-stems` (with `analyze` and `beats`, which only read the audio), then each step as soon as what it reads exists: `separate-vocals`, `lyrics` (as soon as there are lead vocals), `separate-drums`, `analyze-tracks` and `transcribe-tracks` (both start with the curation), `chords` (it needs only the curation) and `separate-others` (with the curation of "other"); the `score` only on demand. Each step waits only for its own inputs (`requires`, and the queue makes them wait with `prerequisite_stages`):
- `transcribe-tracks` transcribes a part only once the separation that gives its track ended (`tracks_transcription.select_ready_jobs`): bass, guitar and piano after the curation, the lead and backing vocals after `separate-vocals`, the drum kit after `separate-drums`, the units of "other" after `separate-others`. When one of those separations ends, the session runs the stage again in the same row (`pipeline.FOLLOW_UP_TRIGGERS`, `TaskSession.refresh_follow_ups`) for the parts that are new or whose track was rewritten. The fold of "other" into the guitar or the piano does not rewrite that track (it writes its sum in `folded/`), so those parts keep their notes and are not transcribed again. A run whose parts all have CPU engines (the drum kit after `separate-drums`, the units of "other" after `separate-others`, the vocals) is a CPU step in the queue (`tracks_transcription.parts_resource`, read again at each scheduling pass while it waits): it starts at low priority beside a separation that fills the GPU instead of waiting for its VRAM; only a run with the piano (Transkun) asks for the GPU. The units of "other" exist only once `separate-others` writes its curation at the end (the units come from grouping all 53 heads), so they are transcribed right after it, with the CPU parts in parallel. Inside a run each note engine loads once: the engine scripts take `--serve` and a worker per script takes the parts in turn (`transcription/engine_workers.py`, `runtime/engine_serving.py`); parts at the same time on the CPU each take an idle worker or start one. Measured on 8 parts of a 3 min song on the CPU (Basic Pitch and SwiftF0): 22.8 s with a process per part, 13.6 s with the workers, the same notes. A solo work waits for every separation, since a later track could end the solo. `transcribe-piano-stem` (by hand) waits for the curation; `transcribe-track` of one track by hand still waits for the 5 separations.
- The chords read the harmonic mix of the curated tracks and run again when `separate-others` saves the heads of "other" it subtracts; the sections run again when the lyrics or the chords arrive later, unless the person corrected them by hand.
- The GPU steps are serialized by their measured VRAM (see "Resources per step"); the CPU ones (spectrograms, chords, curation, sections) run beside them.
- The lyrics come out as soon as `separate-vocals` leaves the lead vocals, without waiting for the drums or the Mega: it is the first thing that can be seen (karaoke) and it uses the GPU for a short while.
- `separate-others` is queued before `analyze-tracks` and `transcribe-tracks`: it is the longest separation and the end of the import's critical path, so it takes its GPU turn first and the notes fill the room left beside it (the queue starts jobs in arrival order). Queued after the notes, it waited 24 s for their VRAM and the import took 8 % longer (A5 measurement, 2026-12-14).

The `separate-stems` stage uses BS-Roformer-SW on the whole audio (vocals, drums, bass, guitar, piano and other) and leaves the 6 tracks in `Transcription/stems/`. `separate-vocals` runs the karaoke model on the vocals (lead and backing) and `separate-drums` DrumSep on the drums (kick, snare, toms, hi-hat, ride and crash); each one adds its tracks to the same `stems.json`, skips the model if its input track is silent (it stays in `skipped_models`) and releases the model and its GPU memory at the end. "Redo" and "Complete missing steps" treat both as ordinary stages. The notes always come from the separated tracks.

**Transcribing the notes** (`transcribe-tracks`): a single stage reads all the parts of the Part menu with their family's engine (piano with Transkun, drums by hits, lead vocals and bass with SwiftF0, guitar, backing vocals and the rest with Basic Pitch; rules in docs/formats.md). In the import dialog and in the jobs panel it has one row per part with the name of the track, and while it runs the row says the instrument and the engine ("4-string bass · SwiftF0"); it unfolds into its steps. If a part fails, the others finish, that part's row turns red with its error and "Retry" queues the stage again, which skips the parts that already have notes. The separation rows say what they separate: the tracks of each stage and, in `separate-others`, the heads of each pass ("Sax, Organ, ... (pass 2 of 7)"), with the `subject` event of the progress protocol.

**Curation of the 6 tracks** (`curate-stems`, CPU): as soon as `separate-stems` finishes, it measures the 6 tracks against the mix with the empty and leakage rules of the Mega heads, on its own scale (a threshold relative to the mix; table in docs/formats.md, "Sensitivity and curating again") and sends to Discarded those that contribute nothing; if the drums stayed, EfficientAT decides whether they are a drum kit or orchestral percussion (rule in docs/formats.md). What it decides feeds what follows: discarded vocals do not go through the karaoke or the lyrics, discarded, percussion or doubtful drums do not go through DrumSep, and a discarded "other" does not go through the Mega. Measured with 4 min of synthetic audio (CPU): 17 s in total with the loading of torch and the model, RAM peak 906 MB, within the cost of a CPU step of the queue (1500 MB, 4 cores); EfficientAT runs with 4 threads, those the queue reserves for it. Measured without listening on 10 works: the real SW tracks are between -4 and -24 dB from the mix and the clearly empty ones below -45 dB, so Normal only discards below -30 dB (or with almost no activity) and as leakage what is below -15 dB; a guitar at -15 dB that plays the whole song stays.

The `separate-others` stage runs after `separate-drums` and `lyrics`: the 53-head Mega (BS-Roformer, fp16, passes of 8 to 27 heads depending on the free VRAM, see "Resources per step") on "other", and it writes its part of `curation.json` next to `stems.json`. If the curation discarded "other" it stays "does not apply" (`other-discarded`) and skips all its steps.

The GPU does not wait between passes: while it runs a pass, one thread reads the masks of the next pass from the mapped checkpoint into RAM (`MegaModel.prune(..., upcoming)`) and 4 threads write and measure the heads of the previous pass (`separate.HeadWriter`: FLAC, read back, frame features); at most one earlier pass is in flight, so RAM holds two passes at most. Measured alone on a free RTX 3070 (synthetic band song of 3 min, 53 heads in 7 passes): 189.7 s before (mask loading 9.1 s and head writing 33.8 s with the GPU idle, 191 of 774 GPU samples under 10 %), 160.3 s after (2.3 s of mask copy and 4.0 s waiting for the last writes, 46 of 657 samples under 10 %).

**The Mega on the CPU.** Without a GPU every pass repeats the whole trunk over the whole audio, and the trunk is almost all of the time (20 s of audio on 8 threads: 8 heads 55.5 s, 27 heads 63.0 s). So on the CPU the engine does not use 7 passes of 8: `resource_budget.pick_cpu_mega_pass_size` takes as many heads as the free RAM holds (up to the 53 in one pass; each head holds about 1.5 times the audio as float32), and the queue does not cap it (only `ZAPADA_MEGA_PASS_SIZE`, or the ceiling a retry after a memory failure leaves). The engine reports a progress event after every block of audio (`blocks`, over all the passes), not once per pass: a pass on a laptop takes minutes, and with one event per pass the step looked frozen. The group row still names the heads of the current pass.

Weights: no weight goes in the repository. The manifest `src/zapada/runtime/separation_models.json` is the single source of the 7 models (BS-Roformer-SW, BS-RoFormer Karaoke, MDX23C DrumSep, Mega 53, YourMT3, EfficientAT `mn10_as`, 19.7 MB, MIT, and Beat This): file, URL, sha256, size, license and origin. The first time a stage needs a model, the `download-model` step downloads it to the `models` location (`<data>/models/separation` by default, see docs/formats.md, "Locations and configuration"; `ZAPADA_SEPARATOR_MODELS` or `config.toml` replace it and `ZAPADA_MEGA_MODELS` sets only the Mega's), with progress in bytes for the jobs panel. It downloads in 16 MiB chunks over 8 parallel connections to `<file>.part`, with up to 4 attempts per chunk, resumes what was already downloaded if it is cut, verifies the sha256 of the whole file and only then renames it; a file that is already there and is not the official one is never overwritten (`model-hash`). The error codes (`model-missing`, `model-hash`, `model-download`, `model-no-space`) are in `docs/formats.md`.

Origins: the Mega 53 comes from release v1.0.21 of ZFTurbo/Music-Source-Separation-Training (MIT). The karaoke comes first from `becruily/bs-roformer-karaoke` on Hugging Face. For BS-Roformer-SW and MDX23C DrumSep the original repositories of jarredou answer 404: the only public copy is the `model-configs` release of nomadkaraoke/python-audio-separator (MIT repository, weights without a declared license), and the sha256 set in the manifest is that of the files in that release.

Measured (empty cache, a 20 s clip of a tango work, GPU under the lock, real origin): `separate-stems` 23.8 s in total (separation 11.0 s; it downloaded BS-Roformer-SW, 699 MB, in about 13 s); `separate-vocals` 17.1 s (it downloaded the karaoke, 204 MB, in about 3 s; the drums came out silent and DrumSep was not downloaded); `separate-others` 49.5 s (Mega 53, 1369 MB, in about 25 s, plus 24.4 s of inference). All passed the sha256 verification and the engine separated without errors.

Memory: the naive approach reaches 9.5 GB of RAM. Measured on a band work (306 s): a model built on the CPU with the 53 heads in fp32 takes 4536 MB and a pass reaches 8319 MB (the output accumulator of 53 tracks in fp32 and its counter of the same size). The checkpoint is read memory-mapped (`mmap`), the model is built directly on the GPU with only 8 heads and each pass copies its own from the map, and the counter is a single row: model loaded 827 MB, peak of a pass 2595 MB, peak of the whole stage 3190 MB. VRAM: peak of 2602 MB, memory reserved by torch 1338 MB (building the whole model on the GPU needs between 3332 and 3841 MB and 2400 MB reserved). Inference 237.4 s with the 53 heads.

Full chain of a band work through `zapada-studio`, with the GPU lock (a band work, 306 s of audio, a copy; time inside the lock and RAM peak of each stage): `separate-stems` 65.1 s (3224 MB), `transcribe-piano-stem` 24.3 s (1939 MB), `score` 10.6 s (1777 MB), `separate-vocals` and `separate-drums` together 165.0 s (2451 MB), `lyrics` 25.5 s (3916 MB), `separate-others` 241.2 s (3191 MB, with the weights already downloaded). Total 531.7 s. Every progress line goes through the app's jobs model without errors, each step has its text and each stage ends at 100 %; the curation comes out with the units Organ, Sax, Trumpet and Winds, and the fold of the guitar gives +1.05 dB.

Measured with the app's queue (60 s of a band work, a copy, band, GPU under the lock, weights already downloaded, 8 GB GPU with 1678 MB already used by other processes): `separate-stems` 20.3 s (GPU peak +2708 MB), `separate-vocals` 27.8 s (+3513 MB), `lyrics` 26.3 s (+3138 MB), `separate-drums` 13.7 s (+2485 MB), `separate-others` 73.9 s (+2769 MB), `transcribe-tracks` 22.1 s for 7 parts (piano and guitar with Transkun on the GPU, one at a time, +1290 MB; lead vocals and bass with SwiftF0, backing vocals and the curated organ with Basic Pitch and the drums by hits, on the CPU, 3 side by side) and `score` 13.1 s. Since the clip lasts 1 minute, these are also the times per minute of audio: about 162 s of separation with the lyrics and 22 s of notes. The loading of each model goes inside its stage's time, because each stage loads its model once and releases it at the end; the GPU was at 96 to 100 % in every stage except in the CPU parts. The system RAM went up at most 3.9 GB over the startup level (a machine shared with other processes: an approximate figure). The queue started `transcribe-tracks` at 162.1 s, after `separate-others` (162.0 s), the last separation, finished; `transcribe-piano-stem` is not queued in a work of several instruments.

**Steps** (Work panel, `work/steps_section.py`): under "Complete missing steps" the panel lists every versioned step of the pipeline that applies to the open work (`step_versions.report_steps`, in pipeline order; a step the work cannot run is not listed). The rows come under 4 headers, the stages of the work (`STAGE_GROUPS` in `step_labels.py`): Prepare, Separate, Listen and Transcribe. Each row has the step name, a muted line of detail with what it gives the user (`STAGE_DESCRIPTIONS`, for example "The chords of the whole song"), a line with its state and a small button: "Done today at 10:21 with Transkun on GPU" (the engine only when it is a third-party model; the app's own steps say "Done today at 10:21 on CPU"; "on GPU", "on CPU" or "on GPU and CPU" is the processor its engines reported while it ran, kept in the step's record, and nothing is said for a step made before the records kept it) and **Redo**, "Missing" and **Do**, "Outdated: made 14/12/2026 10:21 with Transkun" (made by an older version of the step, or without a version record; the tooltip says what the current version improves), "Outdated: made 14/12/2026 10:21 by an older version of the app" (an output in a file format this version no longer reads, see docs/formats.md, "Format versions") or "Outdated: its input changed after it was made", also with **Redo**. The score is made on demand (it is not part of the import nor of "Complete missing steps"): while it is missing its row says "On demand" and **Do** still makes it. The same goes for a step the person left out on import (the lyrics, or the separation of "other" on the processor, see "Split Other at import"). **Do** on a separation of the vocals, the drums or "other" also brings, in the same progress dialog and only if they still have something to do, the steps that read its tracks (`pipeline.follow_up_stages`: the spectrograms of the tracks and the notes, and after "other" the chords and the sections). A step in the queue shows "In the queue or running" and its button is off until it ends. The buttons queue the step through the job queue like the Jobs panel does (a redo copies what it replaces to `backups/`). The rows wrap their text to fit the sidebar, with no horizontal scroll; the buttons of the Work panel (`ElidedButton`) elide their text instead of widening the panel, and the panel opens at the width its content asks for (`VerticalScrollArea.sizeHint`). `tests/test_layout_fit_e2e.py` checks it in the real window at 1600 x 1000 and 1280 x 645. The versions are described in docs/formats.md, "Step versions".

**Reprocess notice**: opening a work whose steps were made by an older version posts the notice "N step(s) made by an older version" with a **Reprocess** button (steps already in the queue and the score, which is made on demand, are left out). It also counts the steps whose outputs are in a file format this version no longer reads: such a work opens without errors and without any other notice (everything that reads them on open, the mixer, the spectrograms, the audio plan and the exports included, treats them as missing: `read_current_curated_tracks`) and Reprocess writes them again; only a broken file shows its error. The count is a plural text ("2 steps", "1 step"), asked under the `WorkView` context. The button opens a dialog (`work/reprocess_dialog.py`) with the outdated steps under the same 4 headers, a check per step, all checked, and under each its description and, for the steps made by an older version, a line on what the current version does better. The dialog lists the whole closure that leaves the work up to date (`step_versions.plan_reprocess`): the steps made by an older version or in an old format, those whose input changed, the missing ones, and every step downstream of one it redoes (`pipeline.downstream_stages`: through what a step requires and what its output brings in, `FOLLOW_UP_TRIGGERS`), so one click leaves every step done except the score. "Reprocess" queues the checked steps as one task, "Reprocess steps" in the Jobs panel, with the same incremental scheduling as the import: the steps up to the curation run first (`reprocess_first_steps`), and when the curation ends the rest is planned again from what is on disk (`TaskSession.continue_after`), because the curation decides which separations and parts exist; a step the person unchecked stays out of that second plan. "Cancel" does nothing.

**Separation** (Steps of the Work panel): every recording is separated, so the Work panel has no separate button; the separation steps carry their own Do or Redo like every step. The order is the same as the import (`pipeline.SEPARATION_STEPS`): the 4 separations with the lyrics after the vocals, the spectrograms of the separated tracks and the transcription of all the tracks (or of the solo instrument, from the mix); not the score, which is made on demand. The metronome still offers "Separate instruments" when it has no tracks.

Measured on a 229.9 s song (a copy): separation 180.5 s (mix 51.2 s, vocals 99.0 s, drums 24.4 s); VRAM peak 4107 MB over what other processes already used. The costs per step come from "Resources per step" and the queue compares them with the real free VRAM. The separated piano came out at -27.96 dBFS and Transkun got 578 notes against 486 from the mix.

Measured RMS levels (dBFS): vocals -22.1, drums -26.4, bass -22.2, guitar -34.4, other -23.4, lead vocals -22.3, backing vocals -42.7, kick -29.5, snare -34.9, toms -31.9, hi-hat -46.8, ride -61.3, crash -57.6. The silence threshold, -50 dBFS, sits between the real continuous tracks (the lowest, -43) and the cymbals with isolated hits (below -57).

Known limitations:
- A band work with the piano discarded has no piano notes source: `transcribe-piano-stem` stays "n/a" (`piano-discarded`). On import nothing else is queued after the separation.
- The separation uses the GPU (NVIDIA, AMD, Intel or Apple) if there is free VRAM (`separation-low-memory` if there is not); without a GPU, or with the processor set to CPU only, it runs on the CPU (see "Transcription without an NVIDIA GPU").
- An orchestra or a chamber group is read as several parts, each from its own track or unit of "other"; the score of a work from a transcription is a draft (see "Known limits" in AGENTS.md).
- A real SW track more than 30 dB below the mix, or a faint copy of another track below -15 dB, goes to Discarded in Normal; it is recovered from Discarded or by raising the Sensitivity.

## Lyrics of the lead vocals (`lyrics` stage)

As soon as `separate-vocals` finishes (before the drums and the Mega), the `lyrics` stage transcribes the `lead_vocals` track with WhisperX large-v3 (`int8_float16`, GPU) and writes `Transcription/lyrics/lyrics.json` (format in docs/formats.md). It loads each model once per run: first Whisper, which is released from the GPU when it finishes transcribing, and then the language's alignment model. It does not apply (it stays "n/a" with its reason) if the curation discarded the vocals, if there is no lead vocals track or if it is silent. Whisper is the default source and uses no lyrics service or network: `HF_HUB_OFFLINE=1` forces it to use only the models already downloaded, and the engine loads it from the local folder the first start downloaded (`zapada.runtime.whisper_model`, in `<hf_home>`; a development copy downloads it on first use). The network calls are the first use of a language other than the interface one and English, which downloads its alignment model (see below), and the LRCLIB search when you ask for it (see "Lyrics from another source and editing"); after that the stage runs without network.

Whisper detects the language over 8 windows of 30 s spread across the song, adding their probabilities. A single window is not enough: in a band work, the first one (the intro, almost instrumental) gave English with 0.31 and the rest Spanish (between 0.33 and 0.87 each); the vote gives Spanish with confidence 0.577. If `work.json` brings `lyrics_language`, that language is used without detecting. Our own syllabification is for Spanish; the other languages keep each word as a single syllable.

The lyrics are seen in the Karaoke viewer and over the bars of the Voice viewer (see "Stage and viewers"); if they are missing, the karaoke bar says so, and if they cannot be read, a floating notice gives the error (`lyrics-unreadable`).

**Language of the lyrics in the Work panel** (`lyrics_language.py`): a selector with "Detect automatically", then the languages aligned word by word (the table of `zapada.lyrics.align_models`) and at the end the rest of Whisper's 100 languages (`zapada.lyrics.language.WHISPER_LANGUAGES`), marked "(verses only)". The names go in the interface language (table `LANGUAGE_NAMES`, translated in every catalog), each group in alphabetical order with `QCollator`. It appears in every work with a recording (a MIDI or a score has none). Choosing a language saves it in `work.json` (`pipeline.record_lyrics_language`; "Detect automatically" removes the key) and, if the lyrics already exist and were made in another language, the `lyrics` stage shows "Outdated: the lyrics language changed" in the jobs panel, with "Redo". Setting the same language Whisper detected does not make it out of date. Below the selector it says which language the current lyrics were made with ("Current lyrics: Spanish, detected (58 % sure)" or "set by hand") and, if they are out of date, that they have to be redone. Right click goes back to detecting.

### Lyrics from another source and editing

Whisper is the default lyrics source. If the work has lead vocals, the LYRICS section of the Work panel (`work/lyrics_section.py`, a single title) has below the language the source part (`work/lyrics_source.py`), with the current source ("Current lyrics: Whisper", "LRCLIB", pasted text or `.lrc` file, plus a mark if it was corrected by hand) and 5 actions, also in the command palette (Ctrl+K, "Lyrics" group):

- **Search lyrics on LRCLIB...**: opens a dialog with the title and the artist of the work, editable. Only when Search is pressed does a query go to `https://lrclib.net/api/search` with those 2 pieces of data, nothing else. The User-Agent is `Zapada Studio/<version> (https://zapada.studio)`, without data about the user or the work. The results come with those of the duration closest to the work's first and say whether they bring times or only text; the address is changed with `ZAPADA_LRCLIB_URL` (the tests use a fake server).
- **Paste lyrics...** and **Open .lrc file...**: one verse per line; the `[mm:ss.xx]` marks keep their times as a hint of the window where to align (`zapada.lyrics.sources`).
- **Back to Whisper lyrics**: runs the `lyrics` stage again as always.
- **Edit lyrics...**: opens the editor.

Choosing a source leaves the text in `Transcription/lyrics/provided.json` and queues the `lyrics --provided` stage: the text is not transcribed, **it is aligned on this computer** with the language's alignment model against the `lead_vocals` track (which writes `lyrics.json` with its `source`; format in docs/formats.md). If no language is set and there are no lyrics yet, it asks for the language, because the model is the language's. Text without times is aligned as a single segment over the whole vocals; so that the GPU memory does not depend on the duration, the audio goes to the model in 30 s windows (`zapada.lyrics.chunked_alignment`). Without this, a band work (306.5 s) ran out of memory on an 8 GB card.

**Not overwriting what was corrected**: `lyrics.json` carries `is_edited` as soon as something is corrected. The question ("Replace the corrected lyrics?") is in a single place, `TaskCoordinator.start_task`, through which every action that queues steps passes: each `TaskRequest` says in `stages` which steps it redoes from scratch and, if `lyrics` is among them and the lyrics were corrected, it asks before queuing (another source, back to Whisper, the Redo button of the jobs panel, the stage's button, running everything, "Separate instruments"). If the answer is no, nothing is queued and `lyrics.json` stays intact; if it is accepted, a copy stays in the work's backups folder. From the command line, the engine refuses with `lyrics-edited-protected` unless it is passed `--replace-edited` (the app adds it when queuing, already with the user's permission).

**The editor** (`viewers/voice/lyrics_editor.py`, on the model without Qt of `zapada.lyrics.editing`): the list of verses, where a double click on a verse (or the visible **Edit text** button, or F2) opens its text in its own row: Enter keeps it, Escape cancels; the line below the list does the same (Escape there also cancels what was typed). The verse keeps its start and end and its new words are spread inside that span by number of letters (marked `*` until **Realign verse** times them against the voice). The first time a verse's text is changed it keeps what was transcribed, and **Restore transcribed text** (enabled only for such a verse) puts back its text, words and times; joining two such verses keeps both transcriptions, splitting one drops them. Below the list, a strip with the verses as bars. A whole verse, one of its edges or a word is dragged; Undo (button and Ctrl+Z) reverts the changes one by one; "Merge with next" and "Split at cursor" work on the verses; changing the text of a verse marks it with * (`needs_realign`) and **Realign verse** runs `lyrics --realign-verse N`: it puts only that verse back in time, in a window around where it is, without touching the others. Each change is saved at once in `lyrics.json` and the Karaoke and Voice viewers reread it. Reopening the work keeps what was corrected.

**Correcting a line where it is shown** (`viewers/voice/line_editor.py`): on the Karaoke viewer and the karaoke of the Voice viewer, a pencil button appears next to the current line while the pointer is over the canvas, and a double click on any visible line does the same: a small line editor floats over the line (the canvas is drawn on the GPU, so it cannot hold an editor itself). Enter keeps the text, Escape or leaving the field cancels. The corrected line is found again in `lyrics.json` by its words and times (`lyrics.editing.locate_line_words`: a shown line can be part of a verse or several verses joined, which are merged for the correction), saved as one undoable change through the same logic as the dialog, and the viewers and the editor read the file again. The editor holds the text of the line that is drawn (only its words change, so no other drawn line repeats it). The corrected verses keep the `*` mark and are aligned with the voice in the background: 3 s after the last correction (`work/lyrics_realign.py`) one `lyrics --realign-verse N --realign-verse M` job takes every verse still marked, loading the alignment model once (6 to 10 s measured, 3 verses in 6.3 s of engine time); corrections made while that job runs wait for the next one, the mark clears when it ends and the viewers read the file again. The engine reads `lyrics.json` again before writing and skips a verse whose text changed meanwhile, so a correction made during the job is not lost. The **Realign verse** button of the dialog stays for retries (corrections made in the dialog are not aligned by themselves). The bars of the Voice viewer's roll and the lanes of the multitrack view have no inline editing.

Cost of aligning a given text, measured with `zapada-studio lyrics --provided` on a copy of the vocals of a band work (306.5 s, 48 verses, the text of its Whisper lyrics pasted without times, Spanish): 13.8 s in total, 11.3 s of aligning the text, RAM peak 2.28 GB and about 2.1 GB of VRAM more than without the process (peak of the card 4189 MB with 2045 MB from other programs). The median difference of verse start against Whisper's lyrics is 0.012 s; one verse differs by 9.9 s (the doubtful stretch of a band work that already appears below). Aligning 1 verse with `--realign-verse` loads the same model, but over a window of a few seconds.

### Alignment models per language

WhisperX picks the alignment model of each language on its own, and several of those it brings by default cannot be used: torchaudio's VoxPopuli ASR for Spanish, French, German and Italian is CC BY-NC 4.0 (non-commercial; the torchaudio documentation of each `VOXPOPULI_ASR_BASE_10K_*` and the README of facebookresearch/voxpopuli say so); those for Hebrew (`imvladikon/wav2vec2-xls-r-300m-hebrew`), Hindi (`theainerd/Wav2Vec2-large-xlsr-hindi`) and Croatian (`classla/wav2vec2-xls-r-parlaspeech-hr`) declare no license; the Danish one (`saattrupdan/wav2vec2-xls-r-300m-ftspeech`) refers to the conditions of the Danish Parliament, and the Vietnamese one (`nguyenvulebinh/wav2vec2-base-vi-vlsp2020`) is CC BY-NC 4.0.

That is why the stage does not use WhisperX's default models: it passes to `whisperx.load_align_model` the folder of the model chosen in a single table, `src/zapada/lyrics/align_models.py` (40 languages), with the Hugging Face repository, the fixed revision, the license and the sha256 and size of the weights. The licenses are verified in the model card of each repository (`license` metadata of the Hugging Face API). Only Apache 2.0, MIT, CC BY 4.0 and CC0 go in (`ALLOWED_LICENSES`, in the same file; `tests/test_lyrics_align_models.py` guards it). Models used instead of the defaults:

| Language | WhisperX default | Model used | License |
|---|---|---|---|
| Spanish, French, German, Italian | VoxPopuli ASR base 10k (CC BY-NC 4.0) | `jonatasgrosman/wav2vec2-large-xlsr-53-spanish`, `-french`, `-german`, `-italian` | Apache 2.0 |
| English | torchaudio `WAV2VEC2_ASR_BASE_960H` (MIT) | `facebook/wav2vec2-base-960h`, the same model on Hugging Face, to have a single download mechanism | Apache 2.0 |
| Danish | `saattrupdan/wav2vec2-xls-r-300m-ftspeech` (Danish Parliament) | `saattrupdan/wav2vec2-xls-r-300m-cv8-da` (Common Voice 8) | Apache 2.0 |
| Hebrew | `imvladikon/wav2vec2-xls-r-300m-hebrew` (no license) | `imvladikon/wav2vec2-large-xlsr-53-hebrew` | Apache 2.0 |
| Hindi | `theainerd/Wav2Vec2-large-xlsr-hindi` (no license) | `infinitejoy/wav2vec2-large-xls-r-300m-hindi` (Common Voice 7) | Apache 2.0 |
| Vietnamese | `nguyenvulebinh/wav2vec2-base-vi-vlsp2020` (CC BY-NC 4.0) | `anuragshas/wav2vec2-large-xlsr-53-vietnamese` (Common Voice) | Apache 2.0 |
| Ukrainian | `Yehor/wav2vec2-xls-r-300m-uk-with-small-lm` | `Yehor/w2v-xls-r-uk` (the same repository, renamed) | Apache 2.0 |
| Croatian | `classla/wav2vec2-xls-r-parlaspeech-hr` (no license) | none: there is no Croatian wav2vec2 model with a free license (the VoxPopuli ones are CC BY-NC 4.0) | |

The other 30 languages keep WhisperX's model, already verified: Apache 2.0 all except Turkish (`mpoyraz/wav2vec2-xls-r-300m-cv7-turkish`, CC BY 4.0, asks for attribution) and Swedish (`KBLab/wav2vec2-large-voxrex-swedish`, CC0). Galician (`ifrz/wav2vec2-large-xlsr-galician`) has the header of its card malformed: the line `license: apache-2.0` is in the body of the README. Norwegian (`no`, `nn`) uses models of 1 billion parameters (3.9 GB of weights): it needs about 5.3 GB of free GPU memory to align.

A language that is not in the table (for example Croatian, and any that Whisper detects without a free model) comes out by verses: each Whisper segment is cut into verses and its time is spread among them by number of letters; the words stay without a time (`alignment: verse` in `lyrics.json`). The jobs panel says so in the lyrics row ("Done ... · by verse", with the explanation on hover).

Download: the first start downloads the alignment model of the interface language and the English one; the first use of any other language downloads from `https://huggingface.co/<repository>/resolve/<revision>/` the configuration, the vocabulary and the weights to `ZAPADA_ALIGN_MODELS` (by default the `models/align` folder of the app's data, one folder per model and revision), with the step "Download the model (first time only)". The weights are verified by sha256 while they download and again on each run before loading them (`lyrics-align-model-hash` if they do not match; `lyrics-align-model-download` if they could not be downloaded). The fixed revision makes the small files immutable. Spanish: 1.26 GB in 18.1 s; the verification of each run, 0.7 s.

Credits (`credits.py` and `docs/licenses.md`): WhisperX and Whisper large-v3, plus the alignment models of the table, each one with its author and license; the Turkish one requires attribution (CC BY 4.0, author `mpoyraz`). No VoxPopuli model is used.

### Measurements

Measured with `zapada-studio lyrics` (copies of the tracks, `flock` on the GPU; VRAM and RAM: peak of the process according to `nvidia-smi` and `VmHWM`).

| Work | Alignment | Audio | Whisper load | Detection and transcription | Alignment | Total time | VRAM peak | RAM peak |
|---|---|---|---|---|---|---|---|---|
| Band work | jonatasgrosman Spanish (3 runs) | 306.5 s | 9.0 to 9.9 s | 6.7 to 6.8 s | 3.9 to 4.2 s | 23.1 to 24.7 s | 3566 MB (2768 MB when aligning) | 3952 MB |
| Band work with `lyrics_language: hr` | by verses | 306.5 s | 8.9 s | 4.9 s | does not run | 17.5 s | 3596 MB | 3952 MB |

The alignment includes releasing Whisper, verifying the weights (0.7 s) and loading 1.2 GB of weights. The VRAM peak is Whisper's; when aligning, the process reaches 2768 MB, which is why the alignment asks for the weights of its model plus 1600 MB free before loading it. Per minute of audio, without the loading: about 2.1 s in a band work (10.6 s of compute for 5.1 min). The stage needs 3800 MB of free GPU memory at the start (3300 MB in the memory-saving profile) or the peak the queue observed on the machine, whichever is larger (`lyrics-low-memory` if there is not).

On a band work, the Spanish model gives a time to 248 of 248 words (and 534 syllables), 2 runs give the same file, the mean confidence of the words is 0.831 and the text is cut into 48 verses (a pause of 1.0 s starts a new verse). The words whose start is least certain are in a stretch of interjections ("¡Eh!", "¡Oh! ¡Vamos todos! ¿Quién viene?", 130 s to 152 s) that stretches several seconds with a confidence of 0.01 to 0.2.

Short verses without punctuation are joined to a neighbor (pause under 3 s): in a tango work, "Cuando" is joined to "las luces del puerto" (a 1.8 s pause). The verse cuts are a judgement to be checked by ear.

## Transcription per track (on-request stage `transcribe-track`)

`zapada-studio transcribe-track <work> --track <track> --instrument <entry>` transcribes a separated track with the chosen instrument and writes `Transcription/midi/track-<track>.notes.json` plus its entry in `tracks.json` (format and rules in docs/formats.md). It does not run on its own: the Part menu and the notes button of the Tracks panel queue it (`JobQueue.enqueue_track_transcription`), which before starting copies the current notes of that track to `backups/`. It requires the whole separation (the 5 stages of `pipeline.SEPARATION_STAGES`). The notes of all the tracks together are produced by the `transcribe-tracks` stage of the pipeline (see "Instrument separation and solo instrument"). It also writes `track-<track>.mid` with the same notes (the drums on General MIDI channel 10).

- **Entry of the part (`instrument_choice`)**: `tracks.json` saves whether the person chose the entry (`user`, kept when transcribing again) or it is the automatic suggestion (`suggested`, the Part menu uses the current suggestion, for example the curation's). A part that was not transcribed yet takes the current suggestion (`parts.resolve_instrument`).
- **Pitched instruments**: the engine of the entry's family, from a single table (`track_notes.ENGINE_BY_FAMILY`, chosen with the measurement of "Transcription quality per family"; detail in docs/formats.md). Notes outside the entry's range are discarded; monophonic instruments are left with a single voice and the voices add the continuous pitch curve. `tracks.json` saves the engine and its version (`engine`, `engine_version`).
  - **Violin and viola** (`yourmt3`): YourMT3 YPTF.MoE+Multi (noPS, Apache-2.0), in the single environment, on the GPU (queue slot, `ENGINE_RESOURCES`) or on the CPU if there is none. Its weights (561 MB) are downloaded at the first start. Detail, measurement and limits in "YourMT3 on the bowed strings".
  - **Voice, bass, brass, cello, double bass and saxes**: SwiftF0 0.3.0 (MIT) plus its segmentation into notes (`segment_notes`), with its 135 KB ONNX model that comes in the wheel (`model.onnx`, sha256 verified), on onnxruntime on the CPU, in a subprocess of the app's environment (`engines/pitch`, `swift_f0_notes.py`). It looks for the pitch only within the entry's range, with half a semitone of margin: that way it does not jump to an octave the instrument does not have. The track is read in 30 s windows with SwiftF0's streaming (it gives the same as passing it whole, checked frame by frame) to report the progress. The intensity of each note comes from its strongest frame against the strongest note of the track (40 dB range) and the voice curve is the pitch of each 16 ms frame with confidence from 0.5 (`zapada.transcription.pitch_tracking`). Notes come in from confidence 0.3 (`NOTE_VOICING_THRESHOLD`): before segmenting, the confidence is shifted so that 0.3 lands where SwiftF0 decides (0.5), because on a soft separated track the pitch comes out right with low confidence (see "Note coverage"). Before the model, the track is brought to a peak of -1 dBFS (`pitch_tracking.normalize_peak`): SwiftF0's confidence goes down with the input level and a separated track arrives low (see "Winds and violin of a funk work").
  - **Guitar** (`guitar`, `guitar-7-string`, `guitar-12-string`, the `guitar` track of the separation or a curated unit with those entries): Basic Pitch plus the presence threshold, on the CPU. Transkun, which wins on the clean guitar of Guitar-TECHS, is a piano model and is not used: on the separated, distorted guitar of a rock work it covered 6.2 s of the 129.9 s in which it plays (see "Presence threshold"). The viewer computes the string and fret of each note.
  - **Woodwinds, harmonica and the rest** (plucked strings that are not guitar, keyboards, pitched percussion, choir, generic): Basic Pitch 0.4.0 with its ONNX model (`nmp.onnx`, sha256 verified) on onnxruntime on the CPU, in a subprocess of the app's environment (`engines/pitch`, without TensorFlow). In the woodwinds SwiftF0 puts the flute an octave lower, so they stay with Basic Pitch, except the saxes (`track_notes.ENGINE_BY_INSTRUMENT`), where SwiftF0 wins. The notes come from 2 passes over the same model output (`zapada.transcription.basic_pitch_notes`): the usual one, and the attacks one, which follows each note with an attack down to probability 0.15 (see "Note coverage of Basic Pitch").

  Table of engines per family (`track_notes.ENGINE_BY_FAMILY`, the only place of the rule, with the entries that do not follow their family in `ENGINE_BY_INSTRUMENT`; what is not in the table goes with Basic Pitch):

  | Transcription family | Entries | Engine | Why |
  |---|---|---|---|
  | `bowed` (`ENGINE_BY_FAMILY`) | violin, viola | YourMT3 | note F1 of 0.888 against 0.833 on URMP; only the single lines, the sections stay with Basic Pitch |
  | `bowed`, cello and double bass (`ENGINE_BY_INSTRUMENT`) | cello, double bass | SwiftF0 | double bass: YourMT3 gives 0.669 against 0.852; cello: 0.761 against 0.732 on URMP, but on the soft cello of a funk work it covers 0.10 of what sounds (0.24 with the peak at -1 dBFS) against more than 0.8 for SwiftF0 |
  | `voice` (monophonic), `bass`, `brass` | solo voices, basses, brass | SwiftF0 | it wins in the measurement per family (bass 0.816 against 0.693, voice 0.722 against 0.517); notes from confidence 0.3 |
| `woodwind`, only the saxes (`ENGINE_BY_INSTRUMENT`) | soprano, alto, tenor and baritone sax | SwiftF0 | on URMP, note F1 of 0.895 against 0.772 for Basic Pitch |
  | `guitar` | `guitar`, `guitar-7-string`, `guitar-12-string` | Basic Pitch plus the threshold | Transkun does not see the separated, distorted guitar (a rock work: 6.2 s of 129.9 s; Basic Pitch, 118.4 s) |
  | `fretted` (the rest) | ukulele, mandolin, banjo, charango, cuatro, cavaquinho, bouzouki | Basic Pitch | they never went to Transkun |
  | `keyboard`, pitched `percussion`, `woodwind`, `harmonica`, `generic`, choir | piano and keyboards of a separated track, harp, mallets, woodwinds | Basic Pitch | the piano uses Transkun only in its own stage (`piano-stem`), on the `piano` track |

  No entry goes with Transkun in `transcribe-track` (`test_no_sheet_with_pitch_goes_to_the_piano_model` proves it). `engine_command` and the queue's GPU slot (`ENGINE_RESOURCES`) can run it, for the test bench.
- **Drums**: our own hit detector (librosa, without models) on the 6 DrumSep tracks, with the intensity of each hit and General MIDI notes. It separates the open hi-hat from the closed one (if the band from 5 kHz falls less than 10 dB in 150 ms, it keeps sounding: open) and spreads the toms by the fundamental of each hit (the lowest peak within 10 dB of the strongest; the toms are the peaks of the histogram of those fundamentals, and one with less than 15 % of the hits is added to its neighbor).

Measured with `zapada-studio transcribe-track` on a copy of a band work (306.5 s), all on the CPU (VRAM 0), with the machine shared (load 3), with Basic Pitch on every pitched track (the engine of each family is in "Real use" in "Transcription quality per family"):

| Track | Entry | Total time | RAM peak | Notes | Out of range |
|---|---|---|---|---|---|
| bass | bass-4-string | 6.4 s | 659 MB | 1037 | 0 |
| guitar | guitar | 6.4 s | 660 MB | 645 | 135 |
| lead_vocals | tenor | 6.3 s | 659 MB | 653 | 53 |
| drums | drum-kit | 17.0 s | 1.18 GB | 3057 | 0 |

On the pitched tracks, about 0.5 s is the reading, between 1.1 and 1.4 s the inference and 1.4 s building the notes; the rest is starting the 2 processes. In total, about 1.2 s per minute of audio. The drums go almost entirely into reading the 6 tracks and looking for the hits of each one.

Drums in a band work, hits per piece: kick 514, snare 767, hi-hat 1163 (899 closed and 264 open), ride 141, toms 472 (75 low, 263 mid and 134 high), crash 0 (its track is at -59 dBFS and only brings the echo of the others; a track whose 90th percentile of level does not reach -40 dBFS gives no hits). The fundamentals of the toms of a band work gather near 61, 192, 255 and 413 Hz; the 255 Hz group (65 hits, 14 %) stays with the 192 one because there are 3 tom notes. The hits under 80 Hz do not fall together with the kick (1 of 54), so they are a floor tom and not echo. In the hi-hat of a band work the decay does not split into 2 clear groups as in the reference (it goes from -5 to 40 dB almost evenly): the 264 open ones are unconfirmed by ear. At 90.7 BPM, the share of hits that falls on the sixteenth-note grid is 0.99 on the kick, 0.94 on the snare, 0.96 on the hi-hat and 0.88 on the ride. The drums take 11.1 s with a peak of 1.18 GB (the open hi-hat and tom rules add less than 1 s).

Against a reference with known hits (`scripts/measure-drum-hits.py`: 32 bars at 112 BPM with 420 hits, 6 of them open hi-hat and fills of 3 toms, rendered piece by piece with FluidSynth, each piece on its track with echo of the others, 30 ms tolerance). FluidR3_GM has 3 different toms; the Black Pearl, Red Zeppelin and Blonde Bop kits have 4 pieces and use the same drum for 45 and 47, so there the right answer is 2 toms (45 and 50):

| Bank | Echo between pieces | F1 | Toms with the right note | Open or closed hi-hat right |
|---|---|---|---|---|
| FluidR3_GM | -30 dB | 0.980 | 62 of 64 | 168 of 168 |
| FluidR3_GM | -24 dB | 0.949 | 62 of 64 | 168 of 168 |
| FluidR3_GM | -18 dB | 0.871 | 62 of 64 | 164 of 168 |
| Black Pearl | -30 to -18 dB | 0.919 to 0.876 | 64 of 64 | 168 of 168 |
| Bank work with echo | -30 and -24 dB | 0.892 and 0.886 | 64 of 64 | 168 of 168 |
| Bank work with echo | -18 dB | 0.807 | 23 of 64 | 168 of 168 |
| Blonde Bop | -30 to -18 dB | 0.920 to 0.797 | 64 of 64, 62 of 62 and 59 of 62 | 168 of 168 |

A test bank with -18 dB of echo fails because the tom hits that fall with the kick take its fundamental (the kick's echo passes the 10 dB cut) and form a third group.

The intensity follows the reference's (correlation 0.98 on kick, snare and hi-hat).

Bass against the harmony (without listening): of the 63 bass notes that sound together with the separated piano (Transkun), 52 % fall on a pitch class of the piano's chord (at random it would be 14 %) and 41 % on the lowest note of the piano. Against the transcribed guitar, 329 comparable notes, 42 % in its chord (at random 14 %). The quality of the 4 tracks is unconfirmed by ear.

Known limitations: the open hi-hat and the 3 toms of a band work are unconfirmed by ear; with a lot of kick echo (-18 dB) one of the 4 kits confuses the toms; there are 3 tom notes even if the kit has 4; the guitar loses 135 notes outside the entry's range (harmonics or echo of other tracks, unconfirmed).

## Presence threshold

The note engines find notes where the separated track does not sound: Basic Pitch normalizes each window, so on an almost silent track it reads the noise and the separation artifacts as notes, and the karaoke model leaves a ghost of the lead vocals in the backing vocals. In a rock work 321 of the 443 notes of the backing vocals were below -50 dBFS. `zapada.transcription.note_presence` cuts this in the `check-presence` step of `transcribe-track`, for every pitched track (curated units of Other and retranscriptions included), with 3 tests and all the numbers in that module (rules in docs/formats.md, "Notes per track"). It scores instead of discarding: these cuts are sensitivity 0 and the person can move them in the viewer (see "Sensitivity and engine of a part"):

1. **Active stretches with a local threshold**: the highest of -60 dBFS, the local floor (10th percentile over 10 s) plus 10 dB without going past the local peak (8 s) minus 25 dB, and the local peak minus 35 dB; hysteresis of 6 dB, the mix within 30 dB, gaps of 0.25 s closed, minimum stretch of 0.12 s (voices, bowed strings, winds) or 0.08 s.
2. **Bleed in the harmonic bands** of the note: the backing vocals against the lead vocals (15 dB) and each curated unit against Other (20 dB).
3. **Noise per note**: its bands stand out 3 dB from the neighboring bins, the spectral flatness stays below -3 dB and the pitch stands out in 40 % of its frames.

Why those numbers, measured on the notes of 2 works without the threshold (a rock work, 4:31, and a band work, 5:06), taking as real notes those of the clean tracks (lead vocals, bass, piano, trumpet, guitar):

- The absolute floor of -60 dBFS does almost all the work in these 2 works: it leaves 24 of 1729 notes below -50 dBFS in the dirty tracks. The term of the local floor capped at the peak minus 6 dB lost 109 real notes (77 above -40 dBFS): on a track that plays nonstop the 10th percentile is already music. With a 25 dB cap it loses 26 (3 above -40); with 20 dB, 29. The floor margin (6 to 15 dB) and the peak range (30 to 40 dB) change nothing in these works; they stay for the track with a high noise floor (the noise at -50 dBFS with the track at -15, a synthetic test).
- Backing vocals against the voice: the real notes of the backing vocals sit between -1.5 and -13 dB from the voice; the echo, between -16 and -26 dB. Cut at 15 dB.
- Curated units against Other: the parent contains the unit, so the ratio never goes above 0 dB. With 15 dB, 150 notes of Keys of a rock work went away (97 above -40 dBFS) and 28 of the 124 of the viola; with 20 dB (the unit has 1 % of the parent's energy in those bands) 70 and 6 go away. With 25 dB, 20 and 0.
- Flatness: with -6 dB, 5 notes of the voice and 8 of the guitar of a rock work fell, and 10 and 10 in a band work (the voice and the distorted guitar have a wide spectrum); with -3 dB, none. White noise gives close to 0 dB.
- The engine's confidence does not enter: Basic Pitch's notes in silence have more confidence (median intensity of 56 to 73) than the lowest 10 % of the real ones (43 to 65).

Per track, without and with the threshold (`zapada-studio transcribe-tracks <copy> --redo`; "in silence" are the notes whose level in their stretch is below -50 dBFS, measured apart from the threshold; discarded for silence, bleed and noise):

| A rock work | Engine | Without the threshold | In silence | With it | In silence | Discarded s/b/n |
|---|---|---|---|---|---|---|
| lead_vocals | SwiftF0 | 380 | 0 | 379 | 0 | 0/0/1 |
| backing_vocals | Basic Pitch | 443 | 321 | 96 | 0 | 325/21/1 |
| bass | SwiftF0 | 273 | 1 | 272 | 1 | 0/0/1 |
| other/strings | Basic Pitch | 1215 | 401 | 802 | 1 | 404/0/9 |
| other/cello | SwiftF0 | 55 | 0 | 54 | 0 | 0/1/0 |
| other/violin | SwiftF0 | 123 | 21 | 103 | 6 | 15/5/0 |
| other/viola | SwiftF0 | 124 | 5 | 114 | 2 | 4/6/0 |
| other/ukulele | Basic Pitch | 698 | 283 | 358 | 0 | 284/54/2 |
| other/keys | Basic Pitch | 1393 | 145 | 1170 | 3 | 149/70/4 |
| other/organ | Basic Pitch | 1064 | 41 | 981 | 0 | 42/41/0 |
| other/synth | Basic Pitch | 2241 | 176 | 2039 | 0 | 175/26/1 |

| Band work | Engine | Without the threshold | In silence | With it | In silence | Discarded s/b/n |
|---|---|---|---|---|---|---|
| bass | SwiftF0 | 795 | 0 | 795 | 0 | 0/0/0 |
| lead_vocals | SwiftF0 | 453 | 1 | 449 | 0 | 1/0/3 |
| backing_vocals | Basic Pitch | 767 | 123 | 643 | 1 | 124/0/0 |
| other/wind | Basic Pitch | 839 | 75 | 763 | 0 | 76/0/0 |
| other/trumpet | SwiftF0 | 338 | 2 | 332 | 1 | 6/0/0 |
| other/saxophone | Basic Pitch | 396 | 24 | 354 | 0 | 42/1/0 |
| other/organ | Basic Pitch | 546 | 114 | 329 | 0 | 179/5/33 |

The piano of the piano stage (`piano-stem`, Transkun) does not go through the threshold: in a rock work it has 0 notes in silence and in a band work 11 outside the active stretches, all above -46 dBFS. It costs about 2 s per track (reading the audio at 22.05 kHz and its spectrum, about 100 MB for every 5 minutes).

**Electric guitar**: in a rock work it sounds for 128.6 s (frames within 20 dB of its peak) and Transkun gets 90 notes from it covering 6.3 s; the threshold does not change that (81 notes, 6.3 s), because the problem is the engine: Transkun is a piano model and does not see the distorted guitar (normalizing the input does not help). Basic Pitch on the same track gives 559 notes, 484 inside the active stretches, covering 118.5 s. In a band work, with a cleaner guitar, Transkun covers 41.8 s of 97.1 s.

The guitar goes with Basic Pitch plus the threshold, compared here with Transkun (`zapada-studio transcribe-track <copy> --track guitar --instrument guitar`; "sounds" are 50 ms frames within 20 dB of the track's 99th percentile):

| Guitar | Engine | Notes | Where it sounds | Covers | Out of range | Discarded s/b/n | Time |
|---|---|---|---|---|---|---|---|
| Rock work, Transkun | Transkun | 81 | 64 | 6.2 s of 129.9 s | 15 | 5/0/4 | 21.4 s |
| Rock work, Basic Pitch | Basic Pitch | 511 | 472 | 118.4 s of 129.9 s | 64 | 36/0/12 | 5.6 s |
| Band work, Transkun | Transkun | 323 | 289 | 42.0 s of 102.4 s | 18 | 3/0/6 | 22.6 s |
| Band work, Basic Pitch | Basic Pitch | 614 | 603 | 86.0 s of 102.4 s | 135 | 30/0/1 | 6.5 s |

Basic Pitch runs on the CPU, so it does not wait for the queue's GPU slot, and it takes a quarter of the time. What is paid: on the clean guitar of Guitar-TECHS Basic Pitch adds harmonics in the chords (precision 0.52 against 0.83 for Transkun, see below); the threshold removes the notes without harmonics of their own but not a harmonic that really sounds. The quality by ear is unconfirmed. No automated test of that coverage on real audio.

## Sensitivity and engine of a part

The presence threshold does not discard: it scores each note (docs/formats.md, "Candidates per engine") and the person chooses in the part's viewer how many are shown and with which engine. Its purpose is to remove ghost notes without transcribing again and to try another engine.

How it works:

- **The consumers do not change.** `track-<track>.notes.json` and its `.mid` are the notes of the track that the viewer, the exported MIDI, the score, the multitrack and the statistics read. Next to them, one `track-<track>.<engine>.candidates.json` per transcribed engine. Changing the sensitivity or the engine rewrites the active one from the candidates, without models (`note_choices.apply_note_choice`, 60 ms on the synth of a rock work), and the app rereads as when a transcription finishes.
- **A single slider, from -10 to 10.** Each test of the threshold (active stretches, bleed, noise) gives the highest strictness level at which the note passes; the note is shown with sensitivity `s` if its 3 levels reach `-s`. Each level moves its test a fixed step (1.5 dB the stretches, 1 dB the bleed, 0.5 dB the ratio with the neighbors and the flatness, 4 points the stable frames). Sensitivity 0 is the presence threshold cut: retranscribing the copy of a rock work gives the same notes, byte for byte, in the 13 tracks, and `tests/test_note_choices.py` requires it against the plain threshold filter.
- **The entry's range and a single voice go afterwards.** Notes outside the entry's range are not even saved as candidates (they do not come back with any sensitivity); in the monophonic ones, `reduce_to_one_voice` runs on what the slider leaves.
- **Engines.** When transcribing, the recommended one goes (`track_notes.transcription_engine`). In the Engine combo: SwiftF0 only in the monophonic entries, YourMT3 only in the bowed strings (with its name, `ENGINE_NAMES`), Basic Pitch and Transkun in all the pitched ones, the recommended one marked "(recommended)" and those still to transcribe "(transcribe)". The drums have no controls. Choosing one not yet transcribed queues `transcribe-track --engine <engine>` (with its progress and its cancellation in the jobs panel, Transkun in the GPU slot) and saves its candidates separately, with a backup of those of the same engine; choosing one already transcribed is instant. No transcription is deleted. Choosing another entry in the Part menu starts again (the candidates of another entry do not serve).
- **The piano of the piano stage (`piano-stem`, Transkun) stays out of both things.** It has its own runner, it does not go through the threshold (see above: 0 notes in silence in a rock work) and its file is a source of the work with hands and pedal, not a part of `tracks.json`. Bringing it in would require scoring a file that is not filtered: it does not fit without forcing the model.
- **Parts that cannot be adjusted.** An entry of `tracks.json` without the candidates of its engine and instrument keeps working. The slider and the combo appear disabled with the "Transcribe again" button, which queues the transcription of the track.
- **Where they go.** In the bar of each viewer (except the karaoke), after the other options, without moving them: with little width they move first to the More menu (the guitar, with its 4 combos, shows them there at 1600 px). A 1-line tooltip on each one. Right click: the sensitivity goes back to 0 and the engine to the recommended one. In the palette: "Part notes: more sensitive (more notes)", "Part notes: stricter (fewer notes)", "Part notes: default sensitivity" and "Part notes: choose the engine".
- **Live.** While dragging, the viewer shows the notes of that value without touching the disk: the in-memory index of the part is replaced and the layers are rebuilt, with the intermediate values gathered every 30 ms. On release it is written. On the synth of a rock work (1857 notes with sensitivity 0) each step costs 35 to 43 ms measured in the app (choosing the notes 1.8 ms, splitting the hands about 25 ms, the rest building the layers), so the viewer follows the slider about 15 times per second without freezing the interface.

Notes per sensitivity on the copy of a rock work, with the recommended engine:

| Track | -10 | -5 | -2 | 0 | 2 | 5 | 10 |
|---|---|---|---|---|---|---|---|
| backing_vocals | 93 | 109 | 113 | 114 | 117 | 122 | 154 |
| bass | 268 | 287 | 291 | 292 | 293 | 298 | 299 |
| guitar | 268 | 451 | 503 | 513 | 529 | 535 | 546 |
| lead_vocals | 330 | 405 | 424 | 429 | 435 | 437 | 439 |
| other/cello | 113 | 132 | 139 | 143 | 143 | 144 | 144 |
| other/keys | 532 | 900 | 1028 | 1063 | 1090 | 1117 | 1143 |
| other/organ | 470 | 741 | 850 | 885 | 898 | 906 | 921 |
| other/strings | 569 | 734 | 780 | 795 | 805 | 820 | 845 |
| other/synth | 1439 | 1781 | 1844 | 1857 | 1858 | 1865 | 1881 |
| other/ukulele | 219 | 355 | 396 | 409 | 422 | 443 | 490 |
| other/viola | 59 | 108 | 162 | 184 | 190 | 200 | 206 |
| other/violin | 61 | 100 | 119 | 130 | 145 | 155 | 167 |

Retranscribing each track while saving its candidates took from 7.3 s for the bass to 12.9 s for the synth, on the CPU.

## Note coverage (SwiftF0 with low confidence)

The cello of a rock work (curated unit `other/cello`, about -38 dBFS) sounds for 84.1 s and its notes covered 40.7 s. Measured on copies of a rock work and a band work: "active" are the stretches of the presence threshold (`note_presence.find_active_frames`, the same yardstick as the threshold), "covers" is the active time with a note on top and "energy" is the share of the track's energy (60 Hz to 5 kHz, active frames) that falls in the harmonic bands of the notes that sound.

**Cause, measured**: the cello is silent from 35 to 130 s (from -90 to -107 dB; that gap is right). From 20 to 35 s it plays a single-voice arpeggio (A3, B3, C#4, E4, F#4, G#4, notes of 0.27 s): SwiftF0 follows the exact pitch frame by frame, but with a confidence of 0.3 to 0.65 (median 0.4), and its segmentation (`segment_notes`) treats every frame below 0.5 as unvoiced. 4 notes remained from 20 to 35 s (covers 0.05, energy 0.08). It is not polyphony (Basic Pitch sees less than 1 note at a time there) nor the minimum note time: lowering `pitch_hold_ms` from 80 to 20 ms gives 3.7 s covered, and at 0 it splits the part into 284 pieces. Basic Pitch covers 0.85 of the cello, but with energy 0.69 (SwiftF0, 0.80 or more): it adds notes that do not belong to the instrument.

**Rule**: a threshold of its own for the notes, `pitch_tracking.NOTE_VOICING_THRESHOLD = 0.3`, in the only place where SwiftF0 turns into notes (`swift_f0_notes.find_events`): the logit of the threshold is subtracted from the confidence of each frame, so 0.3 lands at 0.5 and SwiftF0's segmentation (which weights each frame with that logit) stays the same. The pitch curve of the voices stays at 0.5. 0.5, 0.4, 0.35, 0.3 and 0.25 were compared on the 8 SwiftF0 tracks of the 2 works: 0.3 raises the coverage and the energy in all of them, the voice and the bass included, with few extra discards by the presence threshold, and 0.25 adds almost nothing.

| Track | Notes at 0.5 | Notes at 0.3 | Active | Covers at 0.5 | Covers at 0.3 | Energy at 0.5 | Energy at 0.3 | Discarded s/b/n at 0.3 |
|---|---|---|---|---|---|---|---|---|
| Rock work `other/cello` | 54 | 143 | 84.1 s | 40.7 s (0.48) | 60.7 s (0.72) | 0.80 | 0.87 | 3/1/0 |
| Rock work `other/violin` | 103 | 130 | 87.7 s | 68.0 s (0.78) | 77.8 s (0.89) | 0.86 | 0.90 | 37/7/0 |
| Rock work `other/viola` | 114 | 184 | 100.5 s | 54.4 s (0.54) | 74.7 s (0.74) | 0.85 | 0.91 | 7/16/0 |
| Rock work `lead_vocals` | 379 | 429 | 203.8 s | 147.2 s (0.72) | 169.3 s (0.83) | 0.69 | 0.73 | 0/0/10 |
| Rock work `bass` | 272 | 292 | 189.3 s | 145.0 s (0.77) | 155.1 s (0.82) | 0.81 | 0.84 | 1/0/6 |
| Band work `lead_vocals` | 449 | 470 | 188.9 s | 134.0 s (0.71) | 143.1 s (0.76) | 0.71 | 0.72 | 3/0/5 |
| Band work `bass` | 795 | 783 | 274.6 s | 163.8 s (0.60) | 172.9 s (0.63) | 0.70 | 0.72 | 0/0/1 |
| Band work `other/trumpet` | 332 | 333 | 82.6 s | 68.0 s (0.82) | 69.9 s (0.85) | 0.89 | 0.89 | 10/0/0 |

In the cello's arpeggio (20 to 35 s) the coverage goes from 0.05 to more than 0.4 (measured on real audio, without an automated test); from 136 to 150 s it already covered 0.80. The Basic Pitch tracks do not change with this: in a rock work `backing_vocals` covered 0.44 and `other/ukulele` 0.56, and in a band work `other/organ` 0.23. Their cause and their fix are in "Note coverage of Basic Pitch".

On the annotated sets (clean recordings, `scripts/bench-transcription.py`, the same code with 0.5 and with 0.3), note F1 per family: bass from 0.784 to 0.816, voice from 0.723 to 0.722, brass from 0.947 to 0.953 and bowed strings from 0.856 to 0.845 (viola from 0.873 to 0.851, violin from 0.885 to 0.876, cello from 0.743 to 0.740, double bass from 0.853 to 0.859). With 0.4: bass 0.797, voice 0.728, brass 0.950 and strings 0.850; with 0.35: 0.810, 0.722, 0.953 and 0.847. On the clean strings, with 0.3 some weak frames between slurred notes join 2 notes into one (the annotation's coverage goes down from 0.805 to 0.796): that is the price of not losing the separated, soft strings of a real work.

## Note coverage of Basic Pitch

With a single pass, 3 Basic Pitch tracks cover little of what sounds: the organ of a band work (`other/organ`, 0.23 of the active time), the backing vocals of a rock work (`backing_vocals`, 0.44) and its ukulele (`other/ukulele`, 0.56). Measured on copies of the 2 works with the same yardstick as "Note coverage (SwiftF0 with low confidence)" (active, covers and energy), plus the notes "in silence" (level of the track in the note's stretch below -50 dBFS, the measure of "Presence threshold"), which must not go up.

**Causes, measured with a single pass**:

- **Organ of a band work**: it plays offbeat stabs of about 0.1 s. Basic Pitch sees the attack (note onset above 0.5), but the note probability of each sound of the chord stays between 0.2 and 0.43, and with the frame threshold of 0.3 the note is cut before it lasts 80 ms (the minimum length) and is lost. Lowering the frame threshold in the pass with melody builds notes in silence (with 0.2, 7 notes below -50 dBFS), and lowering it to 0.1 without melody fills the gaps between stabs. Besides, 55 % of the organ's active time is those gaps, which the presence threshold joins (it closes those up to 0.25 s): that is why the coverage cannot reach 1. In the strong frames (within 20 dB of the track's 99th percentile) it goes from 0.45 to 0.80.
- **Backing vocals of a rock work**: 17.9 s of the 34.6 s active are the echo of the lead vocals in the backing vocals track (the same pitches, 16 to 29 dB lower); the presence threshold discards them well as bleed. Without that echo, Basic Pitch covers 0.81 and misses the tails of the sung notes, for the same cause as the organ. SwiftF0 does not serve: the choir is polyphonic and without the echo it covers 0.86 with energy 0.73 in a rock work and 0.77 with 0.51 in a band work, worse than Basic Pitch.
- **Ukulele of a rock work**: besides the above, 117 notes that sound fell below the entry's range (C4), mostly A3, B3 and G3. They are not wrong octaves: their fundamental is stronger than their octave (median 4.6 dB) and only 53 of the 117 have the octave on top. They are played in the Linear tuning of the same entry (G3, C4, E4, A4), which the range did not cover.

Adjusting the thresholds per family does not serve: the organ and the synth of a rock work (also keyboards) have notes in silence again with 0.2 or 0.25 with melody, and lose coverage without it.

**Rule**: Basic Pitch builds the notes in 2 passes over the same model output (`zapada.transcription.basic_pitch_notes`, `NOTE_PASSES`, the only place of the rule; `engines/pitch/transcribe_pitch.find_events` uses it): the usual one (frame 0.3 with melody) and the attacks one (`ATTACK_FRAME_THRESHOLD = 0.15` without melody: it only follows further down the notes that an attack opened). From the attacks pass, the notes that the first one does not have and that fall a harmonic above (octave, 12th, 2 octaves, 17th or 19th, `OVERTONE_SEMITONES`) another stronger note sounding at the same time do not go in: on the clean guitar the attack lights up the harmonics and with 0.15 they came to last 80 ms. Then the events of the same pitch that overlap are joined into one (`merge_note_passes`, `join_overlapping_events`). It serves all the Basic Pitch families, so there are no parameters per family. The ukulele lowers its `range_low` from C4 to G3, the lowest string of its Linear tuning. On the 12 tracks, the frame at 0.25, 0.2, 0.15 and 0.1 with and without melody, the attacks pass alone and the union were compared: the union with 0.15 is the only one that raises the coverage and the energy in all of them without adding notes in silence. For the harmonics, a minimum intensity (0.25 to 0.4) for the notes that only the attacks pass builds was rejected: it keeps the guitar's precision, but the organ of a band work goes down from 0.57 to 0.42 or less of coverage. The harmonics rule leaves the organ at 0.56.

With `zapada-studio transcribe-track` on the copies, on the 12 Basic Pitch tracks of the 2 works (1 pass against the 2 passes; discarded: silence, bleed and noise):

| Track | Notes, 1 pass | Notes, 2 passes | Active | Covers, 1 pass | Covers, 2 passes | Energy, 1 pass | Energy, 2 passes | In silence, 1 pass | In silence, 2 passes | Discarded s/b/n, 2 passes |
|---|---|---|---|---|---|---|---|---|---|---|
| Rock work `backing_vocals` | 96 | 114 | 34.6 s | 15.1 s (0.44) | 18.2 s (0.52) | 0.71 | 0.80 | 0 | 0 | 408/24/3 |
| Rock work `other/ukulele` | 358 | 409 | 86.7 s | 48.2 s (0.56) | 63.3 s (0.73) | 0.58 | 0.71 | 0 | 0 | 338/67/7 |
| Rock work `other/strings` | 802 | 795 | 128.2 s | 121.9 s (0.95) | 126.4 s (0.99) | 0.92 | 0.94 | 1 | 1 | 398/0/17 |
| Rock work `other/keys` | 1170 | 1063 | 209.6 s | 206.0 s (0.98) | 207.0 s (0.99) | 0.95 | 0.96 | 3 | 3 | 145/67/4 |
| Rock work `guitar` | 511 | 503 | 141.6 s | 126.4 s (0.89) | 134.9 s (0.95) | 0.45 | 0.52 | 31 | 24 | 32/0/13 |
| Rock work `other/organ` | 981 | 885 | 212.8 s | 208.3 s (0.98) | 209.6 s (0.98) | 0.95 | 0.96 | 0 | 0 | 43/35/2 |
| Rock work `other/synth` | 2039 | 1857 | 196.4 s | 195.9 s (1.00) | 196.4 s (1.00) | 0.95 | 0.97 | 0 | 0 | 173/19/1 |
| Band work `other/organ` | 329 | 735 | 130.5 s | 29.9 s (0.23) | 72.9 s (0.56) | 0.27 | 0.51 | 0 | 0 | 283/13/183 |
| Band work `guitar` | 614 | 696 | 109.1 s | 90.9 s (0.83) | 99.5 s (0.91) | 0.73 | 0.78 | 7 | 6 | 77/0/5 |
| Band work `backing_vocals` | 643 | 764 | 126.4 s | 99.8 s (0.79) | 113.7 s (0.90) | 0.78 | 0.84 | 1 | 1 | 138/0/7 |
| Band work `other/wind` | 763 | 784 | 90.3 s | 83.8 s (0.93) | 87.7 s (0.97) | 0.84 | 0.88 | 0 | 0 | 108/0/0 |
| Band work `other/saxophone` | 354 | 358 | 78.9 s | 70.9 s (0.90) | 74.9 s (0.95) | 0.77 | 0.78 | 0 | 0 | 46/1/0 |

No note falls outside the active stretches with either approach. Where the notes go down (keys, organ and synth of a rock work) it is because of the union: 2 overlapping events of the same note become 1. The backing vocals of a rock work without the echo of the lead vocals cover 0.93 (0.81 with 1 pass). The harmonics rule lowers the ukulele's energy from 0.78 (the union without it) to 0.71 without changing its coverage. The ukulele covers 0.92 of its strong frames; 127 notes remain out of range. That coverage was measured on real audio, without an automated test.

What is paid: on the organ of a band work the notes cover 40 % of the weak frames (active and more than 20 dB below the 99th percentile) inside their active stretches (7 % with 1 pass), because the attacks pass stretches some notes over the tail of the stab. The quality by ear is unconfirmed. The curation calls that unit "Ukulele (doubtful)", and the ukulele viewer uses the re-entrant tuning by default (G4 on top): with the notes from G3 to B3 it shifts the octave (+1) and says so.

On the annotated sets (`scripts/bench-transcription.py --engine basic-pitch` on URMP, vocadito and Guitar-TECHS), note F1 per family: guitar 0.629 (precision 0.525), woodwinds 0.842, bowed strings 0.824, brass 0.874 and voice 0.508. Without the harmonics rule the guitar goes down to 0.543 (the scales with microphone from 0.850 to 0.699), which is why it is there.

## Winds and violin of a funk work

Case: in a copy of a funk work, a generic polyphonic engine on the Winds and the violin gives notes that do not match what sounds: by ear one note at a time is heard in the winds and the viewer shows many more, and the Sensitivity barely changes anything. Measured without listening against the heads (`Transcription/stems/heads/other/*.flac`): "hit rate" is the share of each note's time with the pitch that pyin (librosa, 23 ms frames) gives on the head, "covers" is the coverage of the active time of "Presence threshold" and "in silence" are the notes with the head below -50 dBFS.

**Why the Winds fall to the polyphonic roll**: the curation leaves the family head `wind` (Winds, -13.25 dB) as a single track, because all the specific heads fall just short: the sax at -15.08 dB (the minimum is -15), the oboe at -17.85, the bassoon at -25.69, the clarinet at -33.53, the flute at -37.72 and the brass below -50. A family head has no data entry in the catalog (`TAXONOMY` with `catalog` None), so the unit has no entry and `parts.unit_part` gives it the fallback one, `roll` (generic, polyphonic, Basic Pitch). But a single line sounds: pyin gives voicing in 57.2 s, pitches from B2 to F#5 between the 5th and 95th percentiles (median Eb4), almost all in the register of the alto sax. Polyphonic Basic Pitch on a sax adds harmonics and stacked notes: 183 notes, 76 % of the time with 2 or more notes at once, hit rate 28 % (27 % in another octave), 31 notes in silence.

**Why the Sensitivity does not clean them**: the presence score looks at whether the head sounds, whether it is bleed and whether it is noise; the roll's ghost notes fall where the sax does sound (78 % of its time voiced), so they score high. By score (the minimum of the 3 tests): the 122 notes of 8 or more hit 18 % of their time, the 34 below 0 hit 49 %. The score does not separate real notes from false ones in the roll, and it does not have to: the error is not one of presence but of mode.

**Why SwiftF0 loses soft notes**: SwiftF0's confidence depends on the input level, not on its silence gate (removing it changes nothing). On the head of the Winds, raising the input gain: 23 notes without gain, 28 with 4 dB, 30 with 7, 36 with 10, 40 with 13 and 43 with 17, with the hit rate between 86 and 88 % and the pyin coverage from 36 to 47 %. The heads of a funk work arrive lower than the URMP recordings (median peak -16.6 dBFS) and than those of a rock work (-12 to -16): Winds -19.9, violin -15.2, viola -23.7, cello -23.9.

**Rules**:

- A wind family head (`wind`, `woodwind`, `brass`) that stays as a single track, without children, takes the entries of its strongest specific head among those measured in `heads` of curation.json (`curated_tracks._lead_instruments`): the Winds of a funk work become alto sax (with tenor, soprano and baritone to choose from), monophonic. A section with children (the Winds of a band work, with the trumpet and the sax as children) stays in the roll, and the strings do not enter the rule: a string section plays in chords (the Strings of a rock work, 795 notes).
- The saxes go with SwiftF0 (`track_notes.ENGINE_BY_INSTRUMENT`): on URMP, note F1 of 0.895 against 0.772 for Basic Pitch (with SwiftF0 the clarinet gives 0.929 against 0.936, the bassoon 0.962 against 0.943 and the flute 0.519 against 0.788, so the other woodwinds stay with Basic Pitch).
- SwiftF0 receives the track with its peak at -1 dBFS (`pitch_tracking.normalize_peak`, in `swift_f0_notes.read_audio`, which the test bench also uses).

**Result in a funk work** (each cell is the value with the generic engine, then with the rules above, on the same audio):

| Track | Entry | Notes | Covers | In silence | Hit rate (pyin) | pyin coverage |
|---|---|---|---|---|---|---|
| `other/wind` | roll to alto sax | 183 to 22 | 0.99 to 0.93 | 31 to 2 | 28 % to 87 % | 44 % to 37 % |
| `other/violin` | violin | 289 to 297 | 0.74 to 0.77 | 1 to 1 | 12 % to 12 % | 54 % to 55 % |
| `other/viola` | viola | 188 to 228 | 0.60 to 0.74 | 3 to 5 | 28 % to 27 % | 36 % to 46 % |
| `other/cello` | cello | 121 to 166 | 0.68 to 0.88 | 3 to 3 | 75 % to 70 % | 55 % to 70 % |

In the Winds the pyin coverage goes down from 44 to 37 % because the roll covered almost everything with stacked notes; SwiftF0 gave 33 candidates (hit rate 87 %, coverage 41 %) and the default Sensitivity leaves 22: the 11 with a score below 0 hit 75 %, so raising the Sensitivity recovers real notes. With the sax entry the score does sort: the 14 notes of 8 or more hit 86 %.

**The violin is a section**: the `violin` head brings the whole section, not a single violin. In its active stretches there are 3 or more salient pitches at once in 90 % of the frames (in 10 dB steps below the strongest), except a one-voice melody from 98 to 113 s; that is why pyin gives voicing in only 21.4 s and its hit rate (12 %) is no yardstick. With SwiftF0 each chord of the section would be left as 1 single voice. That is solved by measuring the polyphony of each head (see "String sections"): the violin and the viola of a funk work are sections and go to Basic Pitch with several voices, and the violin viewer plays the top line with its double stops.

**A rock work is not worsened** (all its tracks): the SwiftF0 ones change because of the normalization, `lead_vocals` 429 to 433 notes (covers 0.83 the same), `bass` 292 to 299 (0.82 to 0.84), `other/cello` 143 to 157 (0.72 to 0.77), `other/violin` 130 to 134 (0.89 to 0.92, in silence 13 to 12), `other/viola` 184 to 192 (0.74 to 0.81, in silence 4 to 7). The others stay the same: `backing_vocals` 114 (0.52), `other/strings` 795 (0.99, roll), `other/ukulele` 409 (0.73), `other/keys` 1063 (0.99), `guitar` 513 (0.95), `other/organ` 885 (0.99), `other/synth` 1857 (1.00). A rock work has no winds and its entries do not change; in a band work the Winds unit is a family with children and stays in the roll, and its sax moves to SwiftF0.

On the annotated sets (clean recordings that already arrive at level, `scripts/bench-transcription.py` with and without the normalization) the note F1 goes down a little in the SwiftF0 families: bass from 0.816 to 0.805, bowed strings from 0.845 to 0.833, brass from 0.953 to 0.951; the voice goes up from 0.722 to 0.726. That is the price, as with the 0.3 threshold, of not losing the notes of a separated, low track.

`tests/test_curated_tracks.py` (the entry rule), `tests/test_transcription_engines.py` (the engine of the saxes) and `tests/test_pitch_tracking.py` (the same phrase at -40 dB gives the same notes) prove it. The measurement on real audio of winds and violin has no automated test.

## String sections

Measured case: the violin of a funk work is a section that plays several voices at once, and a monophonic SwiftF0 line is the wrong model. A curated head of bowed strings, woodwinds or brass with a monophonic entry (`track_notes.can_be_section`) is measured before transcribing: the engine runs Basic Pitch with `--section-check`, counts the voices per frame and decides.

**The measurement** (`zapada.transcription.section_polyphony`): on Basic Pitch's "note" output, in the frames where the track sounds (within 35 dB of its strongest frame), it counts the local maxima above 0.3 that are neither neighbors (1 semitone) nor harmonics of a stronger one. The polyphony is the share of those frames with 2 voices or more. On the single tracks of URMP the 62 solo instruments give from 0.00 to 0.30 (the highest is the second violin of K515, with double stops) and the 13 sums of 2 to 5 instruments give from 0.56 to 0.91. The rule, `SECTION_POLYPHONY` = 0.45, sits halfway: from there the track is a section and goes to Basic Pitch with the presence threshold and the harmonics filter; below it stays with SwiftF0. The track's entry saves the mode, the polyphony and the recommended engine; if the person chooses SwiftF0 in the part's Engine, the track goes back to a single line.

Polyphony measured on the real heads:

| Work | Track | Polyphony | Engine |
|---|---|---|---|
| Funk work | `other/violin` | 0.604 | Basic Pitch (section) |
| Funk work | `other/viola` | 0.686 | Basic Pitch (section) |
| Funk work | `other/cello` | 0.379 | SwiftF0 |
| Funk work | `other/wind` (alto sax) | 0.276 | SwiftF0 |
| A rock work | `other/violin` | 0.725 | Basic Pitch (section) |
| A rock work | `other/viola` | 0.426 | SwiftF0 (close to the threshold) |
| A rock work | `other/cello` | 0.150 | SwiftF0 |

**High harmonics**: in a section Basic Pitch also writes, softer, the 12th, the 2 octaves, the 17th and the 19th of the notes (an A6 over a D5), and the viewer would take them as the melody. `drop_high_overtones` removes from the notes of a section those that fall 19, 24, 28 or 31 semitones above another stronger one sounding at the same time. The octave stays: in a section it is a real doubling, and removing it lowers the covered peaks of the violin of a rock work from 0.54 to 0.45. With the filter the violin of a funk work goes from 758 to 684 notes (covered peaks from 0.38 to 0.35, precision from 0.66 to 0.68) and that of a rock work from 361 to 338 (0.55 to 0.54, precision from 0.50 to 0.51); the viola does not change.

**The viewer of the bowed strings** (`string_notes.build_bowed_notes`): a bow plays 1 or 2 strings, so from each attack the highest note is played (the top line). An attack whose highest note comes in while a higher note of the line is sounding is another voice, lower, and is not played; otherwise, the line continues and cuts the note that was sounding. Of the rest of the attack, the first note (from high to low) that falls on the next lower string, open or with the hand in the same position, goes as a double stop: it starts with the top one and lasts no longer than it. The others count as discarded. All the notes of an attack start at the first one, so that 2 attacks in a row do not merge into one. The fingerboard marks the 2 notes, the panel says "Double stop" with its note and its place, and the notes lane stacks the double stop below the note of the line.

**Polyphonic measurement** (each cell with 2 values is a single line, then the section rule): on the CQT of each head (semitones from C1 to B7, 23 ms per frame), the strong peaks are, in the frames where the head sounds, the local maxima within 15 dB of the strongest of the frame, without the harmonics of a stronger one. "Covered peaks" is the share of those peaks with a note sounding on their semitone; "precision", the share of note time on a strong peak; "octave", the share of note time 12 semitones from a peak without being on any. "Covers" and "in silence" are the same measures as "Winds and violin of a funk work"; the pyin hit rate and coverage go down by construction in a section, because pyin gives 1 single pitch per frame.

| Work | Track | Notes | Covered peaks | Precision | Octave | Covers | In silence | Hit rate (pyin) | pyin coverage |
|---|---|---|---|---|---|---|---|---|---|
| Funk work | `other/violin` | 297 to 684 | 0.15 to 0.35 | 0.71 to 0.68 | 0.13 to 0.11 | 0.77 to 0.95 | 1 to 3 | 12 % to 6 % | 55 % to 65 % |
| Funk work | `other/viola` | 228 to 436 | 0.21 to 0.56 | 0.77 to 0.74 | 0.12 to 0.06 | 0.74 to 0.98 | 5 to 14 | 27 % to 13 % | 46 % to 60 % |
| Funk work | `other/cello` | 166 | 0.35 | 0.87 | 0.05 | 0.88 | 3 | 70 % | 70 % |
| A rock work | `other/violin` | 134 to 338 | 0.23 to 0.54 | 0.54 to 0.51 | 0.23 | 0.92 to 0.98 | 12 to 42 | | |
| A rock work | `other/viola` | 192 | 0.22 | 0.66 | 0.17 | 0.81 | 7 | | |
| A rock work | `other/cello` | 157 | 0.20 | 0.68 | 0.14 | 0.77 | 0 | | |

The notes in silence of the violin of a rock work go up from 12 to 42 in a low stretch from 40 to 52 s (about -55 dB, 33 dB below the head's peak) that the presence threshold already accepts with SwiftF0 (12 notes there); their time among the 4 strongest semitones of the CQT is the same (0.46 with SwiftF0 and 0.47 with Basic Pitch), so they are notes of the section, not noise. The Sensitivity removes them without transcribing again.

**A rock work is not worsened** (copy of the work, all its tracks, the same measures with and without the section rule): `lead_vocals` 433 (covers 0.83), `backing_vocals` 114 (0.52), `bass` 299 (0.84), `guitar` 513 (0.95), `other/strings` 795 (0.99), `other/viola` 192 (0.81), `other/cello` 157 (0.77), `other/ukulele` 409 (0.73), `other/keys` 1063 (0.99), `other/organ` 885 (0.99), `other/synth` 1857 (1.00), the same. Only `other/violin` changes, as the table says. In a funk work `lead_vocals` varies between 547 and 549 notes (covers 0.70 to 0.71) because SwiftF0 is not deterministic; the Winds (22, 0.93) and the cello stay the same.

`tests/test_section_polyphony.py` (the measurement, the rule, who is measured and the harmonics filter), `tests/test_track_transcription.py` (the track that is a section goes to Basic Pitch and saves its polyphony), `tests/test_string_notes.py` and `tests/test_string_viewer.py` (the top line, the double stop and the lane) prove it.

## Sections: lines

Measured case: the choir of a work with backing vocals is several voices of the same timbre and the person wants to play or sing a single one, Choir 1 (the highest), Choir 2 and so on; the trumpets are the same problem. The format is in docs/formats.md, "Lines of a section".

**How it is split.** The lines are tracks only once the person splits the section from the Tracks panel ("Split into lines"; until then the section is one track). After transcribing a section (`section_split.is_section_instrument`), `section_lines.count_lines` counts the voices per instant with the active notes, without the high harmonics, and chooses how many lines there are. `section_lines.split_lines` assigns each note to a line by pitch, around the register of each one (`line_centers`, line 1 always on top). `zapada.transcription.line_audio` builds the audio of each line with a harmonic mask on the STFT of the section (a comb of harmonics per sounding note; each line takes the energy that its comb gives it) and what none explains stays in `rest.flac`. The conflict of a line is the share of its energy in bins that another line also claims with at least half its weight: there the mask splits blindly. With a conflict of up to `CLEAN_CONFLICT_SHARE` = 0.15 the line is clean.

**Measurements** (synthetic SDR: a mix of known lines built with the same notes, separated and compared with each line):

Backing vocals: 1213 notes (39 harmonics removed). Time with notes: 1 voice 52 %, 2 voices 30 %, 3 voices 15 %, 4 voices 3 %, so 3 lines. Mask: 43.6 s of CPU.

| Line | Notes | Conflict | Synthetic SDR |
|---|---|---|---|
| Choir 1 | 358 | 0.157 (not clean) | 3.87 dB |
| Choir 2 | 429 | 0.071 | 4.12 dB |
| Choir 3 | 426 | 0.060 | 4.22 dB |

Trumpets: 393 notes. Time with notes: 1 voice 51 %, 2 voices 39 %, 3 voices 10 %, so 3 lines, all 3 clean. Mask: 29.2 s.

| Line | Conflict | Synthetic SDR |
|---|---|---|
| Trumpet 1 | 0.122 | 9.27 dB |
| Trumpet 2 | 0.128 | 8.43 dB |
| Trumpet 3 | 0.122 | 7.32 dB |

The threshold comes from the median SDR per conflict band: from 0.15 the audio of the line drops and stops being useful for playing along.

| Conflict | Backing vocals | Trumpets |
|---|---|---|
| 0 to 0.05 | 4.0 dB | 11.0 dB |
| 0.05 to 0.10 | 3.3 dB | 8.7 dB |
| 0.10 to 0.15 | 5.0 dB | 7.9 dB |
| 0.15 to 0.20 | 2.4 dB | 6.1 dB |
| 0.20 to 0.30 | 1.3 dB | 4.2 dB |
| 0.30 to 1.00 | 1.3 dB | -0.3 dB |

**Resources.** Splitting into lines is instant (0.013 s the backing vocals, 0.006 s the trumpets); the cost is the mask: about 75 s of CPU for the 2 sections, 3.8 GB of peak RAM, without GPU. It runs in the same step as the transcription of the section (`split-lines`), one section at a time, so it does not compete with the separation for the GPU.

**How it sounds.** Each line is a child track under its section in the Tracks panel, with M, S, volume, pan and notes, like the pieces of the drums. The lines sound by difference: the section sounds whole and the mixer subtracts or adds the audio of each line according to its volume, so with everything at 100 % the original audio is heard. A clean line in Play along is muted on its own. A line that is not clean in Play along mutes (or guides) the whole section, and its sisters sound with their MIDI (`<line>#midi`), because its audio drags part of the one being played; while that fallback is needed, Optimize stays off.

**Viewers.** With the section chosen in the Part menu, Valves stacks one row per line (the instrument panel on the left and its time lane on the right) and the voice viewer paints the lines on the same pitch grid, each one with a shade of the part's color (line 1, the highest, the lightest). Choosing a line in the Part menu gives the viewer of that line alone. The time lane is a component separate from the instrument panel (`FingeringPanel`), with a single interface in `time_lane.py`: `ChipLane` (the fingering charts of the winds, one row per line) and `TimeLane` (the tablature of the button viewers), shown with Compact. By default a piano roll (`RollLane`, Scroll) takes its place without touching the panel, with one shade per line and a legend that names them.

**Limits.** Changing the sensitivity or the engine of the section from the Part menu does not split it again: only transcribing it again does. It runs as a background job (`split-lines`).

`tests/test_section_lines.py`, `tests/test_section_split.py`, `tests/test_line_audio.py` (count, split, conflict and audio), `tests/test_fingering_viewers.py` and `tests/test_voice_viewer.py` (rows and shades) and `tests/test_section_lines_e2e.py` (with real clicks: Valves stacks and reads a line from the Part menu, the voice paints each line, and in Tracks each line has M and S and is chosen in Play along) prove it.

## Transcription quality per family

`scripts/bench-transcription.py` passes each annotated track through the same as `zapada-studio transcribe-track`: the engine of its entry according to the app's table (`track_notes.transcription_engine`; SwiftF0, Basic Pitch or Transkun, with the functions of `swift_f0_notes.py`, `transcribe_pitch.py` and `transcribe_events.py`, through `scripts/bench-pitch-worker.py`) and the rules of `zapada.transcription.track_transcription` (the entry's range and a single voice in the monophonic ones). `--engine basic-pitch`, `swift-f0` or `transkun` pass everything through a single engine, to compare. The entry is that of the recorded instrument; where several are possible (voice, sax, trumpet, trombone) the one that covers the most notes of the annotation goes, the one the user would choose. It measures with mir_eval 0.8.2 (`bench` group of `pyproject.toml`), average per track, onset tolerance 50 ms and pitch tolerance 50 cents:

- **Onset**: F1 of the note onsets, without looking at the pitch.
- **Note**: F1 of onset plus pitch. It is the measure of the note engine benchmark.
- **Note with offset**: also the offset (20 % of the length or 50 ms).
- **Without rules**: note F1 of the raw events of the engine, before the range and the single voice.

The sets are used only to measure, they are never distributed. Downloaded to `<sets>/` (13 GB with the zips; sha256 of each file in `SHA256SUMS`):

| Set | What it brings | License | Source |
|---|---|---|---|
| URMP | 44 chamber pieces recorded track by track (13 instruments of bowed strings, woodwinds and brass), notes annotated by hand. Only the separated tracks and their notes were downloaded (298 files, 2.4 GB) | CC0 1.0 (Dryad) | [Dryad](https://doi.org/10.5061/dryad.ng3r749); the official one asks for an account (Dryad) or a form (Rochester), so it comes from the mirror [Eredis02/URMP](https://huggingface.co/datasets/Eredis02/URMP) with the sha256 of each file |
| vocadito | 40 fragments of solo voice in 7 languages, notes from 2 annotators | CC BY 4.0 | [Zenodo 5578807](https://zenodo.org/records/5578807) |
| IDMT-SMT-Bass-Single-Track | 17 lines of 4-string electric bass, with the string and fret of each note | CC BY-NC-ND 4.0, "for evaluation" | [Zenodo 7544099](https://zenodo.org/records/7544099) |
| Guitar-TECHS | electric guitar by 3 performers: scales, single notes, chords, techniques and music; MIDI per string (Fishman Triple Play pickup), audio from the amplifier's microphone and from the direct input | CC BY 4.0 | [Zenodo 14963133](https://zenodo.org/records/14963133) |

Each set goes in its folder with the name of `--datasets` (`urmp`, `vocadito`, `idmt-smt-bass-single-track`, `guitar-techs`). The zips of vocadito and IDMT are unzipped right there; those of Guitar-TECHS, in `guitar-techs/extracted/`, only the folders `midi/`, `audio/micamp/` and `audio/directinput/` (the video is not needed).

Discarded: MIR-ST500 (voice) only brings YouTube links; MedleyDB brings pitch curves and not notes, and asks for access; FiloBass (jazz double bass) is only for non-commercial research and cannot be redistributed. **Harmonica: there is no public set with annotated notes.** The only one found (Lins and others, ICASSP 2019, diatonic harmonica) annotates pitches per frame and is not published for download; the harmonica stays unmeasured.

Commands (with the app's engines): the monophonic ones on the CPU (296 minutes of audio in 60 s) and the guitar with Transkun on the GPU, with the lock (13 min):

```
PYTHONPATH=src QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/bench-transcription.py \
  <sets> <results>/app-engines.json \
  --datasets urmp,vocadito,idmt-smt-bass-single-track
PYTHONPATH=src QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/bench-transcription.py \
  <sets> <results>/app-engines-guitar.json \
  --datasets guitar-techs --match micamp --gpu-lock <lock>
```

A run with Basic Pitch on everything (`--engine basic-pitch`, 898 minutes in 166 s) gives the "Note, Basic Pitch" column below.

The tracks are clean recordings of a single instrument, not tracks separated by the app: the numbers are the engine's ceiling; on a separated track, with echo of the others, they are expected to be lower (not measured).

### Per family, with the engine measured

| Family | Set | Engine measured | Tracks | Minutes | Annotated notes | Onset | Note | Precision | Coverage | Note with offset | Without rules | Note, Basic Pitch |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Bass | [IDMT-SMT-Bass-Single-Track](https://zenodo.org/records/7544099) | SwiftF0 | 17 | 5.9 | 948 | 0.821 | 0.816 | 0.861 | 0.781 | 0.640 | 0.816 | 0.693 |
| Voice | [vocadito](https://zenodo.org/records/5578807) | SwiftF0 | 40 | 13.6 | 2237 | 0.831 | 0.722 | 0.804 | 0.661 | 0.596 | 0.722 | 0.517 |
| Woodwinds | [URMP](https://doi.org/10.5061/dryad.ng3r749) | Basic Pitch | 48 | 82.7 | 8954 | 0.853 | 0.842 | 0.805 | 0.892 | 0.739 | 0.768 | 0.842 |
| Brass | [URMP](https://doi.org/10.5061/dryad.ng3r749) | SwiftF0 | 40 | 77.4 | 7226 | 0.964 | 0.953 | 0.968 | 0.939 | 0.916 | 0.953 | 0.876 |
| Bowed strings | [URMP](https://doi.org/10.5061/dryad.ng3r749) | SwiftF0 | 61 | 115.5 | 13301 | 0.856 | 0.845 | 0.910 | 0.796 | 0.694 | 0.845 | 0.823 |
| Harmonica | no public set | Basic Pitch | 0 | | | | | | | | | |

The SwiftF0 families are measured with notes from confidence 0.3 (see "Note coverage (SwiftF0 with low confidence)"; with 0.5 they are bass 0.784, voice 0.723, brass 0.947 and bowed strings 0.856). Precision and coverage are those of the note (onset plus pitch). "Note, Basic Pitch" is the same measurement with Basic Pitch in every family. In the voice, annotator 2 of vocadito measured against annotator 1 gives onset 0.817, note 0.740 and note with offset 0.642: it is the human ceiling of that set, and SwiftF0 is 0.017 below it. With SwiftF0 the app's rules change almost nothing (its notes are already in range and do not overlap); with Basic Pitch they raise the note in every family, above all in the bass (from 0.468 to 0.693), where it adds harmonics.  The woodwinds row is measured with 1 pass of Basic Pitch; with the 2 passes ("Note coverage of Basic Pitch") the note stays at 0.842 and the note with offset goes down from 0.739 to 0.701.

### Per instrument

| Family | Instrument | Set | Engine measured | Tracks | Minutes | Notes | Onset | Note | Note with offset | Note, Basic Pitch |
|---|---|---|---|---|---|---|---|---|---|---|
| Bass | Electric bass | IDMT | SwiftF0 | 17 | 5.9 | 948 | 0.821 | 0.816 | 0.640 | 0.693 |
| Voice | Voice | vocadito | SwiftF0 | 40 | 13.6 | 2237 | 0.831 | 0.722 | 0.596 | 0.517 |
| Woodwinds | Flute | URMP | Basic Pitch | 18 | 32.9 | 4114 | 0.812 | 0.789 | 0.628 | 0.789 |
| Woodwinds | Oboe | URMP | Basic Pitch | 6 | 11.7 | 857 | 0.926 | 0.924 | 0.835 | 0.924 |
| Woodwinds | Clarinet | URMP | Basic Pitch | 10 | 18.1 | 1827 | 0.936 | 0.936 | 0.893 | 0.936 |
| Woodwinds | Bassoon | URMP | Basic Pitch | 3 | 4.2 | 245 | 0.939 | 0.934 | 0.900 | 0.934 |
| Woodwinds | Sax | URMP | Basic Pitch | 11 | 15.8 | 1911 | 0.781 | 0.772 | 0.685 | 0.772 |
| Brass | Trumpet | URMP | SwiftF0 | 22 | 41.1 | 4056 | 0.965 | 0.960 | 0.928 | 0.930 |
| Brass | Horn | URMP | SwiftF0 | 5 | 10.2 | 844 | 0.968 | 0.959 | 0.930 | 0.875 |
| Brass | Trombone | URMP | SwiftF0 | 8 | 17.2 | 1463 | 0.969 | 0.948 | 0.925 | 0.822 |
| Brass | Tuba | URMP | SwiftF0 | 5 | 8.9 | 863 | 0.949 | 0.922 | 0.833 | 0.729 |
| Bowed strings | Violin | URMP | SwiftF0 | 34 | 61.0 | 7606 | 0.883 | 0.876 | 0.724 | 0.869 |
| Bowed strings | Viola | URMP | SwiftF0 | 13 | 26.1 | 2948 | 0.866 | 0.851 | 0.698 | 0.862 |
| Bowed strings | Cello | URMP | SwiftF0 | 11 | 22.4 | 2341 | 0.761 | 0.740 | 0.573 | 0.662 |
| Bowed strings | Double bass | URMP | SwiftF0 | 3 | 6.1 | 406 | 0.859 | 0.859 | 0.767 | 0.726 |

What went up the most is what sounds low (tuba from 0.729 to 0.922, trombone from 0.822 to 0.948, double bass from 0.726 to 0.859, cello from 0.662 to 0.740: Basic Pitch put 129 notes of the cello an octave up) and the voice (from 0.517 to 0.722). The weakest are the voice, the cello and the sax (0.772, with Basic Pitch).

### Guitar on Guitar-TECHS

Entry `guitar` (polyphonic: only the range). Each take is there twice, with the amplifier's microphone and with the direct input. With Basic Pitch:

| Take | Signal | Tracks | Minutes | Notes | Onset | Note | Precision | Coverage | Note with offset |
|---|---|---|---|---|---|---|---|---|---|
| Scales | microphone | 24 | 63.9 | 7117 | 0.862 | 0.850 | 0.819 | 0.888 | 0.836 |
| Scales | direct | 24 | 63.9 | 7117 | 0.836 | 0.820 | 0.767 | 0.885 | 0.811 |
| Music | microphone | 12 | 8.0 | 1948 | 0.663 | 0.601 | 0.564 | 0.692 | 0.316 |
| Music | direct | 12 | 8.0 | 1948 | 0.654 | 0.572 | 0.520 | 0.689 | 0.291 |
| Chords | microphone | 56 | 152.4 | 8451 | 0.618 | 0.568 | 0.427 | 0.861 | 0.367 |
| Chords | direct | 56 | 152.4 | 8451 | 0.620 | 0.570 | 0.431 | 0.864 | 0.383 |
| Single notes | microphone | 2 | 18.4 | 279 | 0.724 | 0.712 | 0.575 | 0.947 | 0.511 |
| Single notes | direct | 2 | 18.4 | 279 | 0.675 | 0.665 | 0.512 | 0.950 | 0.503 |
| Techniques | microphone | 10 | 58.7 | 1139 | 0.444 | 0.390 | 0.296 | 0.616 | 0.213 |
| Techniques | direct | 10 | 58.7 | 1139 | 0.437 | 0.362 | 0.266 | 0.606 | 0.213 |
| All | | 208 | 602.8 | 37868 | 0.661 | 0.616 | 0.514 | 0.826 | 0.457 |

One note at a time (scales) comes out well; with chords and in the music the precision falls to 0.43 and 0.56: Basic Pitch finds almost all the notes (coverage 0.86) but adds extra notes (harmonics and repetitions while the string keeps ringing). The techniques (bends, vibrato, harmonics, palm mute) stay at 0.39. The annotation also has noise: the Fishman pickup marks notes shorter than 50 ms on the attack (between 5 and 15 % in the scales and the chords of one performer) and some lower than the open string.

**Transkun (the app's piano model) on the guitar.** Only the takes with microphone (104 tracks, 301.4 minutes), with the same range of the entry afterwards. With the app's path (`transcribe_events.py`, the second command above) it gives exactly the same as the baseline: on the GPU with the lock, 779 s, 2.6 s per minute of audio, 1 busy core, 2.2 GB of RAM and 4.5 s of model loading.

| Take (microphone) | Note, Basic Pitch | Note, Transkun | Precision, Transkun | Coverage, Transkun | Note with offset, Transkun |
|---|---|---|---|---|---|
| Scales | 0.850 | 0.796 | 0.785 | 0.809 | 0.609 |
| Music | 0.601 | 0.710 | 0.887 | 0.608 | 0.407 |
| Chords | 0.568 | 0.865 | 0.882 | 0.853 | 0.674 |
| Single notes | 0.712 | 0.863 | 0.850 | 0.875 | 0.486 |
| Techniques | 0.390 | 0.431 | 0.556 | 0.383 | 0.139 |
| All | 0.623 | 0.790 | 0.828 | 0.770 | 0.573 |

Transkun serves for the guitar and is better than Basic Pitch where there is more than one note at a time (chords 0.865 against 0.568): it does not add harmonics (precision 0.83 against 0.52). It loses a little in the scales and in the music it misses notes (coverage 0.61). On clean recordings it would be the better engine for the guitar, at the cost of going through the GPU queue. The direct input was not measured with Transkun. The app uses Basic Pitch plus the presence threshold for the guitar instead: on the separated, distorted guitar of a real work Transkun finds almost no notes ("Presence threshold").

### String and fret against what the performer played

`build_tab_notes` (the same computation as the Tablature viewer and the guitar viewer) on the annotated notes, without transcription errors, compared with the annotated string (those that the pickup marks lower than the open string do not count). "Chosen Position" simulates that the user sets in Position the 4-fret zone with the most notes of the take; "lowest fret" is the naive rule of placing each note where the fret is lowest, to compare:

| Set | Take | Notes compared | Right string (automatic) | With the chosen Position | Lowest fret |
|---|---|---|---|---|---|
| Guitar-TECHS | Scales | 7090 | 28 % | 40 % | 28 % |
| Guitar-TECHS | Music | 1878 | 43 % | 62 % | 37 % |
| Guitar-TECHS | Chords | 8261 | 36 % | 37 % | 28 % |
| Guitar-TECHS | Single notes | 243 | 36 % | 36 % | 36 % |
| Guitar-TECHS | Techniques | 979 | 31 % | 37 % | 30 % |
| Guitar-TECHS | All (both signals) | 36902 | 33 % | 41 % | 29 % |
| IDMT (4-string bass) | Bass lines | 940 | 69 % | 74 % | 68 % |

The automatic fingering matches the performer in 1 of every 3 guitar notes, barely more than the naive rule: it prefers the low positions and the Guitar-TECHS performers play scales and chords along the neck. With the Position set by hand it reaches 62 % in the music. On the bass it matches in 69 %. What is missing to get closer is knowing the string by its timbre.

### Comparison that chose the engine: SwiftF0 plus segmentation in the monophonic ones

[SwiftF0](https://pypi.org/project/swift-f0/) 0.3.0 (MIT, 135 KB ONNX model that comes in the wheel) with its `segment_notes`, looking for the pitch within the entry's range and with the same app rules afterwards. It was measured with all the monophonic entries (reproduced with `--engine swift-f0`):

| Family | Note, Basic Pitch | Note, SwiftF0 | Onset, SwiftF0 | Note with offset, SwiftF0 |
|---|---|---|---|---|
| Bass | 0.693 | 0.784 | 0.787 | 0.628 |
| Voice | 0.517 | 0.722 | 0.830 | 0.602 |
| Woodwinds | 0.842 | 0.774 | 0.845 | 0.694 |
| Brass | 0.876 | 0.947 | 0.956 | 0.908 |
| Bowed strings | 0.823 | 0.856 | 0.865 | 0.722 |

SwiftF0 wins in 4 of the 5 families, and in the voice it stays close to the human ceiling (0.722 against 0.740). It loses in the woodwinds because of the flute (0.571 against 0.789): it puts 928 of the 4114 notes an octave lower (not counting the octave, 0.746), and the oboe goes down from 0.924 to 0.868. In a 1-thread process it takes 0.69 s per minute of audio against 1.74 s for Basic Pitch.

Engine per family (`track_notes.ENGINE_BY_FAMILY`): SwiftF0 plus its segmentation in the voice, the bass and the brass; YourMT3 in the violin and the viola; Basic Pitch in the woodwinds, because of the flute's octave, and in the harmonica, which has no set to measure. The saxes, the cello and the double bass go with SwiftF0 (`ENGINE_BY_INSTRUMENT`, see "Winds and violin of a funk work" and "YourMT3 on the bowed strings").

### Real use: separated tracks of a band work and a tango work

On a copy of the test library, with `zapada-studio transcribe-track` (the command that the app's job runs), first with Basic Pitch on everything (in parentheses) and then with the engine of each entry. Total time of the process (startup of the process and of the engine and writing included) and RAM peak from `/usr/bin/time -v`, with the machine shared (load 3 to 7).

| Work | Track | Entry | Engine measured | Notes (Basic Pitch) | MIDI range (Basic Pitch) | Out of range (Basic Pitch) | Time (Basic Pitch) | RAM (Basic Pitch) |
|---|---|---|---|---|---|---|---|---|
| Band work (306.5 s) | bass | bass-4-string | SwiftF0 | 795 (1037) | 30 to 48 (29 to 62) | 0 (0) | 5.4 s (6.6 s) | 428 MB (657 MB) |
| Band work | lead_vocals | tenor | SwiftF0 | 453 (653) | 48 to 72 (48 to 72) | 0 (53) | 5.2 s (6.0 s) | 428 MB (648 MB) |
| Band work | guitar | guitar | Transkun, GPU | 332 (645) | 43 to 82 (43 to 83) | 18 (135) | 22.4 s (7.1 s) | 1.99 GB (648 MB) |
| Band work | other/saxophone | alto-sax | Basic Pitch | 396 (396) | 52 to 80 | 180 (180) | 5.7 s (5.8 s) | 662 MB (648 MB) |
| Band work | other/trumpet | trumpet-bb | SwiftF0 | 338 (317) | 60 to 77 (64 to 77) | 0 (113) | 5.1 s (5.5 s) | 426 MB (657 MB) |
| Tango work | bass | bass-4-string | SwiftF0 | 323 (503) | 33 to 50 (28 to 61) | 0 (3) | 4.3 s (4.8 s) | 420 MB (559 MB) |
| Tango work | lead_vocals | tenor | SwiftF0 | 138 (302) | 53 to 66 (52 to 67) | 0 (16) | 4.4 s (4.6 s) | 421 MB (561 MB) |

The guitar of a tango work does not sound (-58.6 dBFS): it fails with `track-silent` with both engines, as it should.

- **Octaves.** Counting the SwiftF0 notes that start within 50 ms of a Basic Pitch one: in the bass of a band work 575 fall on the same pitch and 46 an octave away (in a tango work, 251 and 5); in the trumpet, 267 and 7; in the voice, 321 and 0. Basic Pitch takes the bass up to MIDI 62 and SwiftF0 leaves it between 30 and 48: the octave differences look like Basic Pitch harmonics and not octaves lost by SwiftF0 (unconfirmed by ear).
- **Out of range.** SwiftF0 looks for the pitch only in the entry's range, so it discards nothing; Basic Pitch discards 53 notes of the voice and 113 of the trumpet. Transkun leaves 18 guitar notes out of range (Basic Pitch, 135).
- **Fewer notes, the same time covered.** In the voice SwiftF0 gives fewer notes but covers the same time (a band work: 135.0 s of notes against 134.7 s; the curve is voiced in 149 s against 120 s) and leaves far fewer notes shorter than 100 ms (26 against 78): it splits a single sung note less. In the bass of a band work it covers 164 s against 212 s: it may lose soft notes or notes covered by the echo of the drums (unconfirmed by ear). The guitar with Transkun has half the notes: Basic Pitch adds harmonics and repetitions, as in the Guitar-TECHS measurement.
- **Resources.** SwiftF0 transcribes a band work a little faster than Basic Pitch and with 230 MB less RAM (the model weighs 135 KB and loads in 0.3 s); the process goes almost entirely into starting the 2 processes. Transkun on the GPU: model 1.9 s, inference 16.6 s for the 306.5 s (3.2 s per minute of audio), peak of 939 MB of VRAM and 2 GB of RAM; it takes the queue's GPU slot, so it waits for a separation in progress. Each job loads its model only once.

### Resources

With the app's engines (12 processes of 1 thread, shared machine): Basic Pitch does the 48 woodwind tracks (82.7 min) in 17.6 s with 12.0 busy cores and 569 MB per process; SwiftF0, the 158 tracks of voice, bass, brass and bowed strings (212.5 min) in 39.1 s with 11.9 cores and 373 MB per process, with 0.5 s of model loading. Transkun runs 1 process at a time on the GPU (above).

The scaling measurement, with Basic Pitch: each engine process loads the model once (3 to 5 s with the imports) and transcribes with 1 ONNX Runtime thread; the measurement spreads the tracks among processes, the longest first. Measured on the 149 URMP tracks (275.7 minutes of audio), with the machine shared:

| Processes | Total time | Busy cores | Seconds per minute of audio | RAM per process |
|---|---|---|---|---|
| 1 (30 tracks) | 93.7 s for 53.6 min | 1.0 | 1.75 | 644 MB |
| 6 | 86.8 s | 5.9 | 0.315 | 640 MB |
| 12 | 52.9 s | 11.7 | 0.192 | 619 MB |
| 18 | 49.8 s | 16.1 | 0.181 | 619 MB |
| 23 | 50.3 s | 18.8 | 0.182 | 620 MB |

Going from the 12 physical cores to the SMT threads does not speed things up: `--jobs` uses the physical cores by default (`zapada.runtime.device.physical_core_count`). The full run (414 tracks, 898 minutes) took 166 s with 12 processes, 11.6 busy cores and up to 850 MB per process (the 9-minute takes of Guitar-TECHS).

## Export video

"Video..." in the Export panel (or `Ctrl+Alt+E`, or the palette) opens the dialog (`export_dialog.py`) with what the stage shows: orientation (Landscape 1920 x 1080 or Portrait 1080 x 1920), 30 or 60 frames per second, the top viewer and the bottom viewer with their part (listed as the tree of the Tracks panel, children indented; "None" leaves a single one), the layout, the format, the watermark, the range (the whole work, or the A-B loop if there is one) and the destination (`<Movies>/<work>.mp4`, in the system's Movies folder; it does not accept the home folder itself, a folder, the root or a relative path). A line says which audio goes: the original recording or the current mix of tracks (Play along, volumes and mutes), with the speed, the transposition and whether they are coupled. Each control goes back to its value with right click. - **Layout** (`Layout`): "Over the video" (the default on a work with video) lays the viewers in a semi-transparent band (88 % opaque) over the original video, which fills the rest of the image scaled without distortion and pushed away from the band; "Viewers band" picks its side (Bottom, Top, Left or Right) and its size (Small 25 %, Medium 35 %, Large 50 % of the height, or of the width on the sides). In Portrait only Bottom and Top are offered: a side band would leave the 88 keys and the roll as a sliver of 270 to 540 pixels and the video in the middle with empty space around it, so Left and Right are disabled with that reason in their tooltip, and a Left or Right chosen in Landscape becomes Bottom (it comes back on returning to Landscape). Each viewer has a minimum readable place (Piano 880 x 160 pixels, Roll 480 x 160, Tablature 640 x 150, the rest 320 x 120, with its share of the band's height): when the chosen size leaves some viewer below it, the dialog and the export take the next size up (Large if none is enough) and a line under the control says so ("The viewers would not be readable in a smaller band: the video uses the Medium band."). When the video, fitted to the image, leaves more room than the band (a 16:9 video in Portrait is 1080 x 606), the band grows to meet the video edge, so there is never an empty strip between them: with Bottom the video is at the top and the viewers take the remaining 1314 rows, with Top the video goes to the bottom edge and the viewers fill above it. When that happens whatever the size (a landscape video in Portrait), Small, Medium and Large are disabled and the line under them says "The viewers fill the space the video leaves." (the dialog takes the video size from the player, mpv's `video-params` dw and dh; without it the size stays enabled, and the export job reads it again with ffprobe). The viewer rows carry the column titles Viewer and Part. "Viewers only" (the default and the only choice on a work without video) fills the image with the viewers. "Video only" leaves the viewers out (their rows go off). On a work without proxy nor original with video, the 2 video layouts are off with their reason ("This work has no video").
- **Format** (`Format`): "Compatible (H.264)", which plays everywhere, or "Light (AV1)", about a third of the size for the same quality, for newer players and sites.
- **Watermark**: "Add the Zapada Studio logo in a corner" (on by default) draws the logo with its name (`assets/brand/png/zapada-studio-watermark.png`) at 70 % opacity, 16 % of the short side wide, in the bottom right corner, or in the one the band of the viewers leaves free (top right with the band at the bottom, bottom left with it on the right).

"Export" queues the `export-video` job, which is seen in the jobs panel with its progress by steps, its log and "Cancel" (`zapada-studio export-video <work> ...`, contract in docs/formats.md).

- **Viewers**: the dialog takes the viewers of the catalog (`view_state.VIEWERS`) with the same rules as the Viewer menu (`viewer_block_reason`), without a fixed list, and all of them can be exported: `video_frames.OFFSCREEN_VIEWERS` is built from the catalog (`offscreen_builder`), with the string and fingering viewers per family (`STRING_VIEWERS`, `FINGERING_VIEWERS`, built with `build_string_scene` and `build_fingering` as on screen) and the rest with its builder in `VIEWER_BUILDERS`: piano, roll, tablature, the staff (`staff_frame.OffscreenStaff`, in Notes, with the chosen key and Written or Concert), the drums (`OffscreenDrums`, with Lanes or Staff, the hidden pieces and the ruler of the marked bars or of the tempo map), the voice (`OffscreenVoice`, with its original curve and the lyrics according to its options) and the karaoke (`OffscreenKaraoke`, with the work's lyrics and the look from the app's settings, which the dialog sends with `--karaoke`). The options come from view.json (`stage.viewer_options`). The drawing processes are `QApplication` (not `QGuiApplication`) because the staff is a hidden widget view. **Extension point of the viewers**: a new viewer of the catalog adds its frame builder (it receives the read notes and the part and returns a `ViewerFrame` of the engine) to `VIEWER_BUILDERS` or comes in by family in `offscreen_builder`; without a builder, `video_frames` does not import, so no viewer is left without export. The command line rejects an id that is not a viewer's with `export-viewer-unavailable`.
- **Drawing**: the frames are drawn offscreen with the viewer engine, each one with its work time (`start + frame / fps x speed`), in processes of their own (spawn, `QT_QPA_PLATFORM=offscreen`), without touching the live view. The processes leave each BGRA frame in a shared buffer and the main process passes them in order through the pipe to ffmpeg: no PNG is written.
- **Encoder** (`zapada.runtime.video_encoders`): the app ships an LGPL FFmpeg and never uses libx264 (GPL). Each format has an order, the graphics card first and a free software encoder last: H.264 tries NVENC (`h264_nvenc`, preset p5, `-tune hq`, VBR with `-cq 21`), Quick Sync (`h264_qsv`), AMF (`h264_amf`), VideoToolbox (`h264_videotoolbox`) and OpenH264 (0.07 bits per pixel and frame, about 4.4 Mbit/s at 1080p30, since it has no constant quality mode); AV1 tries the card's AV1 (`av1_nvenc`, `av1_qsv`, `av1_amf`) and SVT-AV1 (preset 8, CRF 36). A listed encoder is not a working one (no card, a card without AV1, no free sessions), so each candidate encodes a few frames and the first that works is used; the probe is cached for the run. If none works the job fails with `video-encoder-missing`. A key frame every 2 s, BT.709 limited range, 4:2:0 (NV12 for the cards). The original video and the viewers are laid out as the layout says, with the speed of the export.
- **Audio**: the same mix as Optimize (`MixPipeline` with Signalsmith Stretch, `mix_proxy.write_mix_range`), of the exact length of the video, in its own process and in parallel with the frames; at the end it is joined in AAC 192 kb/s. The duration of the MP4 is that of the range divided by the speed.

**Measurements** (12-core CPU (24 threads), 8 GB NVIDIA GPU, 1080p, machine shared with other processes: load 3 to 4 on the 30 s work and 8 to 12 on a band work). RAM is the sum of the whole process tree; NVENC is the utilization of the card's encoder (`nvidia-smi`, every 0.5 s). The measurement scripts are not part of the repository.

| Work and request | Encoder | Drawing processes | Total | Frames | Frames per second | CPU | RAM | NVENC (mean, peak) |
|---|---|---|---|---|---|---|---|---|
| 30 s, Piano + Tablature (bass) | NVENC | 1 | 8.1 s | 900 | 126 | 341 % | 955 MB | 44 %, 76 % |
| 30 s, Piano + Tablature (bass) | NVENC | 2 | 7.2 s | 900 | 144 | 438 % | 1.2 GB | 50 %, 100 % |
| 30 s, Piano + Tablature (bass) | NVENC | 3 | 7.2 s | 900 | 143 | 471 % | 1.5 GB | 48 %, 83 % |
| 30 s, Piano + Tablature (bass) | libx264 | 3 | 7.8 s | 900 | 132 | 667 % | 1.8 GB | 0 |
| Band work 306 s, Piano, karaoke without the piano | NVENC | 2 | 60.0 s | 9194 | 169 | 445 % | 1.3 GB | 64 %, 100 % |
| Band work, same | NVENC | 3 | 59.7 s | 9194 | 170 | 453 % | 1.7 GB | 64 %, 100 % |
| Band work, same | NVENC | 4 | 59.0 s | 9194 | 172 | 461 % | 2.0 GB | 64 %, 78 % |
| Band work, same | libx264 | 3 | 67.3 s | 9194 | 149 | 727 % | 2.0 GB | 0 |
| Band work at 0.8x | NVENC | 3 | 76.3 s | 11492 | 165 | 457 % | 1.7 GB | 64 %, 100 % |
| Band work vertical at 60, Piano + Roll | NVENC | 3 | 114.4 s | 18387 | 169 | 520 % | 1.7 GB | 67 %, 85 % |

The libx264 rows were measured before the app moved to the LGPL encoders; they stay as the reference of the CPU path.

Frames per second is frames over the drawing and encoding step. NVENC adds about 280 MiB of VRAM and less than 12 % of the rest of the card.

Cost of each step on a band work with NVENC: preparing 0.15 s; audio alone 7.2 s at 1x and 17.4 s at 0.8x (19 sources), hidden behind the frames because it runs in parallel; drawing and encoding 54 s; joining 5 to 6 s (the AAC of the whole work). On the 30 s work: preparing 0.15 s, audio 0.3 s (1.9 s at 0.8x with transposition), frames 6.3 s (of which 1 to 2 s are starting the processes with Qt) and joining 0.5 s.

**Encoders compared** (the same 30 s 1080p30 export, viewers over a moving video, encoded from a lossless reference with the encoder's arguments of the app; LGPL FFmpeg 9.1, RTX 3070, CPU shared with other processes at load 11 to 13; VMAF and SSIM against the reference):

| Encoder | Format | Time | Size | VMAF | SSIM |
|---|---|---|---|---|---|
| NVENC (`h264_nvenc`) | H.264 | 5.4 s | 21.9 MB | 97.9 | 0.9936 |
| OpenH264 | H.264 | 7.9 s | 13.9 MB | 96.5 | 0.9901 |
| SVT-AV1 | AV1 | 5.0 s | 4.5 MB | 97.0 | 0.9919 |
| libx264 `veryfast` CRF 20 (before, GPL) | H.264 | 5.7 s | 8.5 MB | 96.8 | |

OpenH264 at 0.07 bits per pixel matches the old libx264 within 0.3 VMAF; at 0.05 it lost more than 1 point. SVT-AV1 at CRF 36 gives the same quality in a third of the OpenH264 size and in less time, so "Light (AV1)" costs nothing on the CPU. The Optimize proxy (720p, every frame a key frame): OpenH264 at 0.3 bits per pixel, 74.1 MB and VMAF 96.7 on the same 30 s, against 68.6 MB and 94.2 with libx264 CRF 18.

Optimization: a 1080p frame costs 3 to 6 ms per viewer in 1 thread (the first of each scene, 65 ms), so 2 processes draw 300 to 600 frames per second; the measured ceiling of the BGRA pipe to ffmpeg with NVENC is 185 frames per second (193 if ffmpeg converts to yuv420p first, 181 with libx264 `veryfast`), and the export reaches 170, 92 % of that ceiling. With 2, 3 or 4 processes the time is the same, so by default there are 2 (`MAX_FRAME_WORKERS`, and never more than one process per 4 threads): 360 MB less than with 3. What limits is passing 8.3 MB per frame through the pipe and the color conversion inside ffmpeg, not the CPU nor the GPU. Estimate: a work of N seconds at 30 frames per second takes about N x 30 / 170 + 6 s (a band work, 5 min, in 1 min: 5 times faster than real time); at 60 frames per second, double.

## High contrast

A theme variant in `ui/theme.py` (`HIGH_CONTRAST_TOKENS`), not a set of per-widget rules. `theme.apply_high_contrast(is_enabled)` overwrites the text, border and line tokens of the active theme in the same `QColor` objects (like `apply_palette`), wraps the data colors with `color_palettes.high_contrast_variant` (every color reaches 4.5:1 against the backgrounds, so it combines with the Colorblind palette), and emits `theme.palette_notifier.changed`, so the viewers, the style sheet and the caches redo themselves live. The style sheet reads `theme.focus_border_width()` (1 px, 3 px in high contrast). The note drawers call `gpu.add_note_outlines` first, which grows each note rectangle by `theme.note_outline_width()` and draws it in `NOTE_OUTLINE` behind the fill; without high contrast `outline_rects` returns nothing and the frame is the same as before.

It is chosen in Settings, General (shown when chosen, Cancel reverts it, saved on Save), with the "High contrast" action of the command palette, and applied at start-up from the early preferences. The video export carries the palette and high contrast of the moment (`--palette`, `--high-contrast`), because the drawing processes of the export did not load the user's preferences: before this, an exported video always used the Standard palette.

Test (`tests/test_high_contrast.py`): every text and line token reaches 7:1 against the 3 backgrounds in both themes and both palettes, and the data colors 4.5:1. The e2e (`tests/test_contrast_e2e.py`) checks that the colors each live viewer draws change with the palette and with high contrast, and that the roll gains outline shapes.

## Colorblind palette

The data colors (those that say something: right and left hand, each track and instrument family, the Compare layer) live in `ui/color_palettes.py` as two named palettes: `standard`
(the usual one) and `colorblind`, with the seven colors of Okabe and Ito (2008): orange E69F00, sky blue 56B4E9, bluish
green 009E73, yellow F0E442, blue 0072B2, vermilion D55E00 and reddish purple CC79A7. What does not fit in those seven
(backing vocals, the Other track and the generic ones) goes in a light pink and in grays separated by lightness.

`theme.apply_palette(name)` writes the palette into the theme colors **in the same object** (`QColor.setRgb`): everything
that kept the reference (tracks, families, hands, dimmed shades) changes without asking for it again, and it emits
`theme.palette_notifier.changed`. `WorkView.refresh_palette` listens to that signal and redoes what copied the color: the
keyboard's palette, the falling notes and the full-screen keyboards (it invalidates their drawing caches), the layers of the
viewers and the tablature, the statistics bar, the bars of the viewers, the Tracks panel, the lanes of the
multitrack and the strips of the docked mixer. It is chosen in Settings (it shows when chosen; Cancel reverts it; it is saved on
Save) or with the "Colorblind palette" action of the command palette, which also remembers it. When the app starts,
the saved one is applied.

Decisions: (1) each palette has a variant for the dark theme and another for the light one (see "Light and dark theme");
(2) `SUCCESS` and `DANGER` are also those of the notices, the playback cursor and the status icons: in the
colorblind palette they become bluish green and vermilion in the whole interface, not only in the viewers.
Test (`tests/test_color_palettes.py`): the Machado matrices (2009, severity 1.0) of protanopia, deuteranopia and
tritanopia, implemented with NumPy, simulate each color; in each group that is seen together (hands and hits, tracks,
drum pieces, families) every pair must have a ΔE76 of at least 12 in normal vision and in the 3 types, and each color
must contrast at least 3:1 (WCAG for graphics) with the backgrounds #1a1613 and #14100d. The e2e (`tests/test_color_palette_e2e.py`)
changes the palette with real keys and clicks on the window with a work open.

## Light and dark theme

The interface has two themes, dark (the usual one) and light, and the option of following the system, which is the default:
"Follow the system" reads `QStyleHints.colorScheme()` and changes on its own when the system goes from light to dark
(`colorSchemeChanged`); if the system says nothing, it stays dark.

A single model: `THEME_TOKENS` in `ui/theme.py` has each token with its dark value and its light value (surfaces,
texts, accent, the grid and the shadows of the viewers, the keyboard, the fingerboard, the drums, the lanes and the
ruler of the multitrack, the chord cells and the sections). The light values come from `semantic.light` of
`assets/brand/tokens/tokens.json`. Each viewer and each painter uses those objects (aliases, never copies), so
`theme.apply_theme(choice)` changes each color **in the same object** (`QColor.setRgba`), sets the variant of the data palette
that goes with the theme, rebuilds the Qt palette and the style sheet, repaints everything and emits
`theme.palette_notifier.changed`, the same signal as the data palette: `WorkView.refresh_palette` redoes what copied
a color. The style sheets of a widget of its own are bound with `theme.bind_style_sheet`, which rebuilds them with
that signal; `theme.style_label` does the same. The header logo uses `zapada-studio-light.svg` in light and
`zapada-studio-dark.svg` in dark; the window icon is always the mark.

Data colors in light: the accent as a fill is the brand's amber (with dark text on top), but as
text, focus border or checked icon `ACCENT_TEXT` is used, the dark amber A16002 (in dark it is the same amber). The
standard palette is darkened by lightness keeping the hue and the order among tracks, families and drum
pieces (`color_palettes.light_variant`); the colorblind one uses a table adjusted by hand within 20 degrees of hue of
each Okabe and Ito color (`COLORBLIND_LIGHT_COLORS`), because darkening each color separately brought pairs together in the
simulations. What sounds gets darker in light instead of lighter.

What does not change with the theme: the printed chord sheet and the PDF (white paper), the video export, the black
background of the video, the karaoke style (the user chooses it), the keyboard over the video in full screen and the
finger labels (they go on the colored note).

Tests: `tests/test_theme_model.py` (complete token table, change in the same object, resolution of the system and contrast
of text 4.5:1 and of graphics 3:1 in both themes), `tests/test_color_palettes.py` (each data color of both
palettes against the light paper) and `tests/test_theme_e2e.py` (Settings, Light, Save and back to Dark with real
clicks, and the viewers repainted without restarting).

Cost (measured on a 24-core desktop with the band test work, 14 tracks): changing the palette with the work open takes 40 to 50 ms of CPU on the interface thread (almost all of it is rebuilding the rows of the Tracks panel and the lanes; the colors are about 40 writes to objects that already exist), without background work nor GPU. The RAM peak went up about 3 MB per change in the test. At startup the saved palette is applied in less than 1 ms.

## Chord sheet

A non-modal window with the lyrics of the work in verses and the chord written over the syllable where it changes. It opens with `Ctrl+Shift+C` or from the palette ("Show the chord sheet"), and stays open while practicing; closing the work closes it. It is built with what the work already has (`analysis/chords.json`, `analysis/structure.json`, `lyrics/lyrics.json` and the bar grid of `score/*.tempo.json`); it writes no files in the work folder, so `docs/formats.md` does not change.

- **Placement** (`chords/sheet.py`, without Qt). A chord goes over the syllable that contains its change; if the change falls in a gap between syllables, over the next one. Several changes within a word each stay on their syllable; two or more within the same syllable are written together (`[C][G]`). The chord that was already sounding when the verse starts goes at the beginning. A gap without lyrics of 4 s or more with chords, and the whole work if there are no lyrics, come out as rows of 4 bars (`| C | C Am | F | G |`); without a beat grid the bars are a fixed 2 s. Each row stays in the section where it starts and never crosses the start of another.
- **How they are written**: it follows the transposition of the work (the controller), the style (names, degrees or both) and Simplify, and it syncs with the note viewers and the multitrack view (changing one changes the others and it is saved in `view.json` as always). The capo belongs to the sheet (it is not saved): with the capo on fret N the chords come out as the shapes to play and the title says the real key. Right click on the capo selector, the style selector or Simplify goes back to the default value.
- **It follows playback**: every 100 ms it highlights the verse that is sounding and, when it changes, brings it into view; it does nothing while the verse is the same.
- **Export**: PDF (A4, 15 mm margin, black on white, a row of chords is not separated from the lyrics below it), plain text (chords over the lyrics with spaces), ChordPro (`{title}`, `{key}`, `{capo}`, `{start_of_verse/chorus/bridge: Name}`, `{comment}` for the other sections and `{start_of_grid}` for the bars) and Print with the system dialog. An error when writing is shown in the window, it is not propagated.
- **Tests**: `tests/test_chord_sheet.py` (placement, sections, bars, ChordPro and text) and `tests/test_chord_sheet_e2e.py` (opening by action and palette, transposing, capo, style and Simplify with left and right click, highlighted verse, exporting PDF, text and ChordPro reading the files, cancelling, destination without permission, closing the work).

**Measured cost** (`scripts/measure-chord-sheet.py`, a synthetic work of 306 s with 48 verses of 8 syllables, 153 chords and 153 bars, 900 x 700 window offscreen, median of 20 runs): building the sheet 2.6 ms (p95 3.9), laying out the rows 1.9 ms, painting a frame 2.9 ms (p95 7.7), plain text and ChordPro 0.55 ms each, exporting the PDF (107 rows, 15 KB) 71 ms (p95 81). Following playback costs nothing measurable while the verse does not change (a binary search every 100 ms). The whole measurement spent 0.39 s of CPU; the RAM goes up about 45 MB over the app without the window (peak 280 MB against 235 MB), almost all of it Qt widgets. No GPU, no background processes and no models: with the window closed the cost is zero.

## Jobs panel

Everything that runs in the background (importing, transcribing audio, analyzing, score, importing a score) is a job with its real progress bar. The commands report their progress with the progress protocol (`docs/formats.md`); when a step cannot know its total, its bar is an indeterminate sweep, never an invented fraction.

**Opening and closing.** The jobs button of the header (or `Ctrl+J`, or the command palette) shows or hides the panel, at the bottom of the window. The button carries the number of jobs in progress, a ring with the overall progress and a red dot if something failed that has not been seen yet. Its title bar carries an X to close it, like every panel that can be hidden (video, keyboard, notes and sidebar have their own at the top right, with the tooltip "Hide ..." and the shortcut; it does the same as its switch in the header and does not appear in full screen; in the video it is shown next to the full screen button on hover). Whether the panel was left open and its height are remembered. Queuing a job does not open the panel: the jobs button of the header shows the new count. When a job finishes or fails with the panel hidden, a notice appears at the bottom right ("Job finished: ..." or "Job failed: ..."); the error notice brings "Show details", which opens the panel on that job with its log. With the panel in view there are no notices, because it is seen right there.

**Indicator in the top bar.** While there are jobs queued or running, the header (that of the library and that of the work view, it is the same) shows to the left of the jobs button a compact pill with the short name of the job as a gerund ("Transcribing Winds"), the overall percentage, a thin bar and "+N" if more are waiting (`job_indicator.py`, names in `step_labels.py`). A click opens the jobs panel. When the job finishes it disappears; if it fails it stays red with the reason, next to an X to dismiss it, until it is dismissed or the panel is opened (if other jobs are running, it shows those and the failure waits until the queue empties). It uses the same progress as the panel (`Job.overall_fraction`) and updates through the signals of the queue, without a timer; the bar is only repainted when the whole percentage changes. 1-line tooltips, translated into every interface language.

The panel is a single column, "Steps of this work" (`jobs_panel.py` and `pipeline_view.py`), on the open work or the one chosen with "Show steps" in the library. At the top it carries the title of the work and "Complete missing steps" (hidden if nothing is missing); the tooltip says which ones go or what prevents it, and it does not redo steps that are done or outdated. If other works have something running or queued, a strip "Also running: <work> · <step> 40%" lists them, and a click on one switches the panel to that work. Each step has a single name across the whole product (`step_labels.py`).

Each row shows a status icon, the name of the step, a status line and an action button; the bar appears in the row only while the step runs. A click on the row unfolds it: substeps with their progress, the translated error if it failed, what the last run did and the full log with "Download log".

The jobs that are requested from the open work and are not pipeline steps ("Optimize the mix", the `mix-proxy` job of the Tracks panel, "Transcribe a part", the `transcribe-track` job of the Part menu, and "Export video", the `export-video` job of the Work panel) have their row at the end of the list (`pipeline.ON_DEMAND_STAGES`, the same list the queue uses to know what each one waits for; the list also holds `export-audio`, `export-score` and `export-work`): it appears once the queue has had one of that work, with its progress, its log and "Cancel" while it runs; when it finishes it stays with its status ("Done ...", or "Failed: ..." with the log) and without a button, because it is requested again from where it was requested.

| Status | Line of the row |
| --- | --- |
| Done | "Done <when> in <duration>" and the files it produced. |
| Outdated | "Outdated: <file> changed after it". |
| Not run | The output is missing; the "Run" button (disabled with the tooltip "Needs ... first" if a dependency is missing). |
| Running or Queued | "Running 40%" with the bar, or "Queued"; "Cancel" button. |
| Running, no news | "Running 40% · on CPU (slower) · Still working, no news for 2:10": see "A step that goes quiet". |
| Failed | "Failed: <error>" with "Retry", "Report a problem" and the log. |

**A step that goes quiet** (`Job.is_stalled`, `STALL_THRESHOLD_SECONDS` = 120 s in `jobs.py`). Every long step reports progress per block of work (the separation of "other instruments", for example, after each 20 s block of audio, on the GPU and on the CPU), and any line a process prints also counts as news. A running step that has sent nothing for 120 s says so on its own line under the status line (word-wrapped, the row grows, never elided), "Still working, no news for 2:10", followed by the concrete reason (`describe_stall`, texts in `app/tasks/stall_reasons.py`). The reason is the last `phase` the step announced (docs/formats.md): "Loading BS-Roformer-SW (0.7 GB) into the graphics card. This can take a minute the first time.", "Waiting for 3.0 GB of free graphics memory (1.2 GB free now); another app is using it...", "Starting the download of ..."; without a phase, what the step is by its id, its processor and its subject ("Transcribing the 4-string bass on the processor. A long track takes minutes between updates.", "Separating on the processor is slow, it keeps going", encoding, downloading, reading a score, saving files...). Only an unknown step says "Some steps go quiet for minutes, wait or report it". The "Report a problem" button stays right below. The time since its last news counts up each second (the 1 Hz tick of the panel). The threshold is above the slowest block measured on a CPU (a 20 s block of the Mega took 90 s on 4 threads), so a slow but healthy step is not flagged; the notice does not say the step is stuck (it cannot know), only that it is alive and how long it has been silent. It disappears with the next news, and it is not shown while the step is being cancelled.

**Report a problem from a step.** A step that failed, or one that is running and silent as above, shows a "Report a problem" button in its row (`ReportJobProblemButton`, below the status line, next to the memory-error fallbacks when there are any). It opens the same dialog as the palette action (see "Report a problem") with the step attached: the dialog's diagnostics gain a `job` section with the stage, the step id, the engine that runs it (`engines.STAGE_ENGINES`; `app` for the steps that run in the app's process), the processor it reported (`cpu`, `gpu`, or `unknown`), its state (`failed`, `cancelled`, `stalled`), the error code, the exit code, the seconds without news and the last 40 lines (4000 characters at most) of its output. It is anonymized like the rest (home becomes `~`, the user name `<user>`), is shown in full under "See what is sent" and goes only if "Attach technical information" is checked. Logic: `problem_report.build_job_context` (without Qt) and `app/tasks/job_context.py`.

Actions of each step:

- **Run**: runs a step that is not done. Import score asks for the score file.
- **Redo**: on a step that is done or outdated. Before queuing it, it shows in the same row what is replaced and asks to confirm. What is replaced is copied first to `Transcription/backups/<date>-<step>/`; when redoing the import, the video and the audio are downloaded again from the source without a copy.
- **Cancel**: on a step queued or running.
- **Complete missing steps**: queues in order the missing steps whose dependencies are done, in a single group. A missing step whose input is outdated (for example the notes of the tracks while the curation was made by an older version) is not offered alone, which would run on the old input and leave it missing: the outdated inputs are queued first, in pipeline order (`pipeline.plan_remaining`), so the button converges and disappears once the work is complete. If a step of the group fails, those that depend on it are cancelled.

Each action that queues (run, redo, complete, generate the score, import the PDF) opens the same progress dialog (see "Progress dialog").

The dependencies live in a single place (`src/zapada/works/pipeline.py`): separating the instruments, transcribing the audio, analyzing, the beats, the chords and importing a score need the import; the curation needs the first separation; the vocals, the drums and the others need the curation; the lyrics need the vocals; the spectrograms of the separated tracks need the curation; the transcription of the tracks and of the piano stem need the whole separation; the structure needs the chords; the score needs the audio or the tracks transcription.

**Parallel queue** (`jobs.py`). The queue runs several jobs at once according to the resource each step uses (`pipeline.Resource`): in Manual mode up to the slots of Settings (1 for AI and 3 for CPU by default); in Automatic mode (`resource_budget.py`) the first job of each resource always starts and the next ones come in while the real free VRAM (`nvidia-smi`), the available RAM and the physical cores are enough for the measured cost of the step (table of "Resources per step"), reserving for each running step, for its whole run, the rest of its expected peak (its peak minus its own sampled use; a step not sampled yet keeps its whole peak for its first 45 s), so a step that uses little now and more later (the lyrics between Whisper and the alignment, the Mega between passes) never leaves that memory to a step admitted after it. Always respecting the dependencies. A job waits while there is an earlier one of the same step or of a step it depends on (or that depends on it) in the same work; jobs without a work run one at a time. The CPU steps run beside the AI ones (also of the same work, when their inputs are ready) at a lower priority (`ZAPADA_LOW_PRIORITY`, `nice` +10 on Linux and macOS, BELOW_NORMAL on Windows), so the interface and the GPU steps go first. At most 2 disk-heavy steps run at once (`resource_budget.DISK_HEAVY_STAGES`: `fetch`, `analyze-tracks` and `separate-others`). Exception: analyzing does not wait for a fetch that already announced the `audio` milestone (docs/formats.md). If that fetch fails after the milestone, the audio steps go on; if it fails before, those that depended on it are cancelled. Cancel, retry, redo and "Complete missing steps" work the same, job by job.

**Grouped rows.** The panel and the import dialog show grouped steps (`step_groups.py`, with the texts in `step_labels.py`): "Download" (metadata, video, audio, audio-wav and merge; a bar of bytes of the two downloads together), "Prepare the video" (proxy and thumbnail; if the proxy cannot be made the row says so, "The playback proxy could not be made: playing the original video", instead of failing), "Read the file" for local files, "Read the score" for scores, "Transcribe audio", and "Spectrogram of the mix". "Save the work file" is internal and does not appear. In the panel each group unfolds with an arrow to see its steps; a step that fails leaves its error in the row of its group. Several groups can show as in progress at once.
The state of each work comes from the steps above and from its log.

## Searching YouTube to import

**Search YouTube.** The "New work" dialog carries a search box (`import_search.ImportSearchPanel`; also the "Search YouTube to import" action of the palette, which opens the dialog with the cursor there). It runs `yt-dlp ytsearch10:<text> --flat-playlist --dump-json` (`works/media_listing.py`): without an account or an API key, and the only thing that leaves the machine is the typed text (no audio is uploaded anywhere). Each result shows a thumbnail (downloaded separately, only `http` and `https`, in the background), title, channel and duration; a click on a row chooses it, and "OK" creates one work from it (the typed name rules, or else the result's title). A fixed notice says that whoever downloads is responsible for having the rights to what they download.

**One song at a time.** A work is created from one song. A link to a list of songs is refused with the message "Only one song at a time can be imported" (code `collection-unsupported`): a Spotify album or playlist and a YouTube link that names a list and no video (`/playlist?list=...`) are recognized from the text of the link (`media.classify_url`); any other site whose link turns out to be a list is refused when its metadata is read (`media_download.fetch_metadata`). A video link that also carries a list parameter imports only that video (`--no-playlist`).

**Artist and cover.** The artist comes from the yt-dlp metadata (`artist`, or `artists`; the title is `track` if it exists) and is saved in `work.json` (docs/formats.md); the "Edit..." dialog of the card changes it. The card shows "Artist · type" and the library search also finds it. In an audio work brought from a URL, the thumbnail is the site's cover; if it cannot be downloaded, the import goes on without a cover.

**Measured cost (a 24-core desktop on a residential connection).** A 10-result search takes 1.5 s and 60 MB of maximum memory (it includes starting Python and importing yt-dlp; it does not use the GPU or leave models loaded). The thumbnails download in parallel (one task per result, a few KB each).

## Full screen

`F11`, the fullscreen button of the header, double click on the video or the button that appears in the top right corner of the video on hover (it goes away by itself after 2.5 s still); `Esc` exits. The header, the sidebar, the multitrack, the mixer and the jobs panel are hidden (the jobs panel comes back on exit if it was open), and the video panel fills the screen:

- **From the multitrack** (no viewer open): the video alone.
- **From a viewer** (a part open, or a work of 1 instrument): the video with the viewers over its bottom part (42 % of the height, above the band of the keyboard over the video). The overlay is on each time full screen starts and the "Viewer" chip of the full screen bar turns it off and on; turned on from the multitrack, it opens the part of the top viewer (without viewers, the Viewer menu).

At the bottom, over the video, the full screen controls (`fullscreen_bar.py`): a bar of chips and, below it, the transport. They hide (together with the cursor) after 2.5 s without moving the mouse while it plays and come back when it moves. The chips:

- **Viewer**: the viewers over the video, on or off.
- **Part**: the Part menu of the top viewer.
- **Choose viewer**: the Viewer menu of the top viewer.
- **View as**: the View as menu of the top viewer (only when its part is a pitched instrument).
- **Floating keyboard**: the floating keyboard on or off; off, the keyboard goes back to the placement it had before. Over a viewer that already draws a keyboard (the piano with its keyboard or, in scroll mode, its roll, and the roll with its column of keys) it starts off, whatever the setting says, so 2 keyboards never hide each other; the chip turns it on for that full screen. With a viewer over the video the panel stays above it: its default place rests on the top of the viewer and dragging or resizing never takes it over the viewer.

Part, Choose viewer and View as bring the viewers over the video first if they were not there. At the right end of the transport, the keyboard button chooses where the keyboard goes (also from the command palette, and `K` moves to the next one), and it is remembered:

- **Hidden**: no keyboard.
- **Over the video keys**: only the lit keys, drawn in the bottom band of the video.
- **Separate (floating)**: a separate translucent panel with a piano of its own that only lights keys, to see at the same time the keyboard of the video with the hands (fingering) intact. It starts centered above the keyboard of the video, at 60 % of the width. It is dragged from anywhere, resized from edges and corners, and snaps to the edges (at 0 px, without margin) and to the center of the screen; it can go from edge to edge and grow in height up to half its width. With the mouse over it the handle, back to the default place and close (which switches it to Hidden) appear. Position and size are saved as a fraction of the screen.
- **Below the video**: the full keyboard below the video (with the viewer overlay off, the viewers go below the video too).

The video widget does not move between the panel and full screen (only its panel changes size), so playback does not restart and the video stays in sync with the mixer clock.

All the shortcuts work.

## Right click to go back to the default value

Right click on any control with a value returns it to its default value, by the same path as a change by the user (it is saved, the change is heard or seen). In compound controls it works anywhere, also on their buttons and their slider, and in the numeric boxes it replaces the copy and paste menu. Each tooltip ends with the line "Right click: reset to ...". The logic is in `reset_default.py`; the default values live where they already were (`player/controller.py`, `zapada/works/view_state.py`, `player/practice.py`).

| Control | Goes back to |
|---|---|
| Colors (Settings) | Standard |
| Speed (slider, buttons and value) | 100 % (the left click on the value still does the same) |
| Transposition | 0 (like `Ctrl+0`) |
| Volume | 100 % |
| What is heard | Original |
| Notes switch | visible |
| Fingers (Piano viewer) | hidden |
| Spectrogram opacity | 75 % |
| Lookahead of the falling notes | that of Settings (4 s if not changed) |
| Notes view | Scroll |
| Notes statistics bar | visible |
| Practice: starting speed, increase and repetitions | 50 %, 10 % and 3 |
| Fine tuning: cents and reference A (each stepper; on the chip, both) | 0 cents and A = 440 Hz |
| Tuner: reference A | 440 Hz |
| Settings: Input latency | not calibrated |
| Settings: Falling notes lookahead | 4 s |
| Settings: Parallel jobs and their manual slots | Automatic, 1 AI job and 3 CPU jobs |
| Fingering viewers: entry | that of the part or the suggested one |
| Fingering viewers: Written or Concert | Written |
| Button accordion viewer: system and rows | C and 5 rows |
| Button viewers: rings | off |
| Harmonica viewer: key | the suggested one (Auto) |
| String viewers: instrument and tuning | the part's entry (or the viewer's) and its first tuning |
| String viewers: capo and position | no capo, automatic position |
| String viewers: fingers, notes or intervals | fingers |
| Ukulele viewer: lane and pattern | strumming, suggested pattern |
| String viewers: compact | off |
| Multitrack: height of the lanes | 56 px |
| Multitrack: zoom in and out | the whole work |
| Multitrack: Follow playhead | on |
| Multitrack: M, S and volume of each lane | off and 100 % |
| Multitrack: I play of each lane | off |
| Export video: orientation, frames per second, layout, viewers band, viewers, format, watermark, range and destination | Landscape, 30, Over the video (Viewers only without video), Bottom and Medium, the stage viewers, Compatible (H.264), on, whole work and `<Movies>/<work>.mp4` |
| Metronome strip: volume and M | 80 % and not muted |
| Practice: count-in and fixed tempo of the click | Off and Auto (the tempo of the work) |
| Work panel: lyrics language | Detect automatically (removes `lyrics_language` from `work.json`) |
| Work panel: state of the lyrics source | the Whisper lyrics (it asks first if there are corrections) |

The time, the progress bar and the A and B points of the loop do not have it (there is no meaningful default value), and the floating panel of the keyboard and the keyboard strip keep their own right click menu.

## Interface conventions

Names, order and states of the controls.
### Transport and playing tools

- **Playing tools in the transport** (`player/practice_tools.py`, connected in `work/work_practice_tools.py`): between the transposition and the loop there are 3 controls with their label: **Metronome** (split chip: the chip turns it on and the arrow opens fixed tempo, Auto by default, and volume; right click turns it off), **Count-in** (cycles off, 1 and 2 bars; right click turns it off) and **Tuner** (needle icon; opens the tuner screen, `Ctrl+T`). The 3 never go to the "..." menu. With less width the transport compacts in order, each step only if the previous one is not enough: without the speed slider, Original/MIDI in a drop-down menu, tuning only with the cents, without the 5 s jumps, labels to icon only from right to left (Tuner, Count-in, which keeps its number, Metronome) and, only then, A/B and volume in a "..." menu. If something cannot be done, the control stays dim but clickable: the tooltip and a small window say why and offer the fix (without separated tracks, "Separate instruments"; without tempo, "Fixed tempo" at 120 bpm).
- The **fine tuning** marks its chip with the accent color and keeps its text (for example "+12¢ 432") whenever it is not the default, even in the compact levels.

### Practice panel

- Order by frequency of use: METRONOME AND COUNT-IN and PROGRESSIVE PRACTICE, without gaps. Both are seen at 1500x900 without scrolling.
- A single switch style (the same as Play along): Metronome and Include the audio (the latter in the Export panel). Clicking the label also changes it; right click returns it to its value.
- The count-in is a 3-option control (Off, 1 bar, 2 bars). Right click turns it off.
- If the metronome cannot sound, it says why and brings the button that fixes it: "Separate instruments" (without tracks) or the instruction to mark the bars (without tempo).
- Empty labels leave no gaps.

### Work panel and annotations

- The chords and the sections are the "Work out the chords" and "Find verses and choruses" rows of Steps; "Chord sheet..." sits in the Export panel.
- The Export panel (`work/export_panel.py`) is one column of full-width buttons with icons, each with its tooltip: Video..., Audio..., MIDI..., Score... (the Export score dialog), Chord sheet... and Work package..., with the "Include the audio" switch right below. The Work panel keeps STEPS, LYRICS (language, source and "Edit lyrics..." under a single title) and SCORE (Import score..., Tempo..., Convert to project...).
- Lyrics: a row with "Edit lyrics..." and the "Other source" menu (LRCLIB, paste, open .lrc and back to Whisper). What cannot be done stays off with the reason in the tooltip.
- The annotation dialog carries the title "Annotation at <position>" and the tooltip of "Add here" shows the shortcut.

### Chord sheet, multitrack and score

- The chord sheet carries a footer "Zapada Studio" in the PDF, in the print and in the plain text (not in ChordPro). The keys are written in the interface language ("C major") and without a capo it says "No capo". With the sheet empty, the "Read the chords from the audio" button queues the reading. "Suggest capo" works even without chords: it reads them from the audio and, when it finishes, sets the suggested capo.
- The ruler of the multitrack always shows the Chords and Sections rows when the work has audio. Empty, each one brings a drawn button ("+ Read chords from the audio", "+ Find the sections") and, while the job runs, it says "Reading chords... N %" or "Finding sections... N %".
- The Chords label in the corner opens a menu: source (Audio or Notes), written as (Names, Degrees or Both), Simplify, Read again and Chord sheet. Right click goes back to audio, names and not simplified. The Sections label opens "Find again".
- The annotations are read on the ruler: a mark of row height with the first words, a tooltip with the text and the author, and a translucent stretch for the ranges. Right click on the ruler: "Add an annotation here" (snapped to the bar).
- In the score, the "Sync" chip (with Pages or Strip) turns on the sync mode; its menu has "Build from the beats", "Mark the next measure" and "Clear the anchors", and shows how many anchors there are. Right click on the chip turns it off. The bar compacts by levels (icons only, then zoom and key to the More menu) and does not widen the window.
- In Notes, the chords' "Simplify" is a chip that turns on and off.

### Dialogs, docked mixer, Settings, library and import

- **Equalizer.** The EQ button of each track opens a small anchored window with the 5 knobs across, with their name and their value readable, and a "Flat" button. The EQ button stays highlighted while any band is not flat; right click on the button returns all of them to flat. It closes when clicking outside.
- **Docked mixer.** It adds the columns "Metronome" (switch, M and volume, the same as in the Practice tab).
- **Track names.** Export audio, the mixer, Play along, the Part menu, the annotations, the dialogs and the viewers show the name in the person's language ("Lead vocals", "Other", "Piano") and never the raw identifier (`lead_vocals`, `piano-stem`). Every name comes from a single table, `data_names.track_name` (the separated tracks, the catalog heads and instruments; a curated unit by its own name). The exported files carry the same names: an audio track is `<name> - Lead vocals.wav` and the MIDI tracks are named like the parts of the Part menu.
- **Export video and audio.** Wider, without cut texts; the full output path is in the tooltip. "Loop A-B" explains why it is off (mark a loop with L).
- **Lyrics.** Search on LRCLIB brings the title and the artist of the work (if there is no artist, the channel), shows a title and a help text, and the list only appears after searching. The lyrics editor says which work it belongs to.
- **Calibrate the latency by tapping.** "Use this value" saves the latency in the settings without going through Save in Settings.
- **Tuner.** Title and microphone in use.
- **Settings.** Grouped in GENERAL, LIBRARY, NOTES AND VIEW, TRANSCRIPTION AND JOBS, INSTRUMENT SOUNDS and MICROPHONE AND LATENCY. Choices of 2 to 4 options are segmented controls (Theme, Colors, Updates, Keyboard in fullscreen, Transcription processor, Separation quality: Fast, Balanced or Maximum; Parallel jobs), numbers are sliders with their value written at the right (falling notes lookahead in tenths of a second, CPU threads where 0 reads "All", and the manual AI and CPU job slots), and the long lists (Language, Default notes source, Microphone) stay combos. The saved keys and formats are the same as before. Every setting has a subtle help line under its control saying in plain words what it does; right click on a control still returns it to its default. The dialog never asks for more width than 640 px or the screen's available width: the scroll area has no horizontal bar, labels wrap, a field too wide for its row drops under its label, and a segmented control that does not fit becomes a drop-down menu (`SegmentedControl.options_width`). `tests/test_settings_dialog_e2e.py` clicks every changed control and checks at 900 and 640 px that no control leaves the dialog.
- **New work.** A single field: "Search YouTube or paste a URL". A URL is used as is; a text is searched. On opening, the focus is in the field. A click on a results row chooses it. The OK button is enabled when there is a URL or a chosen result and, otherwise, it explains what is missing. The library button (Ctrl+N) is called "New work".
- **Empty library.** It shows 2 buttons: "New work" and "Open local file".

### Viewer chips and on-screen keyboard

- **Fingers** (bar of the Piano viewer): without any note with a hand assigned the chip stays disabled and the tooltip explains why (select notes and press 1 for the left or 2 for the right); it is enabled only when hands are assigned.
- **My voice** (voice viewer): with the notes in Scroll or Falling the chip looks off and the tooltip says that My voice is drawn over the bars; a click switches the viewer back to Bars and turns it on. With only Karaoke the tooltip asks to choose Roll or Both. It is the last chip to go to icon only when the bar narrows.

## Keyboard shortcuts

All the actions are in the command palette (`Ctrl+K`), with search; those that have no key are used from there or from their buttons. `F1` shows this table in the app. The tooltips of the buttons include the shortcut. In the library only the global ones work (Ctrl+N, Ctrl+O, F5, Ctrl+B, Ctrl+J, Ctrl+K, Ctrl+T, Ctrl+,, F1, Ctrl+Q); the arrows and Enter are kept for the grid.

### Editing

There is no menu bar: the Edit group lives in the palette (`Ctrl+K`) and in this table.

| Action | Name in the interface | Key |
| --- | --- | --- |
| Undo the last change (hands or mixer) | Undo | `Ctrl+Z` |
| Redo | Redo | `Ctrl+Shift+Z` or `Ctrl+Y` |

### Playback

| Action | Name in the interface | Key |
| --- | --- | --- |
| Play / pause | Play / pause | `Space` |
| Back 5 s | Back 5 s | `Left` |
| Forward 5 s | Forward 5 s | `Right` |
| Back 1 s | Back 1 s | `Shift+Left` |
| Forward 1 s | Forward 1 s | `Shift+Right` |
| Back 30 s | Back 30 s | `Ctrl+Left` |
| Forward 30 s | Forward 30 s | `Ctrl+Right` |
| Previous frame | Previous frame | `,` |
| Next frame | Next frame | `.` |
| Speed 5% lower | Speed down 5% | `[` |
| Speed 5% higher | Speed up 5% | `]` |
| Speed 100% | Speed 100% | `\` |
| Transpose up a semitone | Transpose up a semitone | `Up` |
| Transpose down a semitone | Transpose down a semitone | `Down` |
| Remove the transposition | Remove transposition | `Ctrl+0` |
| Reset fine tuning | Reset fine tuning | `Ctrl+Shift+0` |
| Go to the start | Go to start | `Home` |
| Go to the end | Go to end | `End` |
| Listen: all original or all MIDI | Listen: all original or all MIDI | `A` |
| Mute or unmute | Mute or unmute | `Ctrl+M` |

### Markers and loops

| Action | Name in the interface | Key |
| --- | --- | --- |
| Add marker here | Add marker here | `M` |
| Add named marker | Add named marker | `Shift+M` |
| Add an annotation here | Add an annotation here | `Ctrl+Shift+M`, palette (Ctrl+K), button of the Annotations panel |
| Mark the first beat of a bar | Mark the first beat of a bar | `B` |
| Undo the last marked bar | Undo the last marked bar | `Shift+B` |
| Clear all marked bars | Clear all marked bars | `Ctrl+Shift+B` |
| Mark the next measure of the score sync | Mark the next measure of the score sync | `D` |
| Previous marker | Previous marker | `PgUp` |
| Next marker | Next marker | `PgDown` |
| Loop: set A, set B, clear | Loop: set A, set B, clear | `L` |
| Save the current loop with a name | Save the current loop with a name | `Shift+L` |
| Clear the current loop | Clear the current loop | `Ctrl+L` |

### Practice

The Practice group of the palette and of the shortcuts guide gathers the metronome, the count-in, the progressive practice, My voice, the tuner and the calibrations. The piano fingers are in the View group.

| Action | Name in the interface | Key |
| --- | --- | --- |
| Metronome: on or off | Metronome: on or off | `Shift+K` |
| Count-in: none, 1 or 2 bars | Count-in: none, 1 or 2 bars | `Ctrl+Shift+K` |
| Start or stop progressive practice | Start or stop progressive practice | `P` |
| My voice: on or off | My voice: on or off | palette (Ctrl+K) |
| Tuner | Tuner | `Ctrl+T` |
| Calibrate the input latency | Calibrate the input latency | palette (Ctrl+K) |
| Calibrate the input latency by tapping | Calibrate the input latency by tapping | palette (Ctrl+K) |

### Tracks and Play along

| Action | Name in the interface | Key |
| --- | --- | --- |
| Play along: on or off | Play along: on or off | `Y` |
| Choose my part for Play along | Choose my part for Play along | palette (Ctrl+K) |
| Mix: all tracks | Mix: all tracks | palette (Ctrl+K) |
| Mix: without my part | Mix: without my part | palette (Ctrl+K) |
| Mix: only my part | Mix: only my part | palette (Ctrl+K) |
| Optimize the mix | Optimize the mix | palette (Ctrl+K) |
| Undo the last mixer change | Undo the last mixer change | palette (Ctrl+K) |
| Redo the mixer change | Redo the mixer change | palette (Ctrl+K) |

Inside the Play along panel, `1` to `6` choose the track with that number and `Y` turns the switch on or off (outside the panel, `1` and `2` move notes between hands).

### Naming the family tracks

A track that stayed as a whole family ("Winds", "Strings", "Bowed strings", "Brass", never a family with children) can sound like one instrument. EfficientAT `mn10_as` (the model that already tells drum kit from percussion; no new model) listens to the track in `separate-others`, right after the Mega, because the family heads exist only from there; the scores are saved in `curation.json` (`naming`) and the Tracks panel asks, it never renames by itself:

> Winds. It sounds like: Saxophone. Name this track Saxophone? **Yes** / **No** / **Choose another**

- **Yes** is an `answer` decision, the same as picking an instrument by hand: the unit takes the name and the first catalog entry of that head (`saxophone` gives Alto saxophone), so the engine and the viewer follow. **No** is a `decline` and the question is not asked again. **Choose another** lists the instruments of the family (Winds: flute, oboe, clarinet, bassoon, saxophone, trumpet, French horn, trombone, tuba...) and answers with the one picked. The same decisions are in the command palette.
- **When it asks:** the instrument with the highest score is under the track's family in the taxonomy (a Winds track is never offered a violin) and its score reaches **0.79** (`track_naming.SUGGESTION_MIN_CONFIDENCE`). Score: per 10 s window, the highest sigmoid of the AudioSet classes of each label divided by the sum over the 29 labels, averaged over the windows that sound (the first 60 s, within 20 dB of the loudest and above -60 dBFS, at most 12), the same normalization as the measurement (URMP, 44 pieces, 149 clean and 156 separated parts, branch `feat/track-naming`). Viola, oboe, bassoon and tuba have no AudioSet class, so they are never suggested (they stay in Choose another).
- **Why 0.79.** From that measurement (EfficientAT): the threshold that gave 90 % precision was 0.65 on the clean tracks (149 parts, 64.4 % covered), 0.79 on the tracks as the app's own separation leaves them (156 parts, 29.5 % covered) and 0.89 on the 23 parts that only have a family name (8.7 %, 2 parts). The app listens to separated tracks, so 0.65 would promise a precision it does not have; 0.79 is the separated one. The 23 family-only parts were not measured on their own at 0.79: there it is a threshold that keeps the share of wrong questions near 1 in 10 on separated music, not a promise about those tracks; the answer is always the user's, and 0.89 is the number to use if the question turns out to be asked wrongly too often. Saxophones are the weak case: URMP's saxophones come out of the Mega as clarinets, and EfficientAT agrees (1 of 14 separated saxophones named).
- **Check with the real model.** A 16-note phrase per instrument rendered with the app's own sample libraries (MTG alto sax, VSCO 2 CE trumpet and solo violin), scored on CPU with `mn10_as`: violin 0.97 (suggested), trumpet 0.40 (trumpet first, harmonica 0.32: no question), alto sax 0.68 clarinet and 0.20 saxophone (no question). The rule asks only when it is sure; a lone sampled phrase is harder than real music, so these are lower bounds.
- **Cost:** 2.1 s to load the model and about 0.35 s per family track on the CPU, inside the same step that already runs the Mega.
- **With the split:** a family in which the separation found 2 or more instruments is offered **Split into instruments** instead (see the Tracks panel), never a name; the name is asked only of a family heard as a single instrument, so the 2 cards never stack on one track. Once split, each instrument is a track of its own with its own name.

### View

| Action | Name in the interface | Key |
| --- | --- | --- |
| Show or hide the video | Show or hide the video | `Ctrl+1` |
| Show or hide the keyboard | Show or hide the keyboard | `Ctrl+2` |
| Show or hide the notes | Show or hide the notes | `Ctrl+3` |
| Show or hide the staff | Show or hide the staff | `Ctrl+5` |
| Fingers on the piano: on or off | Fingers on the piano: on or off | palette (Ctrl+K) |
| Choose the viewer | Choose the viewer | `Ctrl+6` |
| Split the stage in 2 viewers | Split the stage in 2 viewers | `Ctrl+7` |
| Choose the part to see | Choose the part to see | `Ctrl+8` |
| Back to my part | Back to my part | palette (Ctrl+K) |
| Multitrack: back to all the parts | Multitrack: back to all the parts | `Ctrl+Shift+8`, `Esc` with a part open, palette (Ctrl+K) |
| Multitrack: open the selected part | Multitrack: open the selected part | `Ctrl+Shift+9`, palette (Ctrl+K) |
| Multitrack: follow the playhead | Multitrack: follow the playhead | palette (Ctrl+K) |
| Show or hide the mixer | Show or hide the mixer | `Ctrl+Alt+M`, Mixer button of the multitrack, palette (Ctrl+K) |
| Mixer: maximize or restore | Mixer: maximize or restore | button of the mixer, palette (Ctrl+K) |
| Multitrack: see the whole work | Multitrack: see the whole work | palette (Ctrl+K) |
| Compact string viewers: only the neck | Compact string viewers: only the neck | palette (Ctrl+K) |
| Part notes: more sensitive (more notes) | Part notes: more sensitive (more notes) | palette (Ctrl+K) |
| Part notes: stricter (fewer notes) | Part notes: stricter (fewer notes) | palette (Ctrl+K) |
| Part notes: default sensitivity | Part notes: default sensitivity | palette (Ctrl+K) |
| Part notes: choose the engine | Part notes: choose the engine | palette (Ctrl+K) |
| Show or hide the karaoke | Show or hide the karaoke | `Ctrl+9` |
| Voice viewer: roll with keyboard | Voice viewer: roll with keyboard | palette (Ctrl+K) |
| Voice viewer: karaoke lyrics | Voice viewer: karaoke lyrics | palette (Ctrl+K) |
| Voice viewer: roll and karaoke | Voice viewer: roll and karaoke | palette (Ctrl+K) |
| Show or hide the rings over the buttons of the button viewers | Button viewers: rings over the buttons | palette (Ctrl+K) |
| Button accordion: C system | Button accordion: system C | palette (Ctrl+K) |
| Button accordion: B system | Button accordion: system B | palette (Ctrl+K) |
| Button accordion with 3 rows | Button accordion: 3 rows | palette (Ctrl+K) |
| Button accordion with 5 rows | Button accordion: 5 rows | palette (Ctrl+K) |
| Show or hide the drum kit of the Drums viewer | Show or hide the drum kit | palette (Ctrl+K), kit button of the viewer |
| Karaoke settings | Karaoke settings | palette (Ctrl+K) |
| Show or hide the sidebar | Show or hide the sidebar | `Ctrl+4` |
| Switch notes view: scroll or falling | Switch notes view: scroll or falling | `V` |
| Notes in the viewer's own representation | Notes in the viewer's own representation | palette (Ctrl+K) |
| Notes as a piano roll scrolling sideways | Notes as a piano roll scrolling sideways | palette (Ctrl+K) |
| Notes as a piano roll falling | Notes as a piano roll falling | palette (Ctrl+K) |
| Fullscreen | Fullscreen | `F11` |
| Exit fullscreen | Exit fullscreen | `Esc` |
| Fullscreen keyboard: next placement | Fullscreen keyboard: next placement | `K` |
| Fullscreen keyboard: hidden | Fullscreen keyboard: hidden | palette (Ctrl+K) |
| Fullscreen keyboard: over the video keys | Fullscreen keyboard: over the video keys | palette (Ctrl+K) |
| Fullscreen keyboard: separate, floating | Fullscreen keyboard: separate, floating | palette (Ctrl+K) |
| Fullscreen keyboard: below the video | Fullscreen keyboard: below the video | palette (Ctrl+K) |
| Keyboard width: full, manual | Keyboard width: full, manual | palette (Ctrl+K) |
| Align the keyboard with the video | Align the keyboard with the video | palette (Ctrl+K) |
| Reset keyboard alignment | Reset keyboard alignment | palette (Ctrl+K) |
| Next note source | Next note source | `F` |
| Compare two sources | Compare two sources | `C` |
| Show or hide the notes in the roll | Show or hide the notes in the roll | `N` |
| Show or hide the spectrogram | Show or hide the spectrogram | `S` |
| Zoom in the notes or the lanes | Zoom in the notes or the lanes | `+` or `=` |
| Zoom out the notes or the lanes | Zoom out the notes or the lanes | `-` |
| Open or close the Tracks panel | Open or close the Tracks panel | `T` |
| Open the Markers panel | Open the Markers panel | palette (Ctrl+K) |
| Open the Annotations panel | Open the Annotations panel | palette (Ctrl+K) |
| Open the Loops panel | Open the Loops panel | palette (Ctrl+K) |
| Open the Practice panel | Open the Practice panel | palette (Ctrl+K) |
| Open the Audio panel | Open the Audio panel | palette (Ctrl+K) |
| Open the Work panel | Open the Work panel | palette (Ctrl+K) |
| Open the Export panel | Open the Export panel | `Ctrl+E` |
| Show or hide jobs | Show or hide jobs | `Ctrl+J` |

### Lyrics

The lyrics actions live only in the command palette (group Lyrics) and in the buttons of the Work panel; the last 2 appear while the lyrics editor is open.

| Action | Name in the interface | Key |
| --- | --- | --- |
| Search lyrics on LRCLIB... | Search lyrics on LRCLIB... | palette (Ctrl+K), button of the Work panel |
| Paste lyrics... | Paste lyrics... | palette (Ctrl+K), button of the Work panel |
| Open .lrc file... | Open .lrc file... | palette (Ctrl+K), button of the Work panel |
| Back to Whisper lyrics | Back to Whisper lyrics | palette (Ctrl+K), button of the Work panel |
| Edit lyrics... | Edit lyrics... | palette (Ctrl+K), button of the Work panel |
| Undo lyrics correction | Undo lyrics correction | palette (Ctrl+K) with the editor open; `Ctrl+Z` inside the editor |
| Realign the selected verse | Realign the selected verse | palette (Ctrl+K) with the editor open |

### Hands

The keys of this section act on the selected notes (see "Correcting the hand of the notes").

| Action | Name in the interface | Key |
| --- | --- | --- |
| Move selected notes to the left hand | Move selected notes to the left hand | `1` |
| Move selected notes to the right hand | Move selected notes to the right hand | `2` |
| Swap the hands of the selected notes | Swap the hands of the selected notes | `X` |
| Undo the last hand change | Undo the last hand change | palette (Ctrl+K); `Ctrl+Z` if it was the last change |
| Redo the hand change | Redo the hand change | palette (Ctrl+K); `Ctrl+Shift+Z` if it was the last undone |
| Clear the note selection | Clear the note selection | palette (Ctrl+K) |

### Harmony

| Action | Name in the interface | Key |
| --- | --- | --- |
| Chord sheet | Chord sheet | `Ctrl+Shift+C` |

### Work

| Action | Name in the interface | Key |
| --- | --- | --- |
| Reload note sources | Reload note sources | `F5` |
| Back to the library | Back to the library | `Ctrl+B` |
| New work | New work | `Ctrl+N` |
| Open local file | Open local file | `Ctrl+O` |
| Search YouTube to import | Search YouTube to import | |
| Export video | Export video | `Ctrl+Alt+E` |
| Export audio | Export audio | `Ctrl+Shift+E` |
| Export the MIDI of all the parts | Export the MIDI of all the parts | palette (Ctrl+K), button of the Export panel |
| Export the work package | Export the work package | palette (Ctrl+K), button of the Export panel |
| Import a work package | Import a work package | palette (Ctrl+K), button of the library |

### App

| Action | Name in the interface | Key |
| --- | --- | --- |
| Command palette | Command palette | `Ctrl+K` |
| Settings | Settings | `Ctrl+,` |
| Choose the library folder | Choose the library folder | palette (Ctrl+K), button of Settings |
| Automatic parallel jobs | Automatic parallel jobs | palette (Ctrl+K) |
| Colorblind palette | Colorblind palette | palette (Ctrl+K) |
| High contrast | High contrast | palette (Ctrl+K), switch in Settings |
| Theme: dark, light or follow the system | Theme: dark, light or follow the system | palette (Ctrl+K) |
| Keyboard shortcuts | Keyboard shortcuts | `F1` |
| About Zapada Studio | About Zapada Studio | palette (Ctrl+K) |
| Report a problem | Report a problem... | palette (Ctrl+K), button of the shortcuts guide |
| Quit | Quit | `Ctrl+Q` |


### Brand in the app

`app/ui/brand.py` gathers the brand files (generated by `scripts/build-brand.py`; see `assets/brand/README.md`) and what the interface needs from them.

- **Window icon**: `identify_application` (which `run` calls) does `setWindowIcon(app_icon())`, so the main window, the taskbar and every dialog inherit it. `app_icon()` adds the SVG and the PNGs from 16 to 512 px.
- **Logo in the library**: with the library in view, the header shows the full logo, in its light or dark variant according to the theme (26 px high within the 52 of `HEADER_HEIGHT`, accessible name "Zapada Studio") instead of the text. With a work open the title of the work comes back, as always, and going back to the library brings back the logo.
- **Empty library**: the brand's Z (`zapada-mark.svg`, 72 px) replaces the notes icon.
- **Drawing cost**: `WordmarkLabel` draws the SVG with `QSvgRenderer` at the real pixels of the screen (density 1x or 2x) and keeps it in a cache per size and density. Measured offscreen with the 26 px logo: 0.6 ms the first time (1x and 2x) and 0.002 ms from the cache.
- **Linux**: `install-desktop` installs the SVG and the PNGs in `hicolor/<px>x<px>/apps/zapada.png`; the launcher's `Icon=zapada` takes them by name.

### About Zapada Studio

Dialog `about_dialog.py` with the full logo (`zapada-studio-dark.svg` or `zapada-studio-light.svg` according to the theme, 48 px high, aligned left, accessible name "Zapada Studio"; it already carries the mark, so there is no separate icon), the version (`metadata.version("zapada-studio")` of the installed package; if the app runs from the source code, that of `pyproject.toml`), "Created by Ramiro Gómez Massetti", "© 2026 Ramiro Gómez Massetti", the license (GPL-3.0-or-later, with a link to the GNU text), the notice that there is no warranty nor obligation of support (section 15 of the GPL) and the donations link to GitHub Sponsors (`https://github.com/sponsors/ramirojoaquin`). Below, the list "Built with open source software, models and data", with scrolling: each component, engine, model, lyrics alignment model, training dataset, sound, typeface, icon and data source of the data entries, with its link, its license and what it is used for, grouped by section. The data are in `credits.py` (without Qt; translatable texts with `QT_TRANSLATE_NOOP` in the `Credits` context); what could not be verified in the primary source carries "(unconfirmed)". The verification of each license, with its source, and the problematic licenses are in [licenses.md](licenses.md); `tests/test_credits.py` fails if an engine, a dependency or a model of `engines/` has no credit. If the screen is short, the list shrinks (minimum 160 px) instead of covering the Close button. It opens from the information button of the header, from the command palette (action `show_about`, without a key of its own) and from the "About Zapada Studio" button at the foot of the shortcuts dialog (`F1`). Its texts are rebuilt when the language changes (`live_text.py`). It shows the project's contact email (`zapada.project.CONTACT_EMAIL`), never personal data of the author.

## Performance: GPU drawing and background work

Playback runs at 60 frames per second because nothing heavy runs on the interface thread.

**Spectrogram of a track.** With the Spectrogram chip on and the work separated, next to the opacity control a selector appears with "Mix" (the default) and each separated track in the order of the Tracks panel (the Mega units and the section lines included), each child indented under its family. Turning the chip off hides the selector; right click on it goes back to Mix. The selector (`ShrinkableComboBox`) never widens the window: it elides the chosen name when the bar is short, and its list opens inside the viewer and scrolls when it is taller. If that is still not enough, the opacity and then the selector go to the More menu ("...") of the notes bar, which works as the one of the viewer bars (`tests/test_layout_fit_e2e.py`, from 1120 to 1600 px). The spectrogram of every track is already there: the pipeline computes them without being asked (`analyze-tracks`, row "Spectrograms of the tracks", listed right after the separation steps and before "Transcribe the notes"), in one batch process that runs the tracks in parallel, as many as the CPU threads of Settings. It is incremental and never waits for the GPU: it starts as soon as the curation gives the 6 tracks, alongside the next separation, and runs again each time a separation step (lead and backing vocals, drum kit pieces, units of "other") or the notes of the tracks (section lines) add tracks, computing only those without a spectrogram; the import dialog keeps a single row for it. The spectrogram of the whole mix is a separate step, "Spectrogram of the mix" (`analyze`), which only reads the audio and runs early. Choosing a track shows its tiles in Scroll and in Falling at once. Recurating (changing the sensitivity or deciding a doubt in the Tracks panel) queues the step again when it ends: it computes the new tracks and deletes the spectrograms of the discarded ones. A work separated before this existed, or one whose audio changed, gets the batch queued the first time a track is chosen: while it runs, the roll keeps showing the mix and a notice at the bottom left says "Computing the spectrogram of <track>. Meanwhile it shows the mix."; when it finishes, the tiles replace those of the mix and the notice goes away. If it fails, the notice says why and that the track can be chosen again to retry (it does not retry by itself); if it is cancelled, it goes back to Mix. The choice is not saved: on opening the work the mix is shown. Format in docs/formats.md, "analysis/tracks/<track>/cqt.json".

**Spectrogram in Falling.** It goes under the notes and the bar lines, with the same opacity and the same switch as in Scroll. The tiles are the same and share the cache; the shader reads them transposed (mode 5 of `quad.frag`): time runs vertically (the present at the bottom edge, the future on top, with the same lookahead as the notes) and each frequency bin is a rectangle in the column of its pitch. The edge of a bin is turned into x by interpolating between the centers of the keys (`bin_columns` in `spectrogram.py`), not by stretching the image, so it respects the width of white and black keys and the full, aligned and manual modes.

**GPU drawing.** The video, the falling notes, the piano roll and the keyboards (below, over the video and floating) are `QRhiWidget` (`gpu.py`, class `RhiCanvas`): the whole window uses OpenGL through QRhi, also on Windows, because mpv's render API only exists for OpenGL and that way the video shares the context with the rest. Each frame builds a list of rectangles (`QuadBatch`) that a single instanced shader draws with rounded corners, gradients, images and masks (`shaders/quad.vert` and `quad.frag`, compiled to `.qsb` with `pyside6-qsb`). What does not change from one frame to the next (the keys at rest, the grid of the piano roll, the labels) is painted once with QPainter in an image and uploaded to the GPU only when it changes size, palette or place. mpv draws inside the same pass, without intermediate copies.

Two details that matter at 4K: a common widget that repaints forces the whole window to be uploaded to the GPU, which is why the timeline only repaints when the playhead moves one pixel and the full screen bar hides completely when it fades; and mpv runs with `gpu-hwdec-interop=no` (decoding is already done in software), which avoids a pause of the interface at startup.

The bars of the jobs follow the same rule: the determinate bar advances with a smooth animation but only repaints when its fill changes pixel, the ring of a step when it changes degree, and the indeterminate ones (sweep and spinning ring) move with a single 24 frames per second clock that runs only while something indeterminate is in view. The ring of the header and the bars of the library do not animate on their own: they change when the progress changes. With the panel hidden no clock of the panel runs.

**Background work** (`workers.py`, `work_loader.py`, `note_sources.py`, `runtime/processes.py`). Opening a work shows the view right away, with "Loading notes..." in the bar of the piano roll, and the notes arrive later:

- The notes sources and their tempo maps are read in separate processes (`ProcessPoolExecutor` with `spawn`, the same on Linux and Windows), because splitting the hands is pure Python and with the GIL a thread would slow the interface down. The processes are created when the app starts and return numpy arrays ready for the notes indexes.
- The spectrogram tiles, the library's work search and its thumbnails are read in a `QThreadPool` of its own; the tile after the visible one is requested in advance.
- The sizes leave room for the rest of the machine: a quarter of the cores for threads (up to 4) and an eighth for processes (up to 2).
- Only the last request counts: if the work or the source is changed before the reading finishes, the stale result is discarded and what had not started does not run.
- The errors of the background processes arrive as code, parameters and raw detail (`zapada.errors`, table in docs/formats.md); the text is built only by `app/tasks/error_messages.py` in the current language and is rebuilt when the language changes (import dialog, jobs panel and notices). The tool's detail goes below, untranslated.
- An error is never lost: it stays in the log with its context and is reported on screen (for example "Could not read the notes of audio: ...").
- On closing, the app waits for what is running and shuts down the processes.

**Garbage collection only on the interface thread** (`main_thread_gc.py`). Python's automatic collection runs on the thread that makes the allocation that crosses the threshold, and in the app there are Python threads that allocate all the time: mpv's events thread, those that read the responses of the mixer and of the live piano and the background `QThreadPool`. If a closed dialog or view is left as cyclic garbage with Qt objects inside and one of those threads frees that cycle, PySide defers the deletion to the main thread on objects that Qt already destroyed (`Shiboken::BindingManager::runDeletionInMainThread`), which brings the process down. That is why `run()` turns off the automatic collection and a `QTimer` of the main thread checks the thresholds every 250 ms and collects the generation that Python would have reached (a burst of allocations between two rounds counts as the young collections it would have triggered). When startup finishes, `gc.freeze()` takes out of the full collection what lives for the whole run: with the window just opened and without a work (about 98000 tracked objects) a full collection goes from 22 ms to less than 0.1 ms.

Besides, the work view and the main window leave no cycles: when deleted they are freed at once, on the main thread, without waiting for the collector. The lambdas connected to signals or passed to `bind_text` do not close cycles (Qt keeps them, and releases them when it destroys the object); the cycles are references that Python sees: an object that keeps in an attribute something that mentions its owner. The rules that keep them out (checked with `gc.DEBUG_SAVEALL` and the strongly connected components of the garbage on closing):

- A text kept in a child (the titles of the pages of the `Sidebar`, the state of `NotesStatisticsBar` and of `AudioPanel`, the tooltip of `SpeedControl` inside `TransportBar`, the detail of each `TrackRow` of `TracksPanel`) is built with `live_text.translate("Context", ...)`, which does not mention the owner, never with `lambda: self.tr(...)`.
- A child reaches its owner through `parent()` or a weak reference (`ScoreActions`, the `ThumbnailMaker` of `LibraryView`, `OverlayKeyboard` and the video that keeps it in `overlays`), never through an attribute.
- mpv's `get_proc_address` pointer of `MpvVideoWidget` wraps a standalone function, not a method; `PlayerController.shutdown()` releases the observers that python-mpv's `MPV` keeps before terminating mpv; `JobQueue.device_preference` reads only the settings.
- python-mpv raises libmpv's errors from `ErrorCode.raise_for_ec`, which keeps the exception in a local variable: the exception, its traceback and that frame form a cycle that retains the whole calling stack (finished frames keep their variables, `self` included). It happens several times when creating each `MPV` (its Python attributes first try an mpv property that does not exist) and every time an unavailable property is read, so the work view that created the player would stay alive until the next collection. `create_mpv` first calls `install_cycle_free_mpv_errors()`, which sets `raise_mpv_error` as the error check of those libmpv functions: the same exceptions, raised without keeping them. python-mpv does not fix it (checked on 1.0.8, the latest on PyPI, and on its main branch).

On closing only an internal cycle of python-mpv remains, without Qt objects. The main thread collector stays as a safety net: a new cycle with Qt objects waits for one round of the clock instead of crashing the app.

## Applications menu

`zapada-studio install-desktop` installs `zapada-studio.desktop` and the icon (SVG and PNG from 16 to 512 px) in `~/.local/share` (only the launcher; it creates no services nor autostart).

## Transcription without an NVIDIA GPU

Zapada Studio works on computers without an NVIDIA GPU: the transcription (Transkun) and the beat tracking of the score (Beat This) run on the CPU with the same notes. The CPU is used when there is no GPU (`zapada.runtime.device.has_gpu_driver`; in the engine, what torch sees) or when Settings has **Transcription processor: CPU only**.

**Backends (`src/zapada/runtime/device.py`, the only place that decides).** Five: `cuda` (NVIDIA), `rocm` (AMD, Linux and Windows), `xpu` (Intel Arc and Core Ultra with Arc, Linux and Windows), `mps` (Apple Silicon) and `cpu`. ROCm uses torch's `cuda` device and is told apart by `torch.version.hip`. `ZAPADA_DEVICE` accepts `auto` (the default: the one torch sees), `cpu`, `cuda`, `rocm`, `xpu` and `mps`; a requested backend that torch does not see gives `cpu` (`cuda` and `rocm` are interchangeable), and any other value counts as `auto`. Settings only offers Automatic and CPU only and sends `ZAPADA_DEVICE`; with Settings on Automatic, a `ZAPADA_DEVICE` from the environment (for example `xpu`) wins.

**What runs on each backend.** Transkun, YourMT3, Beat This, the separation (audio-separator and the Mega) and the lyrics alignment use the backend's GPU. The Mega runs in fp16 on `cuda`, `rocm` and `xpu`, and in fp32 on `mps` and `cpu`. Whisper (CTranslate2, the lyrics engine) only runs on NVIDIA or on the CPU: on AMD, Intel and Apple it transcribes on the CPU (`int8` weights) and the wav2vec2 alignment goes to the GPU. audio-separator does not know `xpu`: the separation sets its device with `separator.torch_device`. The Mega's attention on ROCm lets torch choose the kernel (`vendor_msst/attend.py`).

**GPU memory.** `resource_budget.py` reads the free and total VRAM from torch if the process already loaded it (the engines), or from `nvidia-smi` (NVIDIA) or `rocm-smi` (AMD) in the app, which does not import torch. Without a reading (Intel in the app, without a tool; Apple, which shares the memory with the system) the budget is conservative: the queue does not admit a second AI step while another is running. The VRAM per process (`read_gpu_memory_by_pid`) only exists on NVIDIA; on AMD and Intel it is 0 and the cost table of "Resources per step" rules. An engine on a GPU that does not report its memory fails with `separation-no-gpu` or `lyrics-no-gpu`, except on Apple.

**What is tested and what is not.** On an 8 GB NVIDIA GPU, CUDA and CPU are verified with the real engines. AMD and Intel are tested with a simulated torch (`tests/fake_torch.py`), with the `uv.lock` (`tests/test_uv_lock.py`), with the card detection on faked machine readings (`tests/test_gpu_probe.py`) and with `uv sync --locked --dry-run` in CI (ROCm on Linux and Windows, XPU on Windows); there is no AMD or Intel card at hand.

**Which engine the first start downloads (`src/zapada/runtime/gpu_probe.py`, without torch).** NVIDIA first (`nvidia-smi`: CUDA 12.6, or CUDA 13.0 for compute capability 10 and up), then AMD, then Intel Arc, then the CPU. AMD downloads only the wheels of its GPU family (and of the group the family belongs to, `gfx110x`, `gfx115x` or `gfx12-0`): on Linux the family comes from the kfd topology, on Windows from the PCI device id of the video controller (`Win32_VideoController.PNPDeviceID`, mapped by `AMD_DEVICE_FAMILIES`; a card wins over the AMD graphics of the processor). A card whose family has no wheel, or whose device id the table does not know (a newer card, or Vega and older), installs the CPU engine and the first start window says why ("PyTorch has no engine for this AMD family"); the same with Intel graphics that are not Arc (UHD, Iris Xe: "PyTorch supports only Intel Arc graphics"). If the GPU engine installs but `check-engines` does not compute on the card (an AMD driver older than ROCm 10.2 needs, for example), the CPU engine is installed instead with `check-failed`.

**AMD on Windows: AMD's ROCm 10.2 build (decided 2026-12-15).** PyTorch publishes ROCm wheels only for Linux (`download.pytorch.org/whl/rocm7.14` has no `win_amd64` torch). AMD publishes its own, stable, for Python 3.12: torch 2.14.0+rocm10.2.0 with torchaudio 2.11.0.3 and torchvision 0.29.0, the pairing of its install guide, on `https://stable.repo.amd.com/rocm/whl-next` ([AMD AI ecosystem, Install PyTorch for ROCm](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/frameworks/pytorch/install.html)). Its ROCm 10.2.0 compatibility matrix supports on Windows 11 the Radeon families gfx1030 (RX 6800 to 6950 XT), gfx1100 to gfx1102 (RX 7000) and gfx1200 and gfx1201 (RX 9000), and the Ryzen APUs gfx1103 and gfx1150 to gfx1153 ([ROCm compatibility matrix](https://rocm.docs.amd.com/en/latest/compatibility/compatibility-matrix.html)); the index also has Windows wheels for gfx1010 to gfx1012 and gfx1031 to gfx1036, which the `rocm` extra includes too (not in AMD's Windows matrix: `check-engines` catches a card where they do not run). The engine is split like the ROCm SDK: torch (115 MB) plus one `amd-torch-device-gfx*` and `rocm-sdk-device-gfx*` per family, the family group and the SDK core (829 MB) and libraries; the wheels of each family carry their `gfx` in the manifest, so a card downloads 1.45 GB (gfx1030) to 1.91 GB (gfx1100) of engine, measured on `win32-rocm.json` built locally on 2026-12-15 (5.59 GB with every family). The Linux wheel of that torch declares `triton`, which has no Windows build, and uv reads one metadata for every system: `pyproject.toml` gives the metadata of the Windows wheel (`[[tool.uv.dependency-metadata]]`). Several of these package names are taken on PyPI by other people, so every one is pinned to AMD's index (`tests/test_uv_lock.py` checks it). Rejected: `torch-directml` (its last release, 0.2.5.dev240914 of 2024-09-15, requires torch 2.4.1, which cannot live with the engines' torch 2.14, and Microsoft keeps DirectML in sustained engineering, with new work going to Windows ML, an ONNX Runtime API: [Introduction to DirectML](https://learn.microsoft.com/windows/ai/directml/dml)), and Intel XPU for the Intel graphics that are not Arc (PyTorch 2.14 supports only Arc A and B and the Core Ultra with Arc graphics: [Getting Started on Intel GPU](https://docs.pytorch.org/docs/2.14/notes/get_start_xpu.html)).

**Measured speed** (60 s of audio of a ballad work, 12-core CPU (24 threads), 8 GB NVIDIA GPU, with other processes using the machine; one measurement at a time):

| Processor | Inference of 60 s of audio | Notes |
| --- | --- | --- |
| GPU (8 GB NVIDIA) | 5 to 7 s | 148 |
| CPU, 4 threads | 40.9 s | 148 |
| CPU, 8 threads | 27.2 s | 148 |
| CPU, 12 threads | 28.2 s | 148 |
| CPU, 24 threads | 47.6 s | 148 |

CPU and GPU gave the same 148 notes, with 0 pitch differences and 0.1 ms of maximum difference in the onset. The CPU is about 4 to 5 times slower than the GPU on a 24-core desktop; on a machine with fewer cores, more.

**CPU threads.** More than 8 threads do not speed up (12 ties and 24 is much worse because it competes with the rest of the system). The rule (`device.cpu_thread_count`) is the physical cores (without counting the SMT threads: `psutil.cpu_count(logical=False)`, never more than the CPUs the process can use) between 1 and 8: 12 physical cores use 8 threads, 4 use 4, 2 use 2 (before it left one core free, which on a 2 or 4 core laptop cost a third of the speed; the lowered priority below already protects the interface). A limit chosen in Settings applies to every engine, up to the CPUs the process can use. Measured with the Mega on a 20 s excerpt (8 heads, a Ryzen with the machine in use): 4 threads 90.4 s, 8 threads 55.5 s, 12 threads 58.9 s. It is applied with `torch.set_num_threads` in Transkun and in Beat This. Besides, an AI process on the CPU lowers its priority (`nice` +10 on Linux and macOS, BELOW_NORMAL on Windows), so that the interface and the rest of the desktop do not run out of air.

**Queue.** Transkun, whether on GPU or CPU, is the `GPU` resource of the queue: two transcriptions never run at once. If it is going to run on the CPU (`Job.is_cpu_transcription`), while it lasts the rest of the CPU steps go down from 3 to 1 at a time (`MAX_CPU_JOBS_BESIDE_CPU_TRANSCRIPTION`).
**Visibility.** The engine reports the processor with the `device` event of the progress protocol (docs/formats.md); the step's detail, the group's row and the jobs panel show "on GPU" or "on CPU (slower)" next to the progress. When it finishes, the log brings the line `Transkun on cpu (8 threads): ...`.

**Environments and sizes.** There is a single Python environment for the app and all the engines (`uv sync --extra engines --extra cuda`, PyTorch 2.14 for CUDA 12.6 on Linux and Windows, from PyPI on macOS). It weighs 8.4 GB with CUDA. For a computer without an NVIDIA GPU: `uv sync --extra engines --extra cpu`, 3.8 GB with PyTorch 2.14+cpu. Each engine runs in a subprocess with the same `sys.executable`; only `ZAPADA_ENGINE_PYTHON` changes it. The app does not import torch at startup (`tests/test_unified_environment.py` covers it). Decisions: whisperx 3.8.6 is resolved with its torch pins relaxed (`[[tool.uv.dependency-metadata]]`), nltk stays at `<3.10` (3.10 rejects data folders with group write) and YourMT3 uses `model/t5_attention.py`, the T5 attention of transformers 4.45 with a cache in tuples, to run with transformers 4.57 without changing its output.

**All the steps on the CPU** (`ZAPADA_DEVICE=cpu`, the same 60 s excerpt of a band work, a copy; `scripts/measure-resources.py`). "Feasible" means that it finishes with the same result in a time a person would wait for a normal 4-minute work (the 4-minute column is 4 times the excerpt, a linear projection):

| Step | GPU | CPU | Times slower | 4 min on CPU | Feasible on CPU |
| --- | --- | --- | --- | --- | --- |
| separate-stems | 19.4 s | 312.6 s | 16 | 21 min | Yes, slow |
| separate-vocals + separate-drums | 39.2 s (27.6 + 11.6) | 691.5 s (both models measured in a single run) | 18 | 46 min | With reservations: it is the slowest step of the import |
| separate-others | 68.2 s | 3122.9 s (52 min) | 46 | 3.5 h | No: more than 3 hours for a 4-minute work. The step is optional ("other" is the rest of the instruments); on the CPU it is better to skip it |
| lyrics | 20.4 s | 114.9 s | 5.6 | 7.7 min | Yes (faster-whisper int8 on the CPU) |
| transcribe-piano-stem, transcribe-track | 8.4 to 11.7 s | 30.9 to 33.6 s | 3 to 4 | 2 min | Yes |
| score (Beat This) | 4.8 s | 6.0 s | 1.3 | 24 s | Yes |

The full separation of a 4-minute work (separating the mix, vocals and drums, without `separate-others`) on the CPU takes more than an hour: it is possible, but it is better to leave it running; the queue keeps it in the background with low priority. On the CPU the engine needs no VRAM (`CUDA_VISIBLE_DEVICES=""`, fp32 in the Mega and compute type int8 in lyrics).

## YourMT3 on the bowed strings

Measured against the app's other engines, YourMT3 wins on the bowed strings and the woodwinds, ties on the brass and loses on the voice and the bass, so it is used only on the violin and the viola of a single line (the cello goes with SwiftF0).

- **Engine.** `yourmt3` (`track_notes.YOURMT3`), YPTF.MoE+Multi (noPS), the default model of the official Space (Apache-2.0 code vendored in `engines/yourmt3/vendor_yourmt3`, with its LICENSE and its README; the GitHub repository declares GPL-3.0, the Space and the model card Apache-2.0: see docs/licenses.md). The weights `yourmt3-moe-multi-nops.ckpt` (561544628 bytes, sha256 `ae38e415...473fc25`) are downloaded on first use by the same mechanism as the separation ones (`separation_models.json`, entry `yourmt3-moe-multi`, fixed commit). Windows of 2.048 s, batch of 8, fp32, model loaded once per process.
- **What it gives.** Notes with pitch, onset and offset; neither probability nor intensity: the amplitude is constant (0.5) and the velocity comes out the same in all of them.
- **Resource.** It goes in the queue's GPU slot (`ENGINE_RESOURCES`), with a cost of 1800 MB of VRAM and 3000 MB of RAM (`resource_budget`). Measured: VRAM peak 1.5 to 1.6 GB, model loading 5 s, 3.0 s per minute of audio on the GPU; without a GPU it runs on the CPU at 23.6 s per minute with 2.9 GB of RAM (8 times slower).
- **Sensitivity.** The same as Transkun: without probabilities, the sensitivity comes from the presence tests on the audio (`note_presence.score_notes`), and its candidates go in their own file `track-<track>.yourmt3.candidates.json`. The Engine combo offers it as "YourMT3" and "(transcribe)" while it has not been run; choosing it queues `transcribe-track --engine yourmt3`.
- **Sections.** YourMT3 barely separates voices: on the `violin` head of a funk work it gives 196 notes with a note polyphony of 0.113, and the measurement on the audio (Basic Pitch, `section_polyphony`) gives 0.604; Basic Pitch gives 684 notes. That is why a curated head of bowed strings is first measured with the Basic Pitch engine (the same check as always, `--section-check`): if it is a section, it stays with Basic Pitch and is split into lines; if it is a single line, it goes with YourMT3. Asking for `--engine yourmt3` by hand skips the check. The tests are in `tests/test_track_transcription.py`.
- **Double bass and cello.** They stay with SwiftF0. The double bass: YourMT3 gives 0.669 against 0.852. The cello won on URMP by a little (0.761 against 0.732), but the measurement on real audio, without an automated test (the soft cello of a funk work, which SwiftF0 covers with more than 0.8 of what sounds) gives 0.097 with YourMT3, 0.238 bringing the track to -1 dBFS as is done with SwiftF0: the model drops the soft notes of a separated track. So the cello stays on SwiftF0; YourMT3 is available in its Engine combo.
- **Real use** (`zapada-studio transcribe-track` on a copy of a funk work, GPU under the lock): `other/violin` measures a polyphony of 0.604, is a section and stays with Basic Pitch (684 notes, polyphonic mode). The cello (`other/cello`, polyphony 0.379, a single line) run with YourMT3: 95 notes from the model, 35 active after the threshold, 235.5 s of audio in 10.9 s of inference, model loaded in 2.6 s, GPU peak 1505 MB, 36.3 s of wall clock for the whole command.

Note F1 (onset plus pitch, `scripts/bench-transcription.py` with the `yourmt3` engine) on the 61 bowed string tracks of URMP, separating the works YourMT3 saw in training from those it did not. The works it did not see are the 9 of the MT3 test set (pieces 1, 2, 12, 13, 24, 25, 31, 38 and 39; URMP is part of its training and nothing more could be checked):

| Works | Tracks | SwiftF0 | YourMT3 | YourMT3 with range and one voice |
| --- | --- | --- | --- | --- |
| Seen in training | 35 | 0.851 | 0.892 | 0.898 |
| Not seen | 26 | 0.809 | 0.883 | 0.886 |
| All | 61 | 0.833 | 0.888 | 0.893 |

| Instrument | Tracks seen / not seen | SwiftF0 seen / not seen | YourMT3 seen / not seen |
| --- | --- | --- | --- |
| Violin | 19 / 15 | 0.869 / 0.857 | 0.946 / 0.942 |
| Viola | 8 / 5 | 0.863 / 0.785 | 0.895 / 0.911 |
| Cello (stays with SwiftF0) | 7 / 4 | 0.776 / 0.653 | 0.771 / 0.745 |
| Double bass | 1 / 2 | 0.914 / 0.822 | 0.704 / 0.652 |

The advantage holds on the works it did not see (violin and viola); on the cello the improvement comes from the unseen works and the double bass gets worse, which is why they stay with SwiftF0. On the rest of the sets the model loses with the voice (vocadito 0.497 against 0.726) and with the electric bass (0.772 against 0.805), and it is not used there. The training notes of YourMT3 include datasets with a non-commercial license (MAESTRO, among others); it is the same open legal question of docs/licenses.md.

## Resources per step

Measured with `scripts/measure-resources.py` under the GPU lock, on copies of a whole song trimmed to 3, 5 and 8 min (180, 300 and 480 s). VRAM and RAM are the peak of the process and those it launched (`nvidia-smi` per pid and VmHWM), not of the whole card. `resource_budget.GPU_STEP_COSTS` uses these values with a margin ("Cost in the queue" column). The queue also learns the real peak of each step on the machine in use (`observed-costs.json`, docs/formats.md) and admits with the larger of the table and what was observed.

| Step (GPU), per process | VRAM 3 / 5 / 8 min | RAM 3 / 5 / 8 min | Time 3 / 5 / 8 min | Cost in the queue (VRAM / RAM) |
| --- | --- | --- | --- | --- |
| separate-stems | 2322 / 2322 / 2322 MB | 2638 / 3213 / 4060 MB | 46.9 / 70.0 / 110.5 s | 2600 / 4400 |
| separate-vocals (karaoke) | 2938 / 2938 / 2938 MB | 1702 / 1948 / 2319 MB | 89.0 / 146.9 / 234.8 s | 3300 / 2600 |
| separate-drums (DrumSep) | 1024 / 1024 / 1024 MB | 1797 / 2155 / 2701 MB | 27.4 / 38.8 / 57.5 s | 1300 / 3000 |
| separate-others (8 heads per pass) | 1878 / 1878 / 1878 MB | 2466 / 3178 / 4212 MB | 160.5 / 245.5 / 383.0 s | 2200 / 4600 (+170 MB per extra head) |
| lyrics, transcribe-* | 60 s excerpt (below), not measured whole | | | 1600 to 3800 / 2200 to 4500 |

The VRAM of each step does not grow with the duration: it is constant from 3 to 8 min because the blocks go in one at a time and the result accumulates on the CPU. What grows is the RAM, almost linearly with the duration (for example `separate-others` 1.4 GB plus about 5.8 MB per second of audio). That is why the table carries the RAM of 8 min. `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` is set by `zapada-studio` (the only place) against the fragmentation of PyTorch's cache.

Running out of memory in an import is not a matter of the table's cost: the queue admits each step against the free memory minus the rest of the peaks of the running ones (the table's cost or what was observed, whichever is higher), and the Mega decides its heads again before each pass. See "Who chooses the heads" and "Running on small graphics cards".

Measurements of the 60 s excerpt of a band work (the card's VRAM minus the base: they serve as an order of magnitude and for the comparison between heads per pass; they are the reference for the steps not measured whole):

| Step (GPU) | Time (60 s) | VRAM peak | RAM peak | Cost in the queue (VRAM / RAM) |
| --- | --- | --- | --- | --- |
| separate-stems | 19.4 s | 2656 MB | 2073 MB | 2600 / 4400 |
| separate-vocals (karaoke) | 27.6 s | 3464 MB | 1441 MB | 3300 / 2600 |
| separate-drums (DrumSep) | 11.6 s | 1290 MB | 1446 MB | 1300 / 3000 |
| separate-others | 68.2 s | 2604 MB | 1774 MB | 2200 / 4600 |
| lyrics | 20.4 s | 3328 MB | 3952 MB | 3800 / 4500 |
| transcribe-tracks (all the parts of a band work, CPU in parallel) | 18.4 s | 1291 MB | 1953 MB | 1800 / 3000 (with YourMT3 on violin and viola: 1505 MB of GPU, 2.9 GB of RAM) |
| transcribe-piano-stem | 11.7 s | 1279 MB | 1838 MB | 1600 / 2200 |
| transcribe-track (guitar) | 8.6 s | 1393 MB | 1840 MB | 1800 / 3000 |
| transcribe-track (violin and viola, YourMT3, fp32, batch 8) | 3.0 s per minute of audio, plus 5 s of model loading; on the CPU 23.6 s per minute | 1500 to 1600 MB | 2900 MB (CPU) | 1800 / 3000 |
| score (Beat This) | 4.8 s | 372 MB | 1680 MB | (CPU step) |

**Mega using the free VRAM.** Each pass of the Mega (BS-Roformer, 53 heads) repeats the trunk, so more heads per pass means fewer passes. `resource_budget.pick_mega_pass_size` chooses between 1 and 27 heads according to the VRAM it really has left (about 170 MB per head over 8 and 75 MB per head under 8, with a floor of 1600 MB; `ZAPADA_MEGA_PASS_SIZE` is a ceiling, never a demand: the engine still scales down to what fits; Manual mode asks for 8). Measured on the excerpt:

| Heads per pass | Time | VRAM peak | RAM peak | Maximum sample difference against 8 |
| --- | --- | --- | --- | --- |
| 8 | 67.1 s | 2602 MB | 1777 MB | 0 |
| 16 | 47.6 s | 4068 MB | 2101 MB | 0.0 (35 identical files) |
| 27 | 33.7 s | 5759 MB | 2551 MB | 0.0 (35 identical files) |
| 53 | out of memory | 6038 MB | | |

## Running on small graphics cards

Every GPU step fits the card it has, from 4 GB up, and a person is never left at a dead end. `ZAPADA_MEGA_PASS_SIZE` is the widest pass the queue allows the Mega, not a demand: on a 6 GB card with 5100 MB free, 27 heads (`2200 + (27 - 8) * 170` = 5430 MB) do not fit and the engine scales down instead of refusing:

1. **Scale down before refusing** (`resource_budget.fit_gpu_step`, used by `separate.py` and `transcribe_lyrics.py`). The Mega takes the widest pass that fits, down to 1 head; `separate-stems` and `separate-vocals` run in native half precision and the lyrics with batches of 1 when the normal way does not fit (or when the Fast quality or `ZAPADA_MEMORY_PROFILE=reduced` asks for it). An observed peak is normalized to 8 heads, so a peak from a wide pass never inflates the need of a narrow one. Before giving up the engine waits up to 60 s (every 5 s) for memory that another step of the app holds to come back.
2. **Queue.** In Automatic mode a GPU step that does not fit beside the running ones waits for them (the first step of the resource always starts), with the cost of its reduced way when it runs reduced. Each running step keeps the rest of its peak reserved for its whole run.
3. **Wait for memory and retry, lighter each time** (`JobQueue._retry_out_of_memory`). A step that exits for lack of memory (exit code 75, `gpu-out-of-memory` or `ram-out-of-memory`) is not shown as failed: it goes back to the queue and its row says "Waiting for memory" (the jobs strip, "Waiting for memory: <work> · <step>") until the free memory read every 5 s, minus what the running steps still have committed, covers its peak; the steps of the same resource behind it do not overtake it. Then it runs again: the 1st time the same way (alone if it shared the GPU), the 2nd with the memory-saving way if it has one (the Mega with at most half the heads, `ZAPADA_MEGA_PASS_LIMIT`, and `ZAPADA_MEMORY_PROFILE=reduced`), and then on the CPU if it ran out of GPU memory (never after running out of RAM: the CPU way needs more RAM). Only when no lighter way is left is it failed. If the memory does not come back in 10 minutes it is tried anyway, so a step never waits forever. The job's log records the free VRAM and RAM and the expected peak when it starts, when it runs out and when it waits. Runs below 8 heads or reduced do not update the learned costs. Cancel works while it waits.
4. **Actions when it still does not fit.** The step row shows, next to the close-programs advice and Retry, "Run this step on the CPU (slower)" (only if it has not run there yet) and, for the separation steps when the quality is not Fast, "Use Fast quality and retry".

Measured with a torch reserved peak on an RTX 3070 (a 40 s synthetic clip):

| Step | Normal way | Lightest way | Minimum VRAM to start (with the 256 MB margin) |
| --- | --- | --- | --- |
| separate-others (Mega) | 8 heads: 1672 MB | 1 head: 1148 MB (2 heads 1172, 4 heads 1260, 16 heads 3098) | 1856 MB (table floor 1600) |
| separate-stems (SW, 6 stems) | fp32: 2122 MB | native fp16: 1682 MB (SNR against fp32 31 to 67 dB) | 2456 MB |
| separate-vocals (karaoke) | fp32: 2738 MB, 2x slower | native fp16: 1838 MB (SNR 35 dB vocals, 100 dB instrumental) | 2656 MB |
| separate-drums (DrumSep) | 798 MB | the same in half precision | 1556 MB (queue table 1300) |
| lyrics (Whisper) | 3800 MB | batches of 1, 3300 MB (estimate, not measured) | 3556 MB |
| transcribe-* (YourMT3, Transkun) | about 1250 MB, no VRAM check or knob | | unchanged |

Autocast was worse than native half precision (1902 MB for SW). A card that cannot give a step its minimum is offered the CPU instead.

**Parts of transcribe-tracks in parallel.** The parts with Transkun (GPU) go one at a time; the CPU ones run side by side: 3 in Manual mode (`ZAPADA_TRACK_PARTS`), and in Automatic `resource_budget.pick_track_parts` takes as many as fit in the physical cores (4 per part) and in the free RAM (600 MB per part over the base cost), between 1 and 6; the queue computes them when the step starts.
Transkun on the mix of the 300 s song: 1248 MB of VRAM, 1980 MB of RAM, 17.8 s (the `transcribe-piano-stem` cost keeps 1600 and 2200, above what was measured). `lyrics` was not measured on a whole song: `lyrics` requires `work.json`, which the working copies do not have; it keeps the cost of the 60 s excerpt.

Whole 180 s song, `separate-others` in Automatic mode (heads per pass chosen by the amount of free VRAM, without variables) against 8 fixed heads: 122.2 s and 2590 MB of VRAM of the process against 160.5 s and 1878 MB; the 14 flac files of `Transcription/stems` have a maximum absolute sample difference of 0.0 and `curation.json` is identical byte for byte.

In Automatic mode end to end (`zapada-studio separate-others` without variables, under the lock, with 6 GB free): 39.1 s, 5140 MB of VRAM peak and output identical to that of 8 heads (35 files, maximum difference 0.0).

**Who chooses the heads.** In Automatic mode the queue chooses the heads per pass when `separate-others` starts (`JobQueue._base_launch_sizes`, which calls `resource_budget.pick_mega_pass_size`): the free VRAM read minus what the running steps still have committed up to their peaks (a step not sampled yet, which `nvidia-smi` does not show, keeps its whole peak), and it passes them to the engine in `ZAPADA_MEGA_PASS_SIZE`. That is only the start: before each pass the engine decides the heads again (`separate.fit_next_pass` with `resource_budget.refit_mega_pass_size`) from the VRAM free at that moment plus what the Mega itself holds (torch's reserved memory), up to a ceiling (`resource_budget.mega_pass_ceiling`: the retry's `ZAPADA_MEGA_PASS_LIMIT`, else the start size or 8, whichever is more). A Mega that started with 1 head because another program held the card grows back to 8 as soon as it frees it, and shrinks when memory is short; the model adds or drops head slots (`MegaModel.resize_slots`), the progress recomputes its passes and blocks, and each change is written to the job's log ("Mega pass size 1 -> 8 heads (VRAM ... free, RAM ... available)"). When not even 1 head fits it waits for the memory, and a pass that still runs out of GPU memory is repeated with half the heads. The queue decides the start, not the engine: an engine that read the free VRAM on its own at startup would not discount `separate-drums` just launched, and the queue would admit it with the cost of 8 heads: added together they would exceed the card. The cost that the queue declares for the Mega is that of the heads it is going to use (`step_cost(..., pass_size)`: the table plus 170 MB per head over 8). The chunking of the audio (`chunk_size`, `num_overlap`, crossfade) does not change: the output is identical.

**Out of memory and retry.** A step that exits for lack of memory (exit code 75 and `fail` event with code `gpu-out-of-memory` or `ram-out-of-memory`, docs/formats.md) is never marked failed at once: it waits for memory and runs again, the same way, then smaller, then on the CPU (see "Running on small graphics cards", point 3). While it waits, the steps of its resource that come behind do not overtake it (no starvation). If every way fails, the human message is shown ("The GPU ran out of memory...") with the raw text in the detail, and the Retry button. Manual mode retries the same way.

**Learning.** Every 1.5 s the queue measures the VRAM and RAM of each running AI step (per process, not of the whole machine) and, if the step finishes well, records the highest peak in `observed-costs.json`; `gpu_step_cost` takes the larger of the table and what was observed.

With 27 heads the step goes 2 times faster with an identical result. Processing 2 chunks of audio in the same forward does not speed up (66.4 s, 4607 MB) and changes the result (1.1e-4); with 4 chunks memory runs out: it is not used.

**DrumSep batch (`separate-drums`).** With `batch_size` 1, 2, 4, 8 and 16: 36.5 / 35.2 / 34.7 / 34.7 / 34.8 s and 3530 / 3620 / 3464 / 5050 / 5369 MB. A gain of less than 5 % and a difference of 4.9e-4 in the samples with batch 4: it is not used. The Roformers (SW and karaoke) ignore `batch_size` in audio-separator, so they cannot be batched from our side.

## Fingers

Option "Fingers" of the bar of the Piano viewer (off by default; right click turns it off; palette action "Fingers on the piano: on or off"; saved per work in `view.json`, `roll.fingering_visible`). It draws the suggested finger, from 1 (thumb) to 5, on the notes of Falling (at the bottom edge, where it is played), of Scroll (at the start of each note; only with notes colored by hand) and on the lit keys of the keyboard. Notes without a hand or in chords of more than 5 pitches carry no finger, and a note that measures less than 12 px high or 9 wide carries no number.

Our own algorithm (`instruments/piano_fingering.py`) on the strings' Viterbi (`instruments/viterbi.py`): each hand separately, each chord is an event and its states are the assignments of distinct, ordered fingers; the left hand is computed mirrored. Costs: stretch beyond the comfortable and distance from rest, weak fingers, thumb and little finger on black keys, thumb passes and crossings, repeating a finger, change of position (almost free after a rest of 0.6 s or more). pianoplayer (MIT) was only a reference of what to measure; it is not a dependency. It is computed the first time the option is turned on and again if the hand of some note is corrected.

Scales of known fingering in the tests: C major of 1 octave with the right gives 1-2-3-1-2-3-4-5 and with the left 5-4-3-2-1-3-2-1; the descent of the right 5-4-3-2-1-3-2-1.

**Measured cost** (`piano_fingering.suggest_fingering`, single notes with random pitches between the two hands, on a 24-core desktop): 1,000 notes 24 ms, 5,000 notes 115 ms, 20,000 notes 508 ms (about 22 µs per note, linear); triads: 1,002 notes 23 ms and 5,001 notes 111 ms. A typical work (fewer than 5,000 notes) takes less than 120 ms, only once when turning it on; drawing a frame only looks up the array already computed.
### Click and count-in

**Metronome.** A "Metronome" strip at the end of the Tracks panel, the switch of the Practice panel and the chip of the transport (or `Shift+K`) turn on a metronome that sounds over the music. It is one more track of the mixer: it has its switch, M and volume (80 % by default, right click goes back to 80 %). It goes out through the same mixer process, so it needs the separated tracks, and it follows the tempo of the work: the beats are placed by the position in the work and not by a fixed tempo, so it respects the tempo changes, the playback speed (at 50 % the clicks are twice as far apart) and the A-B loop (on going back from B to A no click is lost or duplicated). The first beat of each bar sounds higher. It is off by default.

**Where the beat comes from.** In this order: the fixed tempo of the Practice panel (if it is not Auto); the bars marked by hand (`markers.json`, 2 or more), with the inner beats of the song when `analysis/beats.json` exists; the beat of the song (`analysis/beats.json`) through the beat map; the same marks with an even division of each bar; and the tempo map of the score (`score/<source>.tempo.json`). The import of a recording detects it right after `analyze` (`pipeline.import_steps`) and a work that does not have it yet has it among its pending steps ("Complete missing steps", right after `analyze`), so the metronome follows the song by default once it ran; while it has not, when the metronome has nothing to follow, the notice of the strip, the Practice panel and the metronome button offer "Detect the beat" (next to "Fixed tempo"), which queues the `beats` step (Beat This on the audio, a few seconds on the GPU) and rebuilds the click as soon as it ends. The score step reuses that same file.

**Beat map** (`src/zapada/score/beat_map.py`, no Qt). The raw beats of the tracker are repaired section by section (using the sections of `analysis/structure.json`: a doubled or half-time stretch, a missing beat), smoothed with a local second degree fit over 7 beats, and the accents come from the tracker's downbeats with a meter per section (a section that goes from 4 to 3 beats per bar gets accents every 3). Marked downbeats win over the tracker's.

**Measured effect of the beat map** (`scripts/measure-beat-map.py`). Synthetic pieces with a known tempo curve (drums, bass, chords and a melody rendered with the soundfont of the app) are tracked with Beat This; the table compares the raw beats, the beat map and one global tempo (a straight line through the raw beats). Jitter is the mean absolute second difference of the beat times, the "on subdivision" column is the share of the true note onsets that land on their true subdivision after quantizing them with each grid (`quantize_notes`).

| piece | beats (truth / raw / map) | error ms (raw / map / global) | jitter ms (truth / raw / map / global) | on subdivision % (raw / map / global) | true downbeats found % (raw / map) |
|---|---|---|---|---|---|
| steady 100 bpm | 81 / 81 / 81 | 20.0 / 19.8 / 19.3 | 0.0 / 0.8 / 0.5 / 0.0 | 100 / 100 / 100 | 53 / 53 |
| rubato +-15 % | 97 / 100 / 94 | 25.3 / 29.0 / 79.9 | 11.4 / 73.3 / 17.8 / 0.0 | 43 / 42 / 10 | 83 / 78 |
| 4 sections at 90, 120, 75, 105 bpm | 129 / 116 / 116 | 26.4 / 29.6 / 69.8 | 5.5 / 106.5 / 13.5 / 0.0 | 27 / 27 / 5 | 55 / 58 |
| 3/4 then 4/4 | 57 / 58 / 57 | 13.2 / 13.2 / 34.0 | 0.0 / 20.4 / 2.1 / 0.0 | 97 / 100 / 92 | 80 / 80 |

Reading: one global tempo is clearly worse as soon as the tempo moves (error 3 times larger). The beat map brings the jitter of the tracker close to the true one (73 to 18 ms with rubato, 107 to 14 ms with jumping sections), which is what makes the click feel steady, but it does not bring the beats closer to the true ones (the error stays at 20 to 30 ms, with an offset that the tracker has on these pieces) and it does not fix beats the tracker skipped or doubled (the section pieces have 116 beats found of 129). The quantization of the notes is the same with the raw beats and with the map, so the score step keeps using the tracker's beats as they are and only the metronome uses the map. On a real work (a solo piano piece with strong rubato, 661 beats) the jitter goes from 366 ms with the raw beats to 55 ms with the map, and the map moves its beats 310 ms on average from the nearest raw beat: that is the amount of smoothing and repair the metronome applies, to be judged by ear. Only one real work was measured: the others of the machine had no audio to track.

**Count-in.** None (the default), 1 or 2 bars. When pressing play from a pause, mpv waits still while the mixer plays the clicks (with the tempo of the work at that point and at the chosen speed); when the count ends playback starts. There is no count-in when going back from B to A in a loop. With the click muted or at 0 % the count-in does not sound either.

**Limits.** The click and the count-in need the separated tracks and a known beat (detected, marked or from the score). A fixed tempo foreign to the work's misaligns the click with the music on purpose.

**Measured cost** (`ClickTrack.render`, blocks of 256 frames at 48 kHz, 200 000 blocks in a row with the click on, machine with an average load of 5 to 7 from other processes): 11.5 us per block on average and 25 us at the 99th percentile, against 5333 us that each block lasts, that is 0.22 % of a core; an isolated peak of 4.3 ms happened once in 200 000 blocks (a context switch of the system, not of the code). The memory of the click is that of its samples generated once (a few KB); the memory growth of the process in the run was 3.8 MB, from the timing table of the test bench. The count-in adds the same 11 us per block and adds no latency to the output: the clicks go in the same callback of the mixer.

## Tests

`QT_QPA_PLATFORM=offscreen uv run pytest -q` (in parallel with pytest-xdist, 8 workers; `-n 0` runs it in series for debugging; the tests with GPU take a lock and run one at a time).

The tests of the visualizations do not need a GPU: `tests/gpu_raster.py` rasterizes with numpy what each widget sends to the GPU.

The garbage collection is the app's, only on the main thread (see "Garbage collection only on the interface thread"): `tests/conftest.py` installs it on the `QApplication` of pytest-qt, and its clock runs when a test waits for events. `tests/test_main_thread_gc.py` opens and closes the work view with the mixer and the live piano in threads while another thread forces collections (all of them land on the main thread), and verifies that the work view and the main window with a band work with video and the Tracks panel are freed when deleted without any collection.

## Progress dialog of an import

Every action that queues jobs (importing, running or redoing a step, completing what is missing, generating the score, importing the PDF of a score) opens a dialog that does not block the window, titled with the action and the name of the work (`task_progress.py`, with the logic in `task_session.py`; the import extends it in `import_session.py`).

**Score in one click** (`score_actions.py`). The "Score" button of the work's bar and the "Export score..." submenu of the library card offer to see the score and export PDF, MusicXML or MIDI. The score is made only on demand (never on import nor by "Complete missing steps"): if it is missing or outdated it is generated on the spot with this same dialog, and when it finishes well the chosen action is done (opening the PDF or asking where to save). The score comes from the work's default notes source, not from the source selector. Exporting MIDI does not generate the score: it copies the notes of the default source.

- **Header**: the action, then the work's title (read from its `work.json` once the fetch writes it) or, before that, the source with the scheme and `www.` dropped and the middle elided, the overall bar, and a counter line ("8 of 12 steps" with `%n`, plus the elapsed time of the whole action) that is never truncated; the remaining time of the running step goes at its right, and none shows while a step has failed and nothing runs.
- **Every step listed**: one compact row per group of steps, in order, from the fetch to the pipeline; every step stays listed and none is dropped, but what is finished can fold (see "Folding"). The rows come from the plan events of each job (there is no fixed list), so a new source with other steps appears on its own; the pipeline steps not yet queued show as pending. When the rows span more than one phase, a muted header names each phase above its steps (Prepare, Separate, Listen, Transcribe) and the rows go under it; phases come from `STAGE_GROUPS` and `GROUP_LABELS` of `app/tasks/step_labels.py` and a row whose stage has no phase stays with the row before it. Under each name a muted line says what the step gives the user (`STAGE_DESCRIPTIONS` of the same file). A step that works track by track (the transcription of each part) is one row with the step's name and description, and its tracks go indented under it, each with its own state and time; the counter counts that step once.
- **Row**: status icon, name and, at the right, the elapsed time of a done step, "Pending", "Skipped" or "Not run" (muted). The running row is highlighted with its elapsed time in the accent color, a trail of the pieces it is working on ("Bass ✓ · Guitar ✓ · Piano…", from the subject events of the step, the last 3 finished and the current one, elided at the left so the current piece always shows), a line with the percentage and the step's detail (speed, segment, tracks), and its own bar. A failed row expands with the message of its error code (`error_messages.py`; the raw text of the engine stays in the tooltip and the log) and a "Retry" button that queues only that step again and what depended on it.
- **Size**: the dialog grows to show its rows with no fixed heights, but never takes more than 85 % of the available height of its screen minus the window frame (`dialog_height_limit` in `task_sections.py`; also never wider than the screen). The header (title, source, overall bar, counter, time left) and the footer (status sentence and buttons) stay in place and the step list scrolls between them. It follows the running step on its own until the user scrolls by hand (wheel, bar or keys); it follows again once the running step is back in view.
- **Folding**: a step that works track by track (the transcription of the tracks) has a caret at its right end and starts folded into one summary line, "2 of 8 tracks done" (`%n` plural), the names of the tracks running now (elided at the left of the available width) and one bar with the progress of all of them together; a click on the row or on its caret, or Space or Enter on the focused row, opens its track rows and folds them back (the caret and the row carry an accessible name "Expand ..." or "Collapse ..."). A track that fails opens its step by itself, once, and stays visible even if the user folds the step again. A stage (Prepare, Separate, Listen, Transcribe) whose steps are all done or skipped can fold into one line, "Separate: 4 steps done" with its total time (from the first start to the last end of its steps), and opens with a click or a key; it folds by itself when it finishes while the dialog is open and, on a screen with less than 800 logical pixels of available height (`SHORT_SCREEN_HEIGHT`), every finished stage is folded from the start. A stage that is not done cannot fold. What the user chose is kept while the dialog is open and overrides what the dialog decided; the choice is not saved.
- **Footer**: while it runs, "Not finished yet: N steps left" with "Run in background", which closes the dialog while the jobs go on; when everything is done, "Finished: every step is done." with "Open work" (primary) and "Close".
- "Open work" opens the work in the player and closes the dialog. If something fails, the footer says so and offers "Retry"; "Open work" is still available if the fetch finished. In an import without a name, the work becomes a project (with the title of the video) when no job of the import is left running or queued, because moving the folder earlier would leave the running steps without a work; until then "Open work" stays disabled.
- Reopening: double click on the provisional card of the library, "Show import progress" in its menu, or the arrow button on the fetch card of the jobs panel.
- All the texts follow the language change live (`live_text`).

## Piano sound

Every MIDI that the app turns into audio (the transcription, a MIDI work, a score) is rendered by `src/zapada/audio/soundfont.py`, the only place that decides what it sounds with: first the open piano and, if it is not installed, FluidSynth with the first General MIDI soundfont found: GeneralUser GS in the sounds folder, the one an installed app brings, then FluidR3_GM, default-GM and TimGM6mb of `/usr/share/sounds/sf2`.

- **Open piano**: Salamander Grand Piano V3 (Alexander Holm, Yamaha C5, SFZ, 16 velocity layers, FLAC 48 kHz 24 bit, release and string resonance samples, pedal by CC64), license CC-BY-3.0: it can be redistributed and used commercially crediting the author and with the derived work saying so (the credit is in the About dialog). It is rendered with `sfizz_render` 1.2.3 (BSD-2-Clause, polyphony 256, 48 kHz, resampling quality 3). Official source: <https://archive.org/details/SalamanderGrandPianoV3>; the file `SalamanderGrandPianoV3_48khz24bit.tar.bz2` (1.45 GB, sha1 `90dfa11fa1f812a1cd956f38e66bc82820c918aa` published by archive.org, our own sha256 `04a4442f2432d846f7a6aaf7156e83e06a84342f4d7475e6e070587b3b28ef21`).
- **Installation**: `zapada-studio install-piano-sound` (idempotent) downloads the piano with 16 connections to `<sounds>/piano/salamander-grand-piano-v3/`, verifies the digests, and compiles `sfizz_render` from the official sources to `<data>/bin` and `libsfizz` (for the live piano) to `<data>/lib` (locations `bin` and `lib`). It needs cmake and a C++ compiler; Ninja is used if present.
- **Another instrument**: the environment variable `ZAPADA_PIANO_SFZ` points to another `.sfz`.
- **Level**: after rendering, the WAV is normalized so that its peak sits at -1 dBFS (without clipping), both with the piano and with the soundfont.
- **Discarded**: Piano in 162 (4.9 GB, the SFZ Instruments page does not show its license), Splendid Grand Piano (public domain, 77 MB, much less detail because of its size), Upright KW, Accurate-Salamander (derived from Salamander, 1.6 GB), Amethyst Imperial Grand (CC BY-ND samples, they cannot be modified) and the physical models (Pianoteq is commercial).

### Live piano

The MIDI is not heard as a rendered WAV stretched when the speed changes: the same open piano plays it in real time, with `libsfizz` 1.2.3 loaded through ctypes (`src/zapada/audio/sfizz_library.py`) and an audio output with a callback (`sounddevice` 0.5.6 on PortAudio, which on a typical Linux desktop goes out through ALSA and PipeWire; `src/zapada/audio/audio_output.py`). At 50 % the notes are twice as far apart and each one sounds with its usual timbre and pitch.

- **Why live**: stretching the audio of a WAV changes the attack and the tail of each note and sounds artificial at low speeds. Playing the notes at the speed of the clock does not alter any sample.
- **Process of its own**: the synthesizer, the scheduler and the output run in a separate process (`src/zapada/audio/live_piano_host.py`, created with spawn), with its own GIL. Apart from the interface process, the audio callback does not wait for the GIL behind Qt's repaint, which would empty the buffer at 60 fps. The app sends it through a Pipe the state of the clock (each change, about 25 times per second during playback), the notes, the transposition, the loop, the volume and when to open or close the output. The clock travels as the same immutable object in the system's monotonic time, which holds the same in both processes. The process ends with the close order, with the Pipe closed or if `os.getppid()` stops being the app (checked every 0.5 s); if it dies on its own, the app goes back to the WAV with the notice `live-piano-process-ended`.
- **Real time**: PortAudio's audio thread moves to `SCHED_FIFO` with priority 70 (below PipeWire's data thread, 88): directly if the user's `RLIMIT_RTPRIO` limit allows it (on a typical Linux desktop it is 95, through the audio group), otherwise it is asked of rtkit over D-Bus (`busctl`). Without either of them it goes on with normal priority and logs it. The process sets `RLIMIT_RTTIME` to 200 ms (rtkit asks for it and it cuts a hung audio thread). Without system configuration nor sudo.
- **Loading**: the SFZ is read once per run, in the piano process, when the window is shown (about 0.3 s and 55 MB; with playback the memory goes up to about 330 MB because sfizz reads the rest of each sample from disk). Until it is ready, or if it fails, the app goes on with the rendered WAV and warns only once with the reason (codes `live-piano-*` in docs/formats.md).
- **Sync**: the engine (`src/zapada/audio/live_piano.py`, without Qt) reads the state of the playback clock (an immutable object that is replaced whole, without locks) and in each block of 256 frames (5.3 ms at 48 kHz, PipeWire's quantum) it plays the events that fall in what that block is going to sound, each one at its exact sample. The position is computed for the instant the block is heard (the DAC time that PortAudio reports), so the output latency is compensated.
- **Jumps, loops and pause**: a jump (back more than 50 ms or forward more than 250 ms) cuts what is sounding and continues from the new position with the pedal that corresponds; the end of an A-B loop is predicted and cut inside the block; the pause releases the notes and the pedal with their natural release. On pressing play, the notes between the clock's anchor and the first heard block sound at the start of that block instead of being lost.
- **What is heard**: "MIDI" plays only the live piano and mpv stays silent (the video goes on at the chosen speed); with the live piano the source is whole or nothing, not per track. A MIDI or score work has no recording: the live piano sounds in any mode, and if it has no `audio.wav` mpv plays a silence source of the work's duration to drive the clock.
- **Volume**: mpv's volume is cubic; the piano uses the same curve and a fixed factor (+8 dB) that brings its peak close to that of the normalized WAV. The transposition shifts the sent notes (those sounding are released first).
- **Measured** (machine with an average load of 70 to 86 from other processes): SFZ loading 0.3 s and 55 MB; the render costs 11 % of a core at 100 % and 2 % at 25 % (offline); block of 256 frames; with its own process and real time, the "low" buffer (the output reports 10.7 ms) gives 0 underruns in 60 s at 100 % and at 25 %, with the app repainting at 60 fps, both with an average load of 4 to 14 and with 40; the callback takes at most 3 ms and enters with less than 1 ms of wait. The piano process takes about 30 MB plus the SFZ.
- **Another libsfizz**: `ZAPADA_LIBSFIZZ` points to another copy of the library (by default `<data>/lib/libsfizz.so.1`).
- **The WAV stays**: for exporting and as a fallback when `libsfizz` is missing, the piano is missing or the audio output cannot be opened.

## Sound of each instrument

In a separated work, "MIDI" is not limited to the piano: each track set to MIDI whose part has notes (bass, drums, strings, winds, voices) is heard as MIDI with the sound of its data entry, in its mixer lane, with its M, S, volume and pan and with Play along the same as the recorded track.

- **Single table**: `src/zapada/audio/instrument_sounds.py` decides what each entry of the catalog sounds with (`INSTRUMENT_SOUNDS`) and, for a generic entry (staff, tablature, roll), the family of its curated unit (`FAMILY_SOUNDS`); without an entry or family, the piano. Each sound has a General MIDI 1 program (MIDI Association numbering, from 1) and, if one was chosen, an SFZ relative to the sounds folder (`ZAPADA_SOUNDS_DIR`, by default the `sounds` folder of the app's data), in `<family>/<library>/<file>.sfz`. First the SFZ with `sfizz_render`; if it is not installed (or sfizz is missing), FluidSynth with the GM program and GeneralUser GS 2.0.3 (S. Christian Collins, its own license that allows using it for free in software projects, `gm/generaluser-gs/GeneralUser-GS.sf2` in the sounds folder), and if that one is not there either, FluidR3_GM (`fluid-soundfont-gm` 3.1, Frank Wen, MIT license according to `/usr/share/doc/fluid-soundfont-gm/copyright`). A library is added by putting its files in the manifest of the packs (see below) and its path as the second argument of `gm()`; `tests/test_part_audio.py` tests it.
- **Which library sounds for each entry** (measured with `tests/test_installed_sounds.py`, which renders notes across the whole range of each entry and requires 0 missing samples, audio on each note, the fundamental within 50 cents and that the 12 drum pieces the app uses sound). A note outside the sampled range of the library is brought inside by octaves; some libraries map the written pitch and not the sounding one, and the entry carries the measured offset (`note_offset`):

| Entry | Library (license) |
| --- | --- |
| Piano | Salamander Grand Piano V3 (CC-BY-3.0), unchanged |
| Violin, viola, cello, bowed strings family | VSCO 2 CE, ensembles and soloist with vibrato (CC0) |
| Double bass | dsmolken double bass, bowed (CC0) |
| Flute, quena, piccolo | VSCO 2 CE (piccolo an octave lower) (CC0) |
| Recorder | VCSL Baroque Soprano Recorder (CC0) |
| B-flat clarinet, oboe, bassoon | VSCO 2 CE (CC0) |
| Soprano, alto, tenor and baritone saxes | MTG SoloSax, looped versions (CC-BY-4.0) |
| B-flat and C trumpet, French horn and brass family, tenor and bass trombone, tuba | VSCO 2 CE (CC0) |
| Diatonic and chromatic harmonicas | VSCO 2 CE, harmonica (CC0) |
| Harp, harpsichord | VCSL Concert Harp and English Harpsichord (CC0); the VSCO harp has note 30 detuned by 130 cents |
| Timpani, xylophone, marimba, vibraphone, glockenspiel | VSCO 2 CE and VCSL (CC0), with their octave offset |
| Synthesizer | Caveman Cosmonaut, oscillator 1 only with unison and full volume (CC0) |
| Guitar, 7 and 12 string, mandolin, bouzouki | Shinyguitar, acoustic microphone (CC0) |
| 4, 5 and 6 string bass | Black and Blue Basses, warm pluck, an octave up (CC0) |
| Drums and all the percussion | Naked Drums GM (CC-BY-4.0); it lacks note 50, which is sent to 48 |
| Organ, melodica, accordions, bandoneon, fretless bass, ukuleles, banjo, charango, cuatro, cavaquinho, bass clarinet, English horn, flugelhorn, euphonium, voices and choir | stay on General MIDI (GeneralUser GS): no open library chosen (design decision: voices, choir, organ, accordions and bandoneon sound better that way than with a poorly matched sample) |

Every library the instruments map is downloaded by the app (`runtime/sound_downloads.py`, manifest `sound_libraries.json` built by `scripts/build_sound_manifest.py` at pinned commits of each library's repository, with sha256 and size per file and the library's license file): the woodwinds pack (391 MB, flutes, recorders, clarinets, oboes, bassoons, saxophones, harmonicas) on the first start as an optional step, the others on request: `brass` 174 MB, `strings` 208 MB, `keys-and-mallets` 231 MB, and one pack per library for the sounds that are not orchestral: `drums` (Naked Drums, 341 MB), `guitar` (Shinyguitar, 438 MB), `bass` (Black and Blue Basses, 236 MB), `double-bass` (dsmolken, 136 MB) and `synth` (Caveman Cosmonaut, 101 MB). The builder reads each mapped SFZ as a player does (includes in place, definitions that change between regions, `$sample_dir` with the entry's `samples_dir`, generated samples such as `*silence` skipped) so a pack carries only what the SFZ loads, and it ends without a library copied by hand. No pack is reachable only from the command line: when a part on the stage, or a track read as another instrument with "View as", would sound with a pack that is not downloaded, a notice offers the download (once per pack and session) and the job runs in the queue, with its progress in the jobs panel (`app/tasks/sound_packs.py`, the same `zapada-studio install-sounds <pack>` step); meanwhile the part sounds as General MIDI and, when the job ends, the parts are rendered again. Settings, "Instrument sounds", lists the packs with their size, whether they are downloaded and a Download or Remove button (Remove deletes only the files the pack downloaded). A track read as another instrument is synthesized with the sound of that instrument (note playback, play along and the preview of the viewers; `list_note_parts` takes `read_as` from view.json), and changing it renders the parts again; the separated audio of the track does not change. Until a pack is there, its instruments sound as General MIDI (GeneralUser GS, then FluidR3_GM). The alto and bass flutes, the clarinets in A and E flat, the contrabassoon and the sopranino recorder reuse the sample of their family at the sounding pitch (a note below the sampled range is brought up by octaves, so the lowest notes of the contrabassoon and bass flute sound an octave or two high).

- **Drums**: the percussion entries (drums, and a percussion part without an entry) go to GM channel 10, the standard kit of the soundfont (in SFZ, Naked Drums). **Voices**: each register takes "Voice Oohs" (54) and the choir "Choir Aahs" (53): a sung melody is heard as a voice without lyrics. **Entries without a GM program**: the closest one (the quena and the melodica, flute and harmonica; the charango, the cuatro and the cavaquinho, nylon guitar).
- **Render**: `src/zapada/audio/part_audio.py` (`zapada-studio render-parts <work>`, without Qt) builds the MIDI of the active notes of each lane (those left by the chosen Sensitivity and Engine) and renders it at the rate of the stems; the result is trimmed or padded to the length of the track and matched in RMS to the audio of that track (if it is almost silent, to -20 dBFS), with the peak limited to -1 dBFS. It stays in `midi/renders/` (docs/formats.md, "Renders of the parts").
- **In the app**: on setting a track to MIDI (or all of them), `PartRenderer` (`src/zapada/app/player/part_render.py`) looks at the cache and, if a render is missing, runs `render-parts` in the background with the progress in the audio panel; if all are up to date it launches nothing. When the notes of a part change (a transcription finished, another Sensitivity or another Engine) it is requested again: only the parts whose key changed are rendered. A separated work without a piano source already sounds in MIDI with its parts.
- **Mix**: each render enters the mixer as the source `<track>#midi` (`part_term`). Its gains come from `part_gains` (`src/zapada/audio/mix_state.py`) with the same rules of M, S, volume, parents and children and Play along as the recorded track, and only for a track whose source (own or inherited from its parent) is MIDI: its recorded track is muted (`mix_state.recorded_state`) and only the render sounds, while the other tracks play their recording (a MIDI parent also silences its children without a render). A track without notes or without a render keeps its original sound. The meters of each lane show the maximum of the two. Optimize and the audio and video exports follow each track's source (`mix_state.playback_mix`): a track with the MIDI source is mixed from its up-to-date render (`part_audio.current_renders`) in place of its recording, with the same gains, pans and equalizers as the live mix; an export without a live mix (the saved mix of work.json) does the same with the renders on disk, and Optimize explains that one must switch to Original only while the rendered transcription or the sister lines of a line that is not clean sound. While the renders sound, the source label of the tracks panel says that each part with notes sounds in MIDI with the sound of its instrument.

### Resources

Measured on a 24-core desktop (average load of 8 to 11 from other processes, so the times are high and noisy) on a copy of a funk work (232 s, 12 parts with notes):

| Part | Sound | s / CPU s / RAM |
| --- | --- | --- |
| lead_vocals, backing_vocals | GM with GeneralUser GS | 1.5 s / 1.8 s / 66 MB |
| drums | Naked Drums (64 voices, quality 1) | 17.9 s / 18.4 s / 613 MB |
| bass | Black and Blue pluck | 1.5 s / 1.4 s / 324 MB |
| guitar | Shinyguitar | 2.6 s / 2.6 s / 459 MB |
| piano | Salamander | 19.6 s / 19.6 s / 681 MB |
| other/violin, viola, cello | VSCO 2 CE | 0.6 to 1.5 s / 52 to 124 MB |
| other/synth | Caveman Cosmonaut | 22.4 s / 21.9 s / 1539 MB |
| other/percussion | Naked Drums | 0.7 s / 116 MB |
| other/wind | MTG SoloSax (alto) | 0.4 s / 66 MB |
| **In series** | | 71.5 s, CPU 71.7 s, peak 1539 MB |
| **Full `render-parts` (4 at a time)** | | 37.3 s, 281 % of CPU, peak 1576 MB |

- **What it costs**: a large SFZ is paid for when loading it (the Caveman synthesizer reads 1.5 GB of samples: 22 s and 1.5 GB even if the part has 286 notes) and, in the drums, for the live voices (long cymbals): with 256 voices and quality 3 the drums took 44 s, with 64 voices and quality 1 they take 18 s and the difference between the two renders is -56 dB (inaudible). That configuration is that of the percussion entry (`polyphony` and `resampling_quality` of `InstrumentSound`); the rest uses the piano's (256 voices, quality 3), because in the synthesizer neither the quality nor the voices change the time (it is the loading).
- **Decision**: the total of the work is dominated by the slowest part (the synthesizer, 22 s in series, and the piano, 20 s), so 4 at a time is what pays off (`DEFAULT_WORKERS`), with the SFZs first so that the three heavy parts start together and the light ones go into the fourth slot. Since one part can take 1.5 GB, `RENDER_RAM_MB` (what is reserved per render) is 1600 MB: with little free RAM fewer parts are rendered at a time. Sampled sounds double the total time (from 20 to 37 s on the loaded 24-core desktop) and the RAM peak, in exchange for each instrument sounding like itself; `ZAPADA_RENDER_PARTS` changes it.
- **Measured parallelism** (with the synthesizer sounds only, on a band work of 232 s with 12 parts with notes): FluidSynth takes 0.85 to 2.5 s per part with 110 to 130 % of CPU and 172 MB; sfizz with the Salamander piano, 17 s with 97 % of CPU and 699 MB (a large SFZ costs about 10 times more than FluidSynth). The whole work: 1 at a time, 40.3 s (108 % of CPU, peak 707 MB); 4 at a time, 20.5 s (227 %); 6 at a time, 18.45 s (286 %, peak 937 MB); 4 at a time with the sampled ones first, 18.24 s. The total is dominated by the longest part, so more than 4 does not help. `pick_workers` never goes beyond 6 (`MAX_WORKERS`), the cores or the free RAM, and each render is its own sfizz or FluidSynth process (outside the GIL).
- **Cache**: with everything up to date, 0.24 s (it only computes the keys). The 12 parts take about 90 MB in FLAC.

## Tracks and Play along

A work separated into instruments (with `Transcription/stems.json` and more than one track) has a mixer and Play along. A work of a single track, or one not separated yet, does not have them: neither the Tracks section nor the switch appear, and their shortcuts warn "This work has a single track..." with the way to separate it.

**The video loads even if it is not seen.** mpv does not open the media (nor its audio) until the video widget creates its render context, and that happens only when it is shown. If the saved view hides the video (`panels.video` false) or the multitrack hides the stage, the first play would sound mute until a part was opened. That is why `WorkView` keeps the frame and the stage in view (`Stage.set_awaiting_render_context`) until the media loads, and only then applies the chosen layout.

**Header chips** (next to the title): "7 tracks" (or "1 track" in a work without separation; the tooltip says which ones): it counts the lanes of the multitrack, the parts that are seen (the same count as "All parts"), not the nodes of the track tree; `MultitrackSection` gives it with `WorkChips.set_lanes`, "Notes: piano, bass, ..." with the names of the parts that have transcribed notes and "Score" if the work has MusicXML. A click on the tracks opens the Tracks panel (or Work, to separate); on the notes it shows the roll; on the score it shows the staff.

**Tracks panel** (sidebar, `T` opens and closes it):

- At the top, 3 mix shortcuts: All, Without my part and Only my part. The one that describes the current state stays checked; if something is changed by hand, none. Without a chosen part, the last two open the Play along panel to choose it. Below it says whether the original recording sounds (with everything sounding) or the mix of the tracks.
- One row per track, in the order Vocals, Drums, Bass, Guitar, Piano, Other (without those the curation sent to Discarded, which still sound in the original recording), with its color, its icon, the name, M (mute), S (solo), the volume (0 to 100 %) with the track's meter (with the multitrack, M, S and volume are in the header of each lane and the rows that have a lane only show the name and the notes; the help says "The mix of the tracks plays. M, S and volume of each track are in its lane.") and the notes button (`notes_button.py`). With notes, it opens the track on top in its native viewer. Without notes and if possible, it carries a + and transcribes it (it queues `transcribe-track` like "Transcribe" of the Part menu; the piano runs its usual step). While it runs, a ring around the icon shows the real progress of the job and the tooltip the percentage ("Transcribing: 42 %", or that it is waiting its turn). If it fails, the error icon and the reason in the tooltip, and a click tries again. If it cannot be transcribed (a silent track, the drums without their pieces, a unit without its file) it stays off with the reason; the drum pieces and Vocals with lead and backing are not parts and stay off with "No notes yet". The curated units of Other also have their button. Drums opens into its 6 pieces and Vocals into lead and backing (the arrow on the left); muting the parent leaves the children in dotted M (they are silent by inheritance) and muting a child lets the others sound. The track the user plays carries the label "I play" and says how it sounds.
- **What was found in Other** (with `stems/curation.json`): Other opens into its curated units (Organ, Winds, ...) with the same parent and children logic as Drums and Vocals; a family (Winds in a band work) is one track (one row, one lane, one part and the notes of the whole family) until the person splits it into its instruments; split, it is one more parent, with Trumpet and Sax as tracks of their own (M, S, volume, pan, notes and Play along take effect from the first touch, with the same rules as Drums); its arrow only folds or unfolds the rows, it comes unfolded, does not change the sound and the fold lasts only for the session. The children always have their lane in the multitrack. `subdivision.explained` of the curation stays as data. Other says how many instruments were found and an SW track with a folded head, how much it adds from Other ("+1.1 dB from Other"). Each unit says "Not confirmed" until it is confirmed, "Doubtful: see below" if it is doubtful, "Recovered by you" or "Also in Bass". The three dots button of the row opens its options: "Confirm: it is Organ", "Remove: leave it inside Other" (it goes to discarded and its sound stays in Other) and, on an SW track, "Return Electric guitar to Other" or "Add ... back to Guitar".
- **Split into instruments or lines**: splitting is optional and per track, and the choice is saved in the work (`split` and `join` in the `user_decisions` of `stems/curation.json`). Below the tracks, a card for each family with 2 or more instruments that is still one track ("Winds: The separation found 2 instruments in it. It sounds as one track.") with "Split into instruments": its instruments become tracks of their own, with their rows, their lanes and their parts, and the ones without notes are queued for transcription at once. The same card offers "Split into lines" for a section whose transcription found 2 or more lines (Trumpet 1, 2, 3; Choir 1, 2), and its lines become tracks (see "Sections: lines"). The row menu (three dots) has the same choice and its way back: "Split into instruments" or "Split into lines", and "Join its instruments into one track" or "Join its lines into one track"; so does the command palette ("Split Winds into instruments"). Joining keeps the notes of each instrument on disk: splitting again shows them without transcribing. Limits: a work without `curation.json` cannot save the choice and keeps its sections as one track; the lines are still computed when the section is transcribed, split or not; an older version of the app cannot read a curation with these decisions.
- Below the tracks, "QUESTIONS (n)": one card per doubtful unit with one button per candidate; the answer gives the unit that name, its icon and its data entry. "Discarded (n)" (closed by default) lists what the curation did not keep as a track, with the type and the level (the whole reason in the tooltip) and "Recover" on those that kept audio (those below -30 dB cannot be recovered and say so). All the decisions stay in `user_decisions` of `curation.json` (docs/formats.md) and the mixer switches sources live without cutting. The same decisions are in the command palette (`Ctrl+K`, group Tracks and Play along), each one with the name of the track: "Confirm: it is Organ", "Remove Organ: leave it inside Other", "Return Electric guitar to Other", "Accordion or bandoneon (doubtful): it is Bandoneon" and "Recover Viola" (`TracksPanel.curation_commands`, which also builds the menu of the row). They have no shortcut and are not in the shortcuts table: they depend on what the curation of the open work found.
- **The 6 SW tracks are also curated** (`curate-stems`): the empty ones or leaks of another track are in "Discarded (n)" with the name of the row ("Piano") and its reason, and "Recover" (tooltip "Bring it back as a track of the mixer") returns them as a mixer row without cutting the sound. If EfficientAT hesitated between drums and percussion, "QUESTIONS" brings "Drum kit or percussion (doubtful)" with the buttons Drum kit and Percussion; answering Drum kit queues DrumSep in "Complete missing steps". The percussion is a single row, "Percussion", with the timpani icon and without pieces.
- **Sensitivity**, on the same line as "Discarded (n)", to the right: a button with the current level ("Normal ▾") and a menu with Normal, High, Very high and Highest (the app's segmented control in its narrow form). The higher, the more faint tracks and instruments stay (and the more leaks). Changing it curates the work again in the background with the saved envelopes, without separating or loading models (seconds), respects what was recovered, removed and answered, saves the level in `curation.json` and the mixer switches its sources live; while it curates, the control stays disabled. It appears in every work with `curation.json`.
- At the bottom, "Optimize": it renders the current mix so that playing it costs the same as a file. It shows "Optimizing...", "Optimized" and, if the mix is changed afterwards, it warns that the optimized file no longer matches and offers to do it again.
- Right click: on M or S it turns them off, on the volume it returns it to 100 % and on the shortcuts it goes back to All.

**Play along** (header): a switch, off by default (the work just opened sounds complete), and the part button ("Choose my part", "Piano: muted" or "Piano: guide 20 %"). Turning the switch on without a chosen part opens the panel to choose it. It is enabled only with at least 2 remaining tracks (not discarded), in any mode (`track_tree.can_play_along`): with only 1, the switch, the part button and the shortcuts Without my part and Only my part stay visible but disabled, with the reason in the tooltip ("Play along needs at least 2 tracks: ..."), and `Y` or the palette say it in a notice; on recovering a track or raising the Sensitivity it is enabled live. The Tracks panel stays in a separated work even if 1 track remains, to recover from Discarded. The panel has:

- The tracks of the song as the same tree as the mixer, and "Nothing, I just listen" to play none. Vocals, Drums, Other and a curated family (Winds) appear once, closed, with a caret that opens their children indented below them (lead vocals and backing vocals, the drum pieces, the curated units of Other, the lines of a section). Choosing a family is choosing its whole track; choosing a child, only that child: choosing Trumpet mutes or leaves as a guide only the trumpet and proposes the unit's instrument (`trumpet-bb`). The keys `1` to `6` choose the first 6 rows in sight, numbered on their right. When the part becomes a child (from the palette, a viewer or a saved work), its families open so it shows; closing them afterwards is respected.
- The 9 families of the instrument catalog with their count, which open into their instruments, and a search box (ignoring accents and case). Choosing an instrument without a track of its own turns off the track that contains it and says so ("... has no track of its own: it sounds inside Other").
- "My part sounds": Muted or Low guide; the guide sounds at 20 % by default, with a slider from 5 to 50 % (right click goes back to 20 %).

Everything is saved per work in the `mix` block of `work.json` (format in docs/formats.md), a moment after the last change and when closing the work. The player (`PlayerController`) owns the state of the mixer and its saving, including the open families and the instrument chosen without a track of its own: the interface (`mix_view.MixSection`) asks it for each change through the API below and redraws when it notifies. The tracks of the panel are those of the manifest the player could load (`track_names()`); if the saved part no longer exists, it is deleted. The meters receive `track_levels_changed` while the mix sounds; with the original sounding (All) or with the optimized file they stay at 0, because there are no levels per track. "Optimize" queues the `mix-proxy` job in the jobs panel (with its progress and its cancellation); if there is nothing to optimize (the original sounds) or the tracks are still loading, it says so and the button goes back to "Optimize". The tracks come from a single function, `track_tree.build_track_tree`, from `stems.json`; the curated units of Others are added there.

### Undo in the mixer

Each change of the mixer that moves the sound (M, S, a volume, an All, Without my part or Only my part shortcut, Play along and its part, guide mode or level) is an undo step. `Ctrl+Z` goes back to the state before the last step (M, S and volumes of all the tracks and Play along) and says "Mixer change undone"; `Ctrl+Shift+Z` or `Ctrl+Y` redo it. Dragging the same slider (a volume, the guide) within less than 1 s counts as a single step. The history belongs to the session: it keeps the last 100 steps (`mix_state.MIX_HISTORY_LIMIT`), it is not written to `work.json` and it is emptied when another work is opened. Opening or closing a family belongs to the view and does not count; neither does what a decision of the curation of Other drags along. If the step names a track the work no longer has (a unit removed afterwards), that track is forgotten.

`Ctrl+Z` shares the order with the hands (`undo_order.UndoOrder`): it undoes the last thing done, whether a hand correction or a mixer change. From the palette, "Undo the last mixer change" and "Undo the last hand change" undo only that history. With nothing to undo, the status bar says "Nothing to undo".

## Track mixer

The track mix does not sound through mpv's audio graph. The tracks are read in Python, summed in a single audio callback and go through a single Signalsmith Stretch instance (`zapada-stretch`, our C library around it, through ctypes). mpv does not stretch the audio when the mix sounds (its audio stays silent and mpv keeps driving the video clock). The reasons, measured with `ao=null` or `ao=pcm` to a file on a copy of the tracks of a band work (RMS measured with ffmpeg astats):

- **lavfi-complex graph with external tracks** (`audio-add` and `amix`): mpv accepts the graph and returns it when read. With one volume at 0 the output goes down to a single sine, so the mixing works.
- **Live commands on the graph**: `af-command` on the lavfi-complex graph fails with code -12 (not supported). Only the `af` chain admits live commands, and that chain receives a single input stream, so it is not enough for N tracks.
- **Rebuilding the graph to change a volume**: the call costs 0.09 to 0.15 ms in mpv, but it cuts the sound (next section).

### Dropout when rebuilding the graph (measured in real time)

Output to a PipeWire null sink of our own (`pactl load-module module-null-sink sink_name=zapada_null`, unloaded at the end), mpv with `ao=pulse` and `audio-device=pulse/zapada_null`, and the recording of the sink monitor with `parec` (float32, 48 kHz, stereo). Source: a 440 Hz sine (original) and a 220 Hz one (extra track), 15 s. Gain changes at 4, 7, 10 and 13 s rebuilding the `lavfi-complex` graph (`amix`). Analysis: per 50 ms window, fit of 440 and 220 Hz and residual.

- Each change arrives at the right instant (the gain shows in the amplitudes).
- Rebuilding the graph costs between 0.9 and 1.3 ms on mpv's control thread.
- The base residual (without changes) is about 1e-5. With each rebuild a 50 ms window appears with a residual of 0.012 to 0.060 (over an amplitude of 0.088), 1.3 s after the change in all four times. The control does not have that pattern (its high windows are at the start and at the end).
- Conclusion: rebuilding `lavfi-complex` cuts the audio audibly, and `af-command` does not work on that graph either (error -12).

That is why the live mix uses the engine described above and mpv's graph is not used for it.

### Mix connected to the player

What sounds: everything that is heard of a work with audio goes through our own engine once its tracks are loaded. Besides the tracks the mixer carries `original` (`Transcription/audio.wav`), the audio of each part with MIDI (`<track>#midi`) and `transcription` (the rendered MIDI, `Transcription/midi`). With the mixer on "All" (all the tracks at their default value and Play along off or without a track) `original` sounds and the tracks stay at gain 0 (they are read only for their meters); any other state sounds the tracks. With some track on MIDI, without the live piano and without parts, `transcription` sounds. mpv stays silent (`mute`), with an empty `af`, without pitch correction and `pitch=1`, and only resamples at the speed to drive the video clock. There is always a single stretcher working, the mixer's (in the coupled mode none: it resamples). Until the mixer has loaded, or if it fails, mpv plays the original with its own stretcher (see "Pitch and tempo").

Processes: the mixer runs in its own process (`zapada.audio.mix_host`, started with spawn by `app/track_mixer.TrackMixer` the first time a work with tracks opens), with its GIL and the audio thread in SCHED_FIFO, like the live piano. The app sends it orders through a Pipe and receives about 30 times per second the position being heard (seconds of the work with their monotonic instant) and the level of each track. `PlayerController` decides what sounds and when.

Sync:
- While the mix sounds, the app's clock follows the mix (its reports); in pause it follows mpv (frame by frame and jumps).
- On resuming, the mix jumps to where the clock stayed and starts.
- A jump with the mix sounding leaves it silent at the destination until mpv reports `playback-restart` (the new frame is already there); if it does not report within 1 s, it goes on anyway.
- If the video is more than 80 ms away from the mix, mpv jumps to where the mix sounds (at most once per second).
- After a jump the stretcher is primed with the real audio before the destination (`outputSeek`), so each sample comes out when the work's time says. Error measured with an impulse: under 2 ms in the independent mode (unit tests of `stretch.py`, also after a restart) and 0 in the coupled one (soxr).
- The A-B loop is resolved inside the engine (the input goes back to A without restarting the stretcher) and in the work's time.

Output limiter (`audio/limiter.py`, `PeakLimiter`): the last stage of the mixer's output chain, after the sum of the tracks, the metronome, the count-in and the master volume and just before the samples go to the device. The stretcher raises peaks by about 1.35 times (+2.6 dB), so a loud original at full volume would clip when transposing or changing the speed; the limiter keeps every sample at or below -1 dBFS. It is a lookahead brickwall peak limiter with a stereo-linked gain (the peak of both channels together, so the image does not move): 2 ms of lookahead with a smooth attack ramp that reaches the full reduction exactly at the peak, and a release of 75 ms. It is vectorized per block (no loop over samples, state kept between blocks) and costs about 80 us per 512-frame callback (p99 about 120 us), under 1 % of the 10.7 ms the block lasts. Below the ceiling it does nothing: the signal comes out bit-identical, only delayed by 95 frames (2 ms at 48 kHz). That delay is added to the latency the output reports for the playhead (`MixOutput._lead_seconds`). The meter of the output (master peaks) reads after the limiter. The offline renders use the same class in `write_mix_range` (audio export, video export and the Optimize proxy) and compensate its delay, so the files keep their exact length; the live output does not limit twice in a harmful way, because a proxy that already respects the ceiling passes through the live limiter untouched. Nothing written to the work folder changes.

Optimize proxy: `start_optimize()` renders the current mix (gains, speed, transposition and mode) as the CPU job `mix-proxy` in the jobs panel, with progress and cancellation; when it finishes the mix continues from the proxy at the same point (`optimize_ready`). Any change of that configuration goes back to the live mix, cancels a render in progress that is no longer valid and notifies with `optimize_invalidated`. If the proxy of that configuration already exists, it is used right away. File format in docs/formats.md.

State per work: it is read from `work.json` (`mix` block) when the work opens and saved 300 ms after the last change (and when closing it).

Measurements:
- Video-mix offset after 20 jumps (headless mpv with `ao=null`, all-intra video at 25 frames per second, mixer with null output): median 19 ms, maximum 35 ms, no drift correction needed. With the real card it is unconfirmed by ear.
- CPU with the 14 tracks of a band work (357 s) at 0.8x, all the children sounding (the worst case), the real mixer process (`run_mix_process`) with output to a null sink of our own through PortAudio and PulseAudio with SCHED_FIFO 70, 20 s from 30 s, with the machine shared (load 4 to 5): 5.8 % of a core, 0 buffer underruns, longest callback 19.5 ms (the first after the jump).
- The same with 8 tracks at 0.5x for 60 s: 4.2 to 4.7 % of a core, 0 buffer underruns in 2 runs, longest callback 9 to 21 ms.
- Callback (blocks of 512 frames, 11.6 ms): the first one after a jump primes the stretcher with 120 ms of real audio and reads the first block of every track, so it is the longest; it falls inside the silence of the fade and gave no measured buffer underruns. Each track decodes its block of 16384 frames in a different callback (offset per track) so as not to add up all the reads in one.
- Render of the proxy of the same work with 6 tracks at 0.8x (447 s of audio, FLAC included): 13.5 s of wall clock on one core.
- PortAudio with PulseAudio reports latency 0 on the stream; the lead per callback (`outputBufferDacTime - currentTime`) is 5 to 10 ms and it is the one the heard position uses.

Player API for the interface, in `PlayerController` (`app/player/controller.py`, with the track mix in `app/player/mix_control.py` and Optimize in `app/player/proxy_optimization.py`):
- Signals: `mix_state_changed(object)` with the new `MixState`; `track_levels_changed(dict)` with the level from 0 to 1 of each track about 30 times per second while the mix sounds (all at 0 when pausing; with the proxy there are no levels per track and they arrive at 0); `optimize_ready()`; `optimize_invalidated()`; `optimize_stopped()` (the job finished without a proxy: it failed or was cancelled).
- Mixer: `set_track_volume_percent(track_id, volume_percent)` (0 to 100), `set_track_pan_percent(track_id, pan_percent)` (-100 to 100), `set_track_muted(track_id, is_muted)`, `set_track_solo(track_id, is_solo)`, `apply_preset(MixPreset)`, `set_play_along(is_enabled)`, `set_my_part(track_id | None, instrument=None)` (`instrument`: the catalog instrument if it is not the track itself; it does not change the sound), `set_part_mode(PartMode)`, `set_guide_level(level)` (0.05 to 0.5), `set_expanded_tracks(track_ids)`. A track the work does not have is a `ValueError`.
- Curation of Other: signal `curation_changed()` after each decision; `curated_tracks()` (the `CuratedTracks` read, or `None`), `mix_track_ids()` (the tracks of the manifest plus the curated units: those that accept M, S, volume and Play along), `record_curation(key, action, choice=None, instrument=None)` (it saves the decision in `curation.json`, reads it again and, if the set of files changed, sends the mixer the `sources` order, which rebuilds the mix live at the sounding position without closing the output). The `load`, `sources` and `gains` orders also carry the gain with which each unit is heard, for its meters.
- Queries: `mix_state()`, `track_names()` (in the order of the manifest), `is_original_active()`, `is_optimized()`, `start_optimize() -> bool` (False if there is nothing to optimize).
- Life cycle: `WorkView` calls `attach_job_queue(queue)`; `MixSection` calls `open_mix(paths, work_id)` when opening the work, `close_mix()` when closing it and `reload_mix_if_stems_changed()` after each finished job of the open work. The interface tests pass `WorkView` a double with the same API (`tests/mix_player_double.py`, through `mix_player_factory`).

## Mix and audio export

- **Equalizer per track**: each strip of the mixer has an EQ button with 5 knobs (low and high shelves, mids with their frequency, high pass). Right click leaves each one flat. It sounds the same live, in the Optimize proxy and in the exported video and audio. Measured cost: 0.063 s of compute for each minute of a stereo track with the 5 bands active (about 1000 times faster than real time), without extra memory.
- **Export audio**: Ctrl+Shift+E, Export panel or the palette. It chooses the mix and/or tracks, 24-bit WAV, FLAC or MP3, the whole work or the A-B loop, and runs as a queue job (`export-audio`). The exported mix uses the same computation that sounds. The tracks are the mixer's tree (`audio_export.exportable_tracks`, from `track_tree.build_track_tree`), each listed once: Vocals, Drums and Other come closed and their caret opens their children (lead vocals and backing vocals, the drum pieces, the instruments taken out of Other). Checking a family exports its whole track; checking a child, that child alone. A track without its file on disk stays in the list, off. The curation's discarded tracks and the lines of a section are not offered.
- **Export score**: "Score..." of the Export panel (`score_export_dialog.py`). "All parts" exports the full score; "Chosen parts" (off in a work with fewer than 2 parts with notes) shows the same track tree as Export MIDI (`track_checklist.py`, shared by both dialogs) and exports one score per checked part, for example a sheet for the bass player. PDF and MusicXML are checkboxes (PDF by default, both allowed), with the folder (Choose...) and the name; each part is saved as `<name> - <part>`. On accept the score is made first if it is missing or outdated, with progress (`ScoreActions.export_to_folder`, the same on-demand path as the other score actions; PDF also asks for the MuseScore add-on if it is missing), and then the `export-score` job is queued (contract in docs/formats.md, "Score export").
- **Export MIDI**: Export panel or the palette. It opens a track list with the same tree as the mixer (`midi_export.midi_tracks`, from `track_tree.build_track_tree`; the dialog is `midi_export_dialog.py`): families come closed with their caret, the children indented under them, and the tracks with notes start checked (one without notes is listed, off). A family check checks or unchecks all its children and shows a dash while only some are checked. Without a checked track the Export button stays off; then it asks where to save and queues `export-work` with one `--track` per checked track.

## Robustness of the mix and the viewers

- **Mixer**: each `MixOutput.start()` and `SoundDeviceOutput.start()` forgets the id of the previous audio thread (each new stream has a new native thread) and only then asks for real time with the current thread; if the thread no longer exists, `make_thread_realtime` logs it and goes on with normal priority, it never brings the process down. If the mix process ends anyway, `TrackMixer` gives it up as lost and `PlayerController._on_mix_process_ended` restarts it with the current state (gains, solo, mute, position and speed), up to 3 times per minute; if it cannot, it warns in the interface.
- **Viewers**: `RhiCanvas.paint_guarded` wraps the drawing of each frame. An error is logged only once (with the class, the size and `describe_state()`), the viewer stops drawing and shows "This viewer could not be drawn" until its data change (`clear_render_error`, which `set_string_scene` and being shown again call). In the string viewers, notes with a string outside the scene's tuning are a `StringSceneError` (an `IndexError` on each frame would end in a SEGV after 25 s), and a scene without a tuning yet draws nothing. `tests/test_viewers_sweep_e2e.py` goes with real clicks through each part with each viewer and draws the frame of all the viewers in view at several moments.

## Report a problem

Action `report_problem` ("Report a problem...", without a key of its own): it is in the command palette (`Ctrl+K`) and as a button at the foot of the shortcuts dialog (`F1`). It opens `problem_report_dialog.py`: description (required, from 10 to 5000 characters), optional email to reply to you (validated), the checkbox "Attach technical information" (checked) and the button "See what is sent", which shows the exact JSON of the diagnostics (it is built only once, so what is seen is what goes out). Sending validates the fields and sends the report in a worker thread (`LatestTask`), without freezing the interface; when it finishes it shows the report number. If it fails (no connection, captcha, report limit, server), it says the reason and offers "Open an issue on GitHub" (a new issue with prefilled title and body; the diagnostics go only if the URL does not get too long) and "Write to contact@zapada.studio" (mailto). Neither opens by itself: only with the click.

**What is sent** (logic in `zapada.problem_report`, without Qt): the description, the email if you gave it and, if the checkbox is checked, the diagnostics: app version, operating system and version, architecture, Python and PySide6 versions, backend, GPU name and driver if there is one (`nvidia-smi`, `rocm-smi`, `xpu-smi`, PowerShell on Windows or `sysctl` on Mac) and the installed PyTorch version and which engines are installed. The app does not keep a log on disk, so no log is sent, except when the report is opened from a step of the Jobs panel (see "Report a problem from a step"): then a `job` section carries the step and the last lines of its output. Files or work names, environment variables or tokens are **never** sent; the user's home becomes `~` and their user name `<user>` in the whole diagnostics.

**Where it goes**: to the project's receiver (`zapada.project.reports_url()`, by default `https://zapada.studio/api`; it is changed with `ZAPADA_REPORTS_URL`). `GET /challenge` brings an ALTCHA v2 challenge (PBKDF2/SHA-256) that the client solves with `hashlib` (`solve_challenge`: it tries each counter until `PBKDF2(nonce + counter uint32 big endian, salt, cost)` starts with `keyPrefix`) and `POST /reports` carries the report with the solved payload (JSON `{challenge, solution}` in base64, the one altcha-lib v2 verifies). Responses: 201 with the number, 400 or 413 rejected, 403 captcha, 429 limit, 5xx server. It uses `urllib` from the standard library, with a 20 s maximum time per request.

Tests: `tests/test_problem_report.py` (unit, with the vectors of `tests/fixtures/altcha_v2_vectors.json` generated by altcha-lib 2.2.0, the version of the central captcha) and `tests/test_problem_report_e2e.py` (real clicks against a local HTTP server in a thread, with `QDesktopServices.openUrl` replaced). The tests never open a browser nor go out to the network.

## Harmony and structure

**Chords from the audio.** The `chords` stage reads the chords from the audio with NNLS Chroma and Chordino (Matthias Mauch), ported to NumPy in `zapada.chords` (11025 Hz, FFT 16384, hop 2048, Viterbi). It runs as its own engine process (`zapada-studio chords`), never inside the app, and writes `analysis/chords.json`, which the app reads. In the Notes view, the chords panel has the button "Read chords from audio", the Source (audio or notes), the style (names, degrees or both) and "Simplify" (triads). Each option goes back to its default with right click and is saved in `view.json`. The multitrack draws the same chords and the guitar and ukulele viewers write them with the same style.

**Suggested capo.** The "Suggest capo" button of the guitar and the ukulele chooses the fret that leaves the most chords of the song in open shapes and shows in its help which ones remain. It uses the chords of the song: without `chords.json` it reads them from the audio first.

**Structure.** The `structure` stage (which requires `chords`) gets sections by novelty on the chroma self-similarity, aligned to the bars, and labels them by repetition of the harmony and of the lyrics. The ruler of the multitrack shows the sections row: a click repeats the section, double click renames it and dragging a boundary moves it. What was corrected by hand stays marked and the app asks before redoing it. The command palette has the "Harmony" group.

**Accuracy on GuitarSet (real music).** Measured with `scripts/evaluate-chords-guitarset.py` on the 180 accompaniment takes ("comp") of GuitarSet (CC BY 4.0, Zenodo 3371780; 91.4 min; mono microphone), against the instructed chords of the dataset and with the bars of its beat annotations. Both sources are measured through the app's path: the audio with the `chords` stage (ported Chordino) and the notes with Transkun on the mix (`transcribe-piano-stem --audio mix`) read the way the multitrack reads them. mir_eval metric weighted by duration, with the chords reduced to major or minor triad:

| Source | Root | Triads | Mirex | Takes where it wins (triads) |
|---|---|---|---|---|
| Audio, ported Chordino | 66.3 % | 59.3 % | 60.2 % | 156 of 180 |
| Notes, Transkun | 25.4 % | 23.8 % | 24.6 % | 24 of 180 |

Unweighted (mean per take): audio 63.7 / 57.3 / 58.1 %, notes 25.0 / 23.5 / 24.2 %. That is why the audio is the default source. It is a single guitar: with several voices and drums the reading from the audio could be worse and it was not measured. By style (triads, audio against notes): Jazz 39.6 and 25.6 %, Funk 45.3 and 10.2 %, Bossa nova 51.7 and 23.5 %, Rock 69.5 and 26.0 %, Singer-songwriter 80.2 and 32.2 %.

**Cost.** Chordino: 0.39 s of compute per minute of audio on GuitarSet (0.5 to 0.6 s on the synthetic bench). Notes: about 26 s per minute of audio with the model loading, on the GPU. Structure (`scripts/measure-structure-cost.py`, a synthetic song of 3.73 min): 2.15 s in total, 0.58 s per minute of audio, RAM peak 345 MB. The chords and the sections do not use the GPU.

**Synthetic bench.** On 6 songs of 32 s with known chords (summed sines, `scripts/evaluate-chords.py`), the audio gets 100 % right and the notes 25.5 %; it does not count as a figure for real music. The section boundaries fall within 1 bar on synthetic songs; the structure was not measured with real music.

## Exports, work package and annotations

Every save dialog starts in the system's folder for what it saves: Movies for videos, Music for audio files and MIDI, and Documents for scores, chord sheets, work packages and logs. The home folder is used only when the system reports no such folder.

- **Export panel**, next to Export video (the same place as the audio export, without another dialog): MIDI of all the parts, the score (the Export score dialog) and Export package (with the checkbox to include the audio and the tracks). Each button asks for the destination and queues an `export-work` job that is followed in the Jobs panel; the score export is the `export-score` job. The shortcuts are in the command palette (Export the MIDI, the package; Import a package).
- **Library, Import package**: it opens a `.zapada`, creates the work in the projects folder and shows it in the list. If the package brings no audio, it queues the `fetch` step with the saved URL. The import of the zip runs in a background thread (`MainWindow.package_import_task`, a `LatestTask`): the window keeps responding and a fixed notice "Importing the package..." stays until it finishes; then the work appears in the list. Only one package is imported at a time (another request warns and does nothing). A broken package shows the same dialog with its stable code error (`package-*`).
- **Annotations**: Annotations panel of the sidebar (list, Add here, Edit, Delete; double click jumps to the instant) and a strip on the ruler of the multitrack where each note is a mark (a stretch is drawn as a bar). A click on the mark jumps to it and opens the dialog to edit it. Add here annotates the current position or the active loop. They are saved in `annotations.json` and travel in the package.
- **Measured cost** (a 24-core desktop, a synthetic 3-minute work at 44.1 kHz stereo with 2 separated tracks, original audio and `audio.wav`, made of noise, that is the worst case for FLAC and zip): MIDI of all the parts less than 0.01 s; package with audio 1.79 s and 114.2 MB; package without audio less than 0.01 s and a few KB; importing the package with audio 0.33 s. The cost is almost all disk and grows linearly with the audio; it does not use the GPU.
- Tests: `tests/test_annotations.py`, `test_midi_export.py` (with music21), `test_package.py` (round trip with and without audio) and `tests/test_exports_package_e2e.py` (real clicks: annotate, edit from the ruler, export the package, import into an empty library and see the annotation) and `tests/test_package_import_async_e2e.py` (real click on Import package with a slow import injected: the event loop keeps running and the work appears when it finishes; broken package with its error).
