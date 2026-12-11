# Zapada Studio

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/zapada-studio-dark.svg">
    <img src="assets/brand/zapada-studio-light.svg" alt="Zapada Studio" width="360">
  </picture>
</p>

Desktop app for learning songs by ear: open a video, an audio file, a MIDI file or a score and Zapada Studio shows you
the notes, separates the instruments and lets you practice with the song at any speed and in any key.

> **Beta.** Zapada Studio is in its first public version (0.1). It works, but expect rough edges: if something fails,
> choose "Report a problem..." in the command palette (`Ctrl+K`) or open an issue.

![A work open in Zapada Studio: notes falling onto the keyboard, with each hand in its own color](docs/images/work.png)

## What it does

- **Library of works.** Each work is a folder with its video, its audio and everything Zapada Studio extracts from it.
  It is created from a URL (yt-dlp), a video or audio file, a MIDI file or a score (PDF, image, MusicXML, MuseScore,
  MEI, ABC, Humdrum).
- **Practice player.** Independent speed and pitch (Rubber Band R3), A and B loops, markers, instant frame stepping,
  fullscreen and keyboard shortcuts for everything (`Ctrl+K` opens the command palette).
- **Notes on screen.** A scrolling piano roll or notes falling onto the keyboard, with the left and right hands in
  different colors, a spectrogram underneath and a synchronized score.
- **Transcription.** Piano audio to MIDI with Transkun (on GPU or CPU), notes of any separated track with the engine of
  its family (SwiftF0 for voice, bass, brass and the lower bowed strings; YourMT3 for violin and viola; Basic Pitch for
  guitar and the rest) and the hits of each drum piece.
- **Instrument separation.** Every recording is separated: vocals, bass, drums, guitar, piano and other
  (BS-Roformer-SW), lead and backing vocals, the 6 drum pieces (DrumSep) and up to 53 instruments inside "other"
  (Mega 53). Empty tracks and leakage are moved to Discarded with a per-work Sensitivity, drums are told apart from
  percussion, and a per-track mixer with "Play along" lets you practice over the band without your part.
- **Lyrics.** Verses, words and syllables of the lead vocals with WhisperX.
- **Scores.** Optical recognition of PDFs and images with Audiveris and a draft score from the transcribed notes
  (music21 and MuseScore).
- **Chords and structure.** Chords read from the audio (Chordino) and the song sections (intro, verse, chorus),
  editable.
- **Practice.** Metronome that follows the real beat of the song, count-in, recorded tracks with versions whose notes
  and lyrics are transcribed, a stable tuner and a practice log.
- **Export.** MP4 video with the viewers, audio of the mix, MIDI, DAWproject and a `.zapada` package to take the work to
  another computer.
- **MIDI keyboard.** Wait mode: the work moves on when you play the next note.
- **Interface in 32 languages** (English and 31 translations), switching language instantly.

![The library of works](docs/images/library.png)

## Your content, your responsibility

Zapada Studio processes audio on your own computer. You are responsible for having the right to use the audio and
video you import, whether it comes from YouTube, Spotify, another site or your own files, and for complying with the
terms of the site you take it from and the copyright law that applies to you. Zapada Studio does not host, share or
distribute any content: it does not include music, and what it downloads at your request stays in your library.

## Installation

