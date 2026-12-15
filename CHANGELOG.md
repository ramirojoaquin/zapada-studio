# Changelog

All notable changes to Zapada Studio are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.5] - 2026-12-15

### Added

- Every kind of percussion is transcribed: Latin, orchestral, hand and electronic percussion get one lane per instrument in a new Percussion viewer, named by our own percussion sound classifier (or by its family, such as "Bells (cowbell or agogo)", when the exact instrument is unsure). The classifier is downloaded the first time a percussion part is transcribed.
- Percussion played beside a drum kit is found and shown in the Percussion viewer, and the Drums viewer says so.

### Changed

- Cancelling a step on Windows stops it and every process it started within a second, letting it clean up first, instead of taking 10 seconds.

## [0.3.4] - 2026-12-15

### Added

- Graphics cards from AMD on Windows run the AI engine with AMD's ROCm PyTorch; when a card cannot be used, the setup window says why in one paragraph.
- When a step goes quiet, its row says what it is doing (loading a model, waiting for graphics memory, downloading) on a line of its own, in every engine.
- A part without notes shows a card over its viewer with a Transcribe button.
- The drum separation asks "drum kit or percussion?" right in its row when it is not sure, instead of leaving the step out.

### Changed

- An update of the AI engine downloads only the packages that changed: going from 0.3.1 to 0.3.3 on Windows now takes about 1 MB instead of 2.9 GB, and an interrupted update leaves the engine as it was.
- The video sits beside the multitrack as a sibling panel, with the instrument viewers below both; on narrow windows the video goes above the multitrack.
- The import window folds the steps that have tracks and the stages already done into one line each, and never grows past the screen.
- Programmed and electronic drums count as a drum kit, so their pieces are separated, alongside the vocals again.
- In the string, bandoneon and button accordion viewers, alternative positions light up only with their main note, and the next note has its own solid ring.

### Fixed

- Preparing the video works with NVIDIA cards; if no encoder can make the playback proxy, the step is skipped and the work plays the original video.
- A failed import no longer starts the steps that need it, which used to fail one by one.
- Doubtful and family tracks keep their name (such as "Keyboards (doubtful)" or "Winds") in the import window instead of a generic "Roll".
- Wide chords on the guitar neck are drawn at their frets instead of at the nut.
- The saved sizes of the piano and voice viewers are kept again.

## [0.3.3] - 2026-12-15

### Added

- Export a score from a dialog: the whole score or only the parts you choose, as PDF or MusicXML.
- The video export uses the graphics card encoders when there is one, offers AV1 as well as H.264, can add the Zapada Studio watermark, and can lay the viewers over the video, with several layouts to choose from.
- The video is docked as its own panel above the work area, and a full screen bar keeps the viewers over the video.
- A piano accordion viewer with the Stradella bass, where the left-hand notes and chords are mapped to its buttons.
- The saxophone is suggested from the timbre and the register of a track.
- Separated family tracks get a suggested name, which you can accept or change.
- Split a family into its instruments, or a section into its lines, from the mixer; until you do, they stay as one track.
- Download sound libraries inside the app for drums, guitar, bass, double bass and synth.
- Each track can render its MIDI on demand and change its sound; the strip button names the sound in use and the piano plays live with the fine tuning.
- The viewers and the parts of the stage can be resized, and a double click resets them; the sizes are remembered for each work.
- The lane viewers draw the notes as blocks with the fingering inside, a bar grid and a tooltip, and the multitrack groups the lanes by family.
- Correct a lyrics line right where the karaoke shows it, and the corrected verses are aligned with the voice in the background.
- Every step of a work is listed in the Work panel with its state, and outdated steps can be reprocessed.
- When a step is silent or stalled, a notice says what it is probably doing and lets you report it.
- An Export panel (Ctrl+E) with all the exports together, and Export video on Ctrl+Alt+E.
- Choose which tracks to include when exporting MIDI or audio, with the mixer's tree of families.
- The splash screen says the app is made in Argentina.
- The Windows installer is a single MSI in 29 languages, and the macOS and Linux launchers are translated too.

### Changed

- Reopening a work always shows the multitrack.
- The steps are named by what they do and grouped in 4 stages, each with a line of detail.
- The import progress dialog is redesigned and keeps the subjects a step has already finished.
- Parts are transcribed as soon as their separation is done, and the spectrograms and chords are read right after the separation, so a work is ready sooner.
- Importing is faster: the processor is kept busy between passes, and the work that runs on the processor goes beside the graphics card.
- Machines without a graphics card can leave the other instruments to separate on demand, and choose it in the import dialog.
- When a step runs out of memory, it waits and tries again, lighter each time, and falls back to the processor only after running out of graphics memory.
- Each track chooses whether it plays its recording or its MIDI, in the mixer and in the Tracks panel; the global balance between the original and MIDI is gone and the Audio panel sets all the tracks at once.
- The A shortcut switches all the tracks between their recording and their MIDI.
- The parts of the piano viewer (keyboard and notes) are toggle buttons in its bar instead of close buttons.
- The Part menu, the spectrogram and the play along list show the tree of families, and Optimize and the exports use the sound chosen for each track.
- The side panels are a little wider and share one sidebar width.
- Windows, dialogs and toasts fit their text at any scale and language, and the main window fits screens as small as 1093x574.
- Works processed with an older version mark their outdated steps instead of failing.
- The tuner reacts faster, and the beat map gives a steadier metronome.

### Fixed

- Every viewer bar explains its controls: each one has a tooltip, and a "?" button lists them all.
- Optimize and the audio and video exports play each track from the source chosen for it.
- When the MIDI of a track cannot be rendered, only that track plays its recording, and the choice is kept.
- The synthesizer sounds at a normal level.
- Notes just above the range of an instrument are moved down an octave instead of being lost.
- Reopening a work keeps the proportion of its 2 viewers, and exported videos use the right font.
- Drum lane labels no longer overlap, and a guitar part without chords gives the empty space to the fingerboard.
- MuseScore no longer opens a console window on Windows.
- The free graphics memory is read correctly when the card is almost full.

### Removed

- The first draft step of the transcription, which the notes of each track replace.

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
