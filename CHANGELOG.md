# Changelog

All notable changes to Zapada Studio are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.2]

### Fixed

- Without MuseScore (an optional add-on) the import ended in red at the last step only because the score PDF could not
  be engraved. That step is now skipped: the score is there as MusicXML and MIDI, and asking for the PDF offers to
  install MuseScore with one click.

## [0.1.1]

### Fixed

- Windows: the installer brings the Visual C++ runtime, without which the AI engine did not load on a freshly
  installed Windows.
- Installing the AI engine failed on every system: the release published a different build of one of its packages
  than the one the engine lists expect.
- The position shown in an A-B loop could pass B for a moment when the audio came late; it goes back to A, as the
  sound does.
- The beat detection model was never downloaded on a new install, so the beats step of every import failed; it is
  downloaded the first time it is needed and checked by its sha256.
- Windows: the steps the app queues ended at once without saying why (they ran with pythonw.exe), and a black console
  window opened on import.

## [0.1.0]

First public release, a beta: expect rough edges and report them.

### Added

- Library of works created from a URL (yt-dlp: YouTube, playlists and other sites, with search inside the app), a
  Spotify song, a video or audio file, a MIDI file or a score (PDF, image, MusicXML, MuseScore, MEI, ABC, Humdrum),
  with an import queue that processes one work at a time.
- An import that asks nothing about the instruments: every recording is separated and the curation decides how its
  notes are read. When a single instrument stays (or one carries almost the whole mix and the rest only leaks), it is
  a solo instrument: its notes are transcribed from the original audio with the engine of that instrument and the work
  opens on its viewer, with "Solo instrument: <instrument>" in the Work panel. With several instruments each one is
  transcribed from its own track with the engine of its family.
- Instrument separation for every work: BS-Roformer-SW into 6 tracks, lead and backing vocals with the karaoke model,
  6 drum pieces with DrumSep and up to 53 instruments inside "other" with the Mega 53 model. The tracks are curated
  (empty tracks and leakage go to Discarded and can be recovered), with a per-work Sensitivity, doubtful instruments
  asked about, and drums told apart from percussion with EfficientAT.
- Note transcription per family: Transkun for piano with hand separation, SwiftF0, YourMT3 and Basic Pitch for the
  other pitched instruments, an onset detector for each drum piece, and section lines for choirs and horn sections.
- Lyrics with WhisperX on the lead vocals, with syllables, verses and the language detected or chosen; lyrics from
  LRCLIB, pasted text or an `.lrc` file on request, aligned locally; a lyrics editor.
- Scores: optical recognition with Audiveris, a draft score from the transcription, sync points with Beat This! and
  taps, and the score cursor following the audio.
- Chords read from the audio (Chordino ported to NumPy) or from the notes, Roman numerals, simplified chords, a
  suggested capo, song structure and a printable chord sheet (PDF, text, ChordPro).
- Practice player: independent or coupled speed and pitch (Rubber Band R3), fine tuning in cents and reference A, A-B
  loops, markers, metronome and count-in, wait mode with a MIDI keyboard or the microphone, lit keys, piano fingering,
  latency calibration and a practice log.
- A metronome that follows the real beat of the song: the import detects it with Beat This! (the `beats` step) and a
  beat map repairs the tracker's mistakes and takes the meter section by section; bars marked by hand win, and the
  score reuses the same beats.
- A stable and precise tuner: it settles the octave from the partials, measures the fundamental and holds the reading
  still instead of jumping between notes.
- Recorded tracks: arm a track, see the input level and a recording indicator with its live waveform, and keep every
  take as a version of the track (with the camera video if there is one). Each track is a lane, a mixer strip and a
  part, and its notes and, for a voice, its lyrics are transcribed from the take that sounds.
- Viewers for every instrument of the 75-instrument catalog (piano, guitar, bass, ukulele, bowed strings, saxophone and
  woodwinds, brass, harmonica, bandoneon, button accordion, drums, voice, karaoke, staff, tablature and roll), with
  Scroll and Falling notes, split view and the spectrogram of the mix or of a separated track.
- Multitrack view and a docked mixer with pan, equalizer, stereo meters, Play along and the Optimize proxy.
- Exports: MP4 video with the chosen tracks and viewers, audio of the tracks and the mix (WAV, FLAC, MP3), MIDI,
  MusicXML, DAWproject and the `.zapada` work package with annotations.
- One-click installers for Linux (AppImage), Windows (MSI) and macOS on Apple Silicon (dmg), a first start that
  downloads the AI engine for the machine's graphics card (CUDA, ROCm, XPU, MPS or CPU) and a daily check for new
  releases.
- Interface in English and Spanish with live language switching, right-to-left layout support, light and dark themes,
  a colorblind palette, a command palette and keyboard shortcuts for every action.
- Report a problem from inside the app, with optional anonymous diagnostics.

[Unreleased]: https://github.com/ramirojoaquin/zapada-studio/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/ramirojoaquin/zapada-studio/releases/tag/v0.1.2
[0.1.1]: https://github.com/ramirojoaquin/zapada-studio/releases/tag/v0.1.1
[0.1.0]: https://github.com/ramirojoaquin/zapada-studio/releases/tag/v0.1.0