Download the installer for your system from the [latest release](https://github.com/ramirojoaquin/zapada-studio/releases/latest).
You do not need Python or anything else: the installer brings everything the app needs to open works, play them and
practice. The first time you open the app, Zapada Studio looks at your graphics card and downloads its AI engine on its
own (the one that separates instruments, transcribes and extracts the lyrics): it tells you first how much it will
download (from 0.5 GB without a card to about 4 GB with an NVIDIA one) and you can postpone it with "Later". If the
download is interrupted, it resumes where it stopped.

### Linux

In a terminal, a single line (it puts the app in `~/.local/bin` and in the applications menu):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-linux.sh | sh
```

Or by hand: download `Zapada-Studio-<version>-x86_64.AppImage`, make it executable (in Files, right click >
Properties > "Executable as program", or `chmod +x` in the terminal) and open it with a double click. The first time it
adds itself to the applications menu. It works on distributions with glibc 2.34 or newer (Ubuntu 22.04, Debian 12,
Fedora 35 and later). To use the interface in Chinese, Japanese or Korean on a minimal installation without those
fonts, install them first (`sudo apt install fonts-noto-cjk` on Ubuntu and Debian, `sudo dnf install
google-noto-sans-cjk-fonts` on Fedora).

### Windows

Download `Zapada-Studio-<version>-x64.msi` and open it with a double click. It installs for your user, without asking
for administrator rights, and appears in the Start menu. If Windows shows "Windows protected your PC", choose "More
info" and then "Run anyway".

### macOS (Apple Silicon)

In Terminal, a single line (it copies the app to Applications and macOS asks for nothing else):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-macos.sh | sh
```

Or by hand: download `Zapada-Studio-<version>-arm64.dmg`, open it and drag Zapada Studio to Applications. Since the app
is not notarized by Apple, the first time macOS will not let it open. It is unlocked once:

1. Open Zapada Studio. A notice says Apple could not verify it: click "Done".
2. Open System Settings > Privacy & Security and scroll down to the message about Zapada Studio.
3. Click "Open Anyway", confirm in the second notice with "Open Anyway" and enter your Mac password.

From then on it opens normally, also after each update the app downloads.

## Hardware requirements

Everything was measured on one development machine (a 12-core, 24-thread CPU and an 8 GB NVIDIA GPU); the details are
in [docs/app.md](docs/app.md) ("Transcription without an NVIDIA GPU" and "Resources per step").

- **Graphics card (recommended, not required).** An NVIDIA GPU is the tested path. AMD Radeon RX 7000 or 9000 (Linux),
  Intel Arc and Apple Silicon are supported but have only been tested with a simulated PyTorch, not on real hardware.
  The app picks the card on its own and says so when it falls back to the processor.
- **Graphics memory.** Tested with 8 GB. The AI steps run one at a time when memory is short, and the heaviest single
  step peaks at about 3.0 to 3.5 GB of VRAM (vocals separation and lyrics); other steps need 1 to 2.6 GB. The smallest
  card that works: to be measured.
- **Disk space.** The installer takes about 0.5 GB, the AI engine 1 to 9 GB depending on the card (about 7.5 GB with
  CUDA) and the separation models about 2.6 GB more. Space per work (audio, separated tracks, notes and analysis): to be
  measured.
- **Without a graphics card.** Everything runs on the processor with the same results, only slower. On the measuring
  machine, for a 4-minute song: piano transcription and the other note transcriptions are 3 to 4 times slower than on
  the GPU (about 2 minutes), lyrics 5.6 times (about 8 minutes), and separating the mix, vocals and drums takes more
  than an hour; separating the instruments inside "other" (Mega 53) takes about 3.5 hours and is best skipped. On a
  computer with fewer cores it is slower still.
- **Installing from source** (to develop, or on another system): see [CONTRIBUTING.md](CONTRIBUTING.md).

## Command line

Everything the app does can also be run by hand with `zapada-studio`:

| Command | What it does |
| --- | --- |
| `zapada-studio app` | Opens the app |
| `zapada-studio fetch <url or file> <work-folder>` | Creates a work: downloads the video, builds the proxy and the audio |
| `zapada-studio transcribe-audio <work-folder>` | Piano audio to MIDI (Transkun) |
| `zapada-studio separate-stems <work-folder>` | Separates the instruments |
| `zapada-studio lyrics <work-folder>` | Extracts the lyrics of the lead vocals |
| `zapada-studio import-score <file> <folder>` | Score to MusicXML, MIDI and PDF |

`zapada-studio` without arguments lists them all. The full guide to the app and its shortcuts is in
[docs/app.md](docs/app.md) and the format of the work folders in [docs/formats.md](docs/formats.md).

## Tests

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q           # in parallel (8 workers); `-n 0` runs it serially
```

The tests run without a window and without a GPU. To contribute: [CONTRIBUTING.md](CONTRIBUTING.md); the code layout
and the project rules are in [AGENTS.md](AGENTS.md). What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## License

Zapada Studio is free software under the [GNU General Public License](LICENSE), version 3 or (at your option) any later
version (GPL-3.0-or-later).

**No warranty and no obligation to support.** Zapada Studio is offered "as is", without any warranty, to the extent
permitted by law (sections 15 and 16 of the GPL). It is a personal project: there is no obligation to provide support,
answer questions, fix bugs or release updates. Issues and pull requests are welcome, but they are handled when
possible.

## Third-party credits and licenses

Zapada Studio relies on other people's software, models and data. The **About Zapada Studio** dialog (the ⓘ button at
the top right) lists every component, engine, model, dataset and data source with its license and its link, and marks
as "unconfirmed" what could not be verified. The detail of each check, with the source consulted, is in
[docs/licenses.md](docs/licenses.md).

![The About Zapada Studio dialog with the license, donations and credits](docs/images/about.png)

Important if you plan to redistribute Zapada Studio or use it commercially: some models it uses today do not declare a
license (BS-Roformer-SW, the karaoke model by frazer and becruily, DrumSep). Since 2026-12-03 the lyrics use only
alignment models with a free license (Croatian is aligned by verses). The weights are not in the repository: they are
downloaded separately. See [docs/licenses.md](docs/licenses.md).

## Contact and support

To report a problem, open the command palette in the app (`Ctrl+K`) and choose "Report a problem..." (or use the button
in the shortcuts dialog, `F1`). You can also open an
[issue on GitHub](https://github.com/ramirojoaquin/zapada-studio/issues) or write to contacto@zapada.com.ar. To report a
security vulnerability, see [SECURITY.md](SECURITY.md). It is a personal project: there is no obligation to provide
support. Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## Donations

If Zapada Studio is useful to you and you want to support the project, you can do it through
[GitHub Sponsors](https://github.com/sponsors/ramirojoaquin). Donations are voluntary and do not buy support: they help
the project keep going.
