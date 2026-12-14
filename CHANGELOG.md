# Changelog

All notable changes to Zapada Studio are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.2] - 2026-12-14

### Added

- Every viewer bar explains its controls: each one has a tooltip, and a "?" button lists them all.

### Changed

- Each track chooses whether it plays its recording or its MIDI, in the mixer and in the Tracks panel. The global balance between the original and MIDI is gone; the Audio panel sets all the tracks at once.
- The parts of the piano viewer (keyboard and notes) are toggle buttons in its bar instead of close buttons.
- The A shortcut switches all the tracks between their recording and their MIDI.
- The side panels are a little wider.

### Fixed

- Optimize and the audio and video exports play each track from the source chosen for it.
- When the MIDI of a track cannot be rendered, only that track plays its recording, and the choice is kept.

## [0.3.1] - 2026-12-14

### Added

- Sort the library by recently added, recently opened, title, artist or length; the choice is remembered.
- High contrast mode for low vision, which works with either color palette.
- File dialogs open in the last folder used for each kind of file, or else in the system Videos, Music or Documents folder.
- The splash screen names the author.

### Changed

- The app follows the system language by default.
- The window opens maximized, stays inside the screen and fits screens from 1280x720 up.
- Settings is easier to read: segmented controls, sliders and a help line for each setting, and it adapts to narrow screens.
- Notices about missing audio or video offer a button to redo the import instead of naming terminal commands.

### Fixed

- Reopening a work shows the viewer and part it was left in, also when the viewer was chosen with a shortcut, the command palette or the viewer menu.
- Exported videos use the colorblind palette and high contrast when they are on.

## [0.3.0] - 2026-12-14

First public release.

### Added

- Open video, audio and MIDI files, a Spotify song, a YouTube link or search (or any site yt-dlp supports), and scores
  in PDF, image, MusicXML, MuseScore, MEI, ABC or Humdrum, with optical music recognition for scanned scores.
- Separation of the instruments into tracks: lead and backing vocals, the 6 pieces of the drum kit, bass, guitar, piano
  and more.
- Notes of every track read from the audio, shown on a piano roll, falling notes, the guitar and bass fingerboard with
  tablature, winds, the drum kit and the sung melody.
- Chords with a chord sheet over the lyrics (capo, degrees, PDF and ChordPro export), and editable song sections.
- Lyrics timed word by word, with a karaoke view.
- A score in sync with the audio, built from the notes found or from an imported score.
- Practice tools: speed and key changed independently (Signalsmith Stretch), A and B loops, markers, a metronome that
  follows the beat of the song, a count-in and a tuner.
- A mixer with a strip per track and Play along, to mute your part and play it yourself.
- Export of audio, MIDI and video, and `.zapada` packages to move a work to another computer.
- 32 interface languages.
- Installers for Windows (MSI), macOS (dmg) and Linux (AppImage, deb, rpm, and APT and DNF repositories), with
  in-app updates.
