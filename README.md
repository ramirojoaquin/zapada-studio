# Zapada Studio

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/zapada-studio-dark.svg">
    <img src="assets/brand/zapada-studio-light.svg" alt="Zapada Studio" width="360">
  </picture>
</p>

<p align="center"><strong>Superpowers for your ears.</strong></p>

Zapada Studio is a free desktop app for musicians. Open any song and it listens for you: it splits the recording into
its instruments, writes down what each one plays, finds the chords and the lyrics, and shows everything on screen,
synchronized, while you slow it down, change its key, loop a hard bar and play along with the band.

> **Beta.** Zapada Studio is young. It works, but expect rough edges: if something fails, choose "Report a problem..."
> in the command palette (`Ctrl+K`) or open an issue.

![The multitrack view of a song: lead vocals, drums, bass and guitar as lanes, with chords, sections and lyrics above](docs/images/hero.webp)

## Open almost anything

- **Video**, **audio** and **MIDI** files from your computer.
- A **Spotify** song, or a link from **YouTube** and any other site [yt-dlp](https://github.com/yt-dlp/yt-dlp)
  supports, including YouTube search.
- A **score**: PDF, image, MusicXML, MuseScore, MEI, ABC or Humdrum. Scanned scores are read with optical music
  recognition.

## What it does

- **Separates the instruments.** Vocals (lead and backing), drums (down to the 6 pieces of the kit), bass, guitar, piano
  and more, each on its own track.
- **Shows the notes.** Piano roll and falling notes on a keyboard, guitar and bass on the fingerboard and in tablature,
  winds, the drum kit, and the sung melody, all read from the audio.
- **Finds the chords and the structure.** A chord sheet over the lyrics, and the sections of the song (intro, verse,
  chorus) that you can edit.
- **Writes the lyrics with the timing of every word**, as a karaoke view you can follow.
- **Builds a score** that stays in sync with the audio, from the notes it found or from a score you import.
- **Lets you practice.** Any speed and any key independently, A and B loops, markers, a metronome that follows the real
  beat of the song, a count-in and a tuner.
- **Mixes the band.** A mixer with a strip per track, and "Play along": mute your instrument and play it yourself over
  the rest.
- **Exports** audio, MIDI and video (an MP4 with the viewers), and a `.zapada` package to take a work to
  another computer.
- **Speaks 32 languages** (English and 31 translations), switching instantly.

## A tour

| | |
| --- | --- |
| ![Instruments separated into tracks, listed in the Tracks panel](docs/images/tracks.webp) | ![A guitar part on the fingerboard, with its tablature and chords](docs/images/guitar.webp) |
| **Every instrument on its own track.** Vocals, drums, bass and guitar are separated, and each one gets its notes. | **Strings.** Fingerboard and tablature, with the chord that is sounding and the one coming next. |
| ![The sung melody on a piano roll, with the lyrics highlighted word by word](docs/images/vocals.webp) | ![The drum kit and its pieces, with its lanes beside it](docs/images/drums.webp) |
| **Melody and lyrics.** The sung notes on a piano roll next to the lyrics, timed to the word. | **Drums.** The kit and its 6 pieces, as lanes and as a roll; any two viewers can share the screen. |
| ![The docked mixer with one strip per track](docs/images/mixer.webp) | ![The chord sheet: chords over the lyrics, by section](docs/images/chord-sheet.webp) |
| **Mixer.** Volume, pan, mute and solo per track, and "Play along" to practice without your part. | **Chord sheet.** Chords over the lyrics by section, with capo and degrees; export to PDF or ChordPro. |

![The library of works](docs/images/library.webp)

The screenshots show "Soy Milonga" by Luciano Tobaldi ([YouTube](https://www.youtube.com/watch?v=vExVT7ibqkc)), used with permission of the author. The song, its recording and the lyrics shown in the images are not covered by the repository license and may not be reused. Details in [docs/images/README.md](docs/images/README.md).

## Hardware: made for a graphics card

Zapada Studio runs AI models (separation, transcription, lyrics), and it is **meant to run on a GPU**: NVIDIA
(the tested path), AMD (Radeon RX 5000 to 9000 and Ryzen graphics, on Linux and Windows), Intel Arc or Apple Silicon. With one, a song is ready in minutes. The app picks the
card on its own and tells you when it falls back to the processor.

**A processor-only mode exists, but it is much slower.** Use it to try the app or for short clips, not as the way to
work; the time of every step on the processor is measured in docs/app.md.

The numbers behind this, measured on a 12-core CPU with an 8 GB NVIDIA card, are in [docs/app.md](docs/app.md)
("Transcription without an NVIDIA GPU" and "Resources per step"):

- **Graphics memory.** Tested with 8 GB. The AI steps run one at a time when memory is short, and the heaviest single
  step peaks at about 3.0 to 3.5 GB (vocals separation and lyrics).
- **Disk space.** The installer takes about 0.5 GB, the AI engine 1 to 9 GB depending on the card and the models about
  7 GB more.
- AMD, Intel Arc and Apple Silicon are supported but have only been tested with a simulated PyTorch, not on real
  hardware.

## Install

Download the installer for your system from the [download page](https://zapada.studio/en/download/), or use these fixed
links to the latest release:

| System | Direct download |
| --- | --- |
| Windows (x64) | [Zapada-Studio-x64.msi](https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/Zapada-Studio-x64.msi) |
| macOS (Apple Silicon) | [Zapada-Studio-arm64.dmg](https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/Zapada-Studio-arm64.dmg) |
| Linux (x86_64) | [Zapada-Studio-x86_64.AppImage](https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/Zapada-Studio-x86_64.AppImage), [.deb](https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/Zapada-Studio-x86_64.deb) or [.rpm](https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/Zapada-Studio-x86_64.rpm) |

All releases are in the [releases page](https://github.com/ramirojoaquin/zapada-studio/releases). You do not need Python
or anything else: the installer brings everything the app needs to open works, play them and practice.

### First start

The first time you open the app, Zapada Studio looks at your graphics card and downloads, in one window with one
progress bar, everything the first song needs: its AI engine (the one that separates instruments, transcribes and
extracts the lyrics), all the models, Whisper, the lyrics alignment models of your language and English, and the
MuseScore and Audiveris add-ons. It tells you first how much it will download (about 7 GB, 8.5 GB if your language is
not English, plus the engine: from 0.5 GB without a card to about 4 GB with an NVIDIA one, 2 GB with an AMD one on
Windows and 9 GB with an AMD one on Linux) and you can postpone it with "Later". If the download is interrupted, it resumes where it stopped, and when it
ends the window closes by itself. After an update, the same window only downloads what is new.

### Linux

In a terminal, a single line (it puts the app in `~/.local/bin` and in the applications menu):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-linux.sh | sh
```

#### With apt or dnf (Debian, Ubuntu, Fedora and derivatives)

The packages install the app in `/opt/zapada-studio` and the system's updater keeps it up to date (the app does not
replace itself in this case, it only tells you that a new version exists). The repository is signed; its metadata lives
at `https://zapada.studio/linux/` and the package files come from the GitHub releases.

```bash
# Debian, Ubuntu
sudo curl -fsSL https://zapada.studio/linux/zapada-archive-keyring.gpg -o /usr/share/keyrings/zapada-archive-keyring.gpg
sudo curl -fsSL https://zapada.studio/linux/zapada.sources -o /etc/apt/sources.list.d/zapada.sources
sudo apt update && sudo apt install zapada-studio

# Fedora, RHEL
sudo curl -fsSL https://zapada.studio/linux/zapada.repo -o /etc/yum.repos.d/zapada.repo
sudo dnf install zapada-studio
```

Without the repository: `sudo apt install ./Zapada-Studio-x86_64.deb` or `sudo dnf install ./Zapada-Studio-x86_64.rpm`
(then there are no automatic updates).

#### AppImage

Or by hand: download the AppImage, make it executable (in Files, right click > Properties > "Executable as program", or
`chmod +x` in the terminal) and open it with a double click. The first time it adds itself to the applications menu. It
works on distributions with glibc 2.35 or newer (Ubuntu 22.04, Debian 12, Fedora 36 and later). To use the interface in
Chinese, Japanese or Korean on a minimal installation without those fonts, install them first (`sudo apt install
fonts-noto-cjk` on Ubuntu and Debian, `sudo dnf install google-noto-sans-cjk-fonts` on Fedora).

### Windows

Download the `.msi` and open it with a double click. It installs for your user, without asking for administrator
rights, and appears in the Start menu. If Windows shows "Windows protected your PC", choose "More info" and then "Run
anyway".

If the installation stops with error 1926 ("Could not set file security for file ...\AppData\Roaming\Microsoft\Installer\"),
that folder of your profile has permissions that keep Windows Installer from using it; the installer repairs it by
itself. On an older installer, open Command Prompt as your own user and run
`icacls "%APPDATA%\Microsoft\Installer" /grant *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F`, then install again. If that is not allowed either, rename the folder to `Installer.old` (as your own user) and
install again.
To report another failure, install with `msiexec /i "<file>.msi" /l*v "%TEMP%\zapada-install.log"` and send that log.

The installer is one click by default. Choose "Advanced" in its first page to pick the install folder, the folder for
your projects and the folder for temporary files. On macOS and Linux, which have no installer window, the same two
folders are offered under "Advanced" in the first start window of the app.

### macOS (Apple Silicon)

Requires macOS 26 or later on Apple Silicon (every Apple Silicon Mac can install it).

In Terminal, a single line (it copies the app to Applications and macOS asks for nothing else):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-macos.sh | sh
```

Or by hand: download the `.dmg`, open it and drag Zapada Studio to Applications. Since the app is not notarized by
Apple, the first time macOS will not let it open. It is unlocked once:

1. Open Zapada Studio. A notice says Apple could not verify it: click "Done".
2. Open System Settings > Privacy & Security and scroll down to the message about Zapada Studio.
3. Click "Open Anyway", confirm in the second notice with "Open Anyway" and enter your Mac password.

From then on it opens normally, also after each update the app downloads.

## Your content, your responsibility

Zapada Studio processes audio on your own computer. You are responsible for having the right to use the audio and
video you import, whether it comes from YouTube, Spotify, another site or your own files, and for complying with the
terms of the site you take it from and the copyright law that applies to you. Zapada Studio does not host, share or
distribute any content: it does not include music, and what it downloads at your request stays in your library.

## Privacy

Your music never leaves your computer. The app sends nothing by itself except a daily check for a new version (it reads a
public file from the GitHub release and sends no identifier; you can turn it off in Settings), and an anonymous problem
report, only when you choose to send one. There is no telemetry and no analytics. The details are in
[CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md).

## Built on open models and software

Zapada Studio relies on other people's work: BS-Roformer-SW and DrumSep for separation, NNLS Chroma for chords, SwiftF0,
YourMT3, Basic Pitch and Transkun for notes, WhisperX for lyrics, Audiveris for scores, Signalsmith Stretch for pitch and tempo,
mpv, Qt, yt-dlp and many more. The **About Zapada Studio** dialog (the ⓘ button at the top right) lists every component,
engine, model and dataset with its license and its link, and marks as "unconfirmed" what could not be verified. The
detail of each check, with the source consulted, is in [docs/licenses.md](docs/licenses.md).

Important if you plan to redistribute Zapada Studio or use it commercially: some models it uses do not declare a
license (BS-Roformer-SW, the karaoke model by frazer and becruily, DrumSep). The lyrics use only
alignment models with a free license (Croatian is aligned by verses). The weights are not in the repository: they are
downloaded separately. See [docs/licenses.md](docs/licenses.md).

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

## Contributing

Issues and pull requests are welcome. To set up the code and send a change: [CONTRIBUTING.md](CONTRIBUTING.md). The
code layout and the project rules are in [AGENTS.md](AGENTS.md). What changed in each version:
[CHANGELOG.md](CHANGELOG.md). Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q           # tests, in parallel (8 workers); `-n 0` runs it serially
```

To report a problem, open the command palette in the app (`Ctrl+K`) and choose "Report a problem..." (or use the button
in the shortcuts dialog, `F1`). You can also open an [issue on GitHub](https://github.com/ramirojoaquin/zapada-studio/issues)
or write to contact@zapada.studio. To report a security vulnerability, see [SECURITY.md](SECURITY.md).

## License

Zapada Studio is free software under the [GNU General Public License](LICENSE), version 3 or (at your option) any later
version (GPL-3.0-or-later).

**No warranty and no obligation to support.** Zapada Studio is offered "as is", without any warranty, to the extent
permitted by law (sections 15 and 16 of the GPL). It is a personal project: there is no obligation to provide support,
answer questions, fix bugs or release updates. Issues and pull requests are handled when possible.

### Code signing policy

The Windows installer is signed when the release workflow has signing available. Free code signing provided by
[SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org). Who builds, who
approves, what is signed and what the program sends over the network: [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md).

### Donations

If Zapada Studio is useful to you and you want to support the project, you can do it through
[GitHub Sponsors](https://github.com/sponsors/ramirojoaquin). Donations are voluntary and do not buy support: they help
the project keep going.
