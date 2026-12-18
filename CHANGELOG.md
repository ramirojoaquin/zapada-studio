# Changelog

All notable changes to Zapada Studio are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.12] - 2026-12-18

### Fixed

- Opening Zapada Studio a second time on Windows always reads the open window's reply, so it hands over its files and closes instead of failing when the reply arrived too fast.

## [0.3.11] - 2026-12-18

### Added

- Score export also writes compressed MusicXML (`.mxl`) and MIDI (`.mid`, made from the exported score so its bars, tempo, time signatures and instruments match, one track per part, with the repeats, endings, D.C. and D.S. played out and the velocity of the dynamics). The MIDI also carries what MIDI can express: glissandos as pitch bend (along the real glide curve when the work has it), lyrics, chord symbols, staccato, accents, dynamics and slurs played as performance. Each format in the export dialog, and the Export MIDI dialog, says in a short line what it is for and what a score editor does not get back from a MIDI.

### Fixed

- Sibelius refused the exported MusicXML as "a newer version": the export now declares MusicXML 3.0 and keeps only what that version defines (elements and attributes added in 3.1 and 4.0 are removed in one last step before writing), also from the library card's Export MusicXML.
- The guitar, mandolin and the other sounds of the Karoryfer libraries (guitar, bass, double bass, synth, woodwinds) played nothing when the sounds folder had a space in its path (for example `Zapada Studio` or a user name with a space): the sample folder is now given to the synthesizer as a path relative to the SFZ, and the renders already made silent are made again.

## [0.3.10] - 2026-12-17

### Added

- Glides (glissandos and slides) are detected in the parts of instruments that can glide (bowed strings, voice, trombones, clarinets, saxophones, fretless bass, harmonica): they are stored with the notes, play as pitch bend with the instrument sounds and in the exported MIDI, and are drawn as the real pitch curve in the rolls, as a sliding finger on the strings and as a glissando line in the score.
- The column of track headers in the multitrack can be resized by dragging its handle (double click to reset) and remembers its width.

### Changed

- A track the model hears as neither its own instrument nor its family (a bandoneon in the Keyboards head) is no longer named silently after the family: it asks "Accordion or bandoneon?" or, for any other instrument, which of the closest ones it is. The 6 tracks of the first separation are also judged by the instrument classifier (new `name-stems` step on the CPU) and a bass track heard as a double bass is transcribed as one unless you choose another instrument. When the classifier hears another instrument than a first-pass track's name says (a piano track that is a bandoneon), the Tracks panel asks which instrument it is, and the answer names the track and sets how it is transcribed and shown. `curate-stems` is step version 4: Reprocess adds the naming to older works.
- Each part is now transcribed with every engine that suits its instrument, and the one whose notes best match the track's own audio is kept: a violin whose YourMT3 notes covered half the melody now gets the engine that covers it. The Engine menu shows the automatic choice first ("Automatic: Basic Pitch") with each engine's score in its tooltip; an engine you pick by name stays when the part is transcribed again. A higher sensitivity now also lowers the engines' own thresholds (Basic Pitch and SwiftF0), so it really finds more notes. `transcribe-tracks` is step version 2.
- A piano track heard or answered as another instrument (a bandoneon) is transcribed with that instrument's engines instead of the piano model.
- The synthetic singing voice moved from the import dialog to the voice track's Change sound menu, where it is chosen once the work is processed.

### Fixed

- A long note that the transcription cut into several equal notes (common with Basic Pitch on the violin and the bandoneon) now comes out as one note when the track's audio shows no new attack at the cut; real repeated notes (a new bow stroke, a re-tongued note) stay apart, and every viewer leaves a small gap between 2 repeated notes of the same pitch so they never look like one.
- A step that fails because the disk is full or over its quota now says so and in which folder, and can be retried after freeing space, instead of ending with an unexpected error.
- Steps no longer fail when the system temporary folder is full or over its quota: they use a temporary folder of their own on disk, removed when the step ends.
- An upcoming note shows only as its closing ring on every instrument drawing, and only inside its anticipation window: the strings no longer draw the next notes as fixed dots with their finger, and the wind, bandoneon and accordion panels no longer preview the next step, even with No cue. The wind panels get rings on the keys, valves, slide and harmonica hole.
- Track names in the multitrack headers are no longer cut while the row has room (a compact lane squeezed the name to a few letters), and a name that does not fit shows whole in its tooltip.

## [0.3.9] - 2026-12-17

### Fixed

- Opening Zapada Studio a second time on Windows hands its files to the open window and closes reliably.
- Opening a part no longer reloads the whole work 2 s later, and the viewers no longer jump or stall while a control bar refits itself, for example when you solo or mute a drum.

## [0.3.8] - 2026-12-16

### Added

- The update notice shows its release notes in the interface language.
- Change sound offers any instrument: a pitched track can take any pitched instrument, grouped by family, while unpitched percussion offers only drum kits.
- Upcoming has a single control in the viewer bar, No cue, Fade in or Ring, with an adjustable window of 0.25 to 2 s (0.5 s by default) that sets how long before a note its cue appears.

### Changed

- The AI engine update says what it is doing at every step, with a moving step bar, the real progress, the time elapsed and a plain line for each phase.
- The Upcoming cues are crisp short rings that close onto the next hit only, and they appear only on the drawings of the instruments (keyboard, drum kit, strings and winds); the roll and falling views no longer change with them.
- The two spectrogram steps are named "full mix" and "separated tracks", and the second one counts the tracks done.

### Fixed

- Every final track gets its spectrogram after the fine separations and after a manual split, and the step reads as unfinished until then.
- "on CPU (slower)" shows only when a step that is meant for the graphics card runs on the processor; steps that run on the processor by design say just "on CPU".
- Toggling Upcoming or pressing S or M in the drums viewer no longer stalls, and the viewer no longer jumps.
- The engine check stops the processes it started when it times out, and a graphics card that fails the check is announced before the update falls back to the processor.

## [0.3.7] - 2026-12-16

### Added

- Rename any track from the Tracks panel or the multitrack (double click on its name, or Rename in its menu), with suggestions of every catalog instrument in the interface language as you type. Choosing an instrument sets the track's icon, sound and viewer; a new kind of instrument offers to redo its notes. "Restore the original name" gives it back.
- The percussion is split into its instruments (kick, snare, congas, shakers and more), each one a track of its own with its own notes. Latin, hand and orchestral percussion play with the sound of the right instrument and a different stroke for each note, and the transcription tells apart the strokes of a conga and which instrument each hit of a mixed family is.
- The drums and the percussion have a Score drawing, with each staff named after its instrument, and the Score also shows in the exported video. The rows of the drums and the percussion have their icon, can be dragged to reorder and have M and S buttons.
- The chords are now read at 2 levels, general and expanded, from the audio and from the notes of the separated parts. A control in the chord sheet, the Notes view and the multitrack chooses which one you see, and chords with several added tones are written like Am(add9,11).
- Export a score of the parts you choose, or the part of any viewer for any instrument. It is engraved again from the notes in one meter and the key of the work, in the usual orchestral order and with percussion staves, every staff is named as in the track list, and it plays in time with the recording, cleaner and in voices.
- The lead vocals can be sung back from the lyrics: a synthetic voice (CHiAKi, installed when you ask for it) sings the lyrics over the notes of the lead vocals, and "Sung lyrics" is a source you can listen to for that track.
- Instrument sounds can be chosen in the first start window and in Settings; the chosen packs download after the engines and count in the disk check, and "Install without sounds" skips them.
- The audio driver, the output and the buffer are chosen in Settings and applied live, and every sound of the app plays on the chosen output.
- The viewer bars have 6 zones with what plays shown in the header, minimal layouts and a two-row bar, and the multitrack bar has the same zones. An upcoming notes toggle and anticipation cues show what is coming before it sounds.
- The source menu has a caret that marks it, and the sung track counts in what plays.
- The import window names the Mega's pass and shows only the instruments it found, and the engine download window names the file it is downloading.

### Changed

- The video panel starts hidden; the video button at the top right shows it.
- Notes are shown as one step that fills in track by track, and the import window's list of steps is sized to the height its rows really take, so it no longer scrolls without need.
- The Tracks panel says what each track plays, with the same words as the viewer header, and the MIDI sounds are named in the interface language.
- The names of mixed and unidentified percussion tracks are translated, and the second name of a percussion pair is written in sentence case in languages other than English and German.
- Notices look like the rest of the app, and a notice offered again replaces the one already shown.
- Switching a track to MIDI is instant because the voices of the work are loaded ahead, and the tracks are decoded ahead of the sound so playback stutters less.
- The vocals separation and the Mega one run one after the other, and a running Mega widens when another AI step ends, which makes the import of a big work faster.
- Dividing the lyrics into lines and checking where a part is present are faster, and the notes are transcribed without a memory setting that slowed some computers.
- When two separated heads overlap, the choice between them uses the evidence of the instrument classifier.
- The chords still come out from the audio alone when the notes of the parts fail.

### Fixed

- The fine separation of the drums is named after what the drums are ("Fine separation: percussion" or "Fine separation: drum kit") in the import window, the Jobs panel, the Steps section and the Reprocess dialog, and its row lists what it found once it ends instead of the pieces of the kit it could have found.
- Bars keep the same number of beats through a song: the beat is decoded with a bar pointer model instead of taking every peak of the tracker, so syncopated accents and off-beats no longer count as beats and the bars of a 4/4 song no longer alternate between 1 and 7 beats. Works made before show the beat as outdated; Reprocess detects it again and redoes the chords.
- The chord sheet writes its bars on the same bars as the ruler and the metronome (it used fixed 2 s bars without a score), and a chord change a few milliseconds off a bar line goes into the bar that starts there.
- A percussion track plays its own drum kit MIDI, solo works on every kind of track in Original and in MIDI, and un-soloing restores the mix.
- A recording keeps playing until the MIDI that replaces it is ready, and a live track plays its MIDI only once when a render of it is on disk.
- Percussion hits land on their attacks, and the onsets of quiet noise are no longer taken for hits.
- Works with older files show a single Reprocess notice instead of several.
- A score draft written before the one-meter bars is marked as outdated, and a part left out when choosing parts no longer leaves its group behind.
- Kit and Pieces are disabled in the drums Score, with the reason shown.
- The rings that mark the notes in the viewers start inside their lane and close onto the note.
- A row of the Tracks panel at the edge of its width no longer flips back and forth.
- The viewer bars no longer refit all the time.
- A sound pack that several parts need at once is prepared whole, without errors.
- The chords are trusted by how much of each part the mix sounds, and each chord frame is timed at its centre.

## [0.3.6] - 2026-12-15

### Added

- Tracks are grouped the same way everywhere: a group track (vocals, drum kit, percussion, a family such as brass or woodwinds, or a section such as the trumpets) has its own controls and a consolidated view of its children, and each child is its own track. Brass and woodwinds are always separate families when the separation tells them apart.
- Settings choose when a family is split into its instruments: from how much of its sound they explain (70 % by default), and whether to split automatically, ask once per work or keep it together. Changing them updates the open work without separating it again.
- Percussion is a group with one track per detected instrument, and a new percussion set view draws only those instruments and lights each one when it sounds. Opening one instrument shows its different strokes.
- Our own instrument classifier suggests what instrument each separated track is (24 instruments and their families); the suggestion is a question, and your answer always wins. The classifier is downloaded the first time other instruments are separated.
- Updates: a notice when a new version is out, with Update, Skip this version and Later; the download shows its progress and can be cancelled, and a clear notice asks to restart when it is ready. Settings can check for updates by hand, and can install them automatically (off by default).

### Changed

- The guitar is drawn in the multitrack like the piano and the other instruments, with its range fitted to its notes.
- Reprocess checks only the steps that are out of date or missing; the steps after them are redone only if what they read changed.
- The import window shows each stage as a group of its steps that folds and unfolds at any moment, even while it runs (a folded running stage shows the progress of its step on one line), with a status icon on every stage and no cut texts.
- The separation finishes before the lyrics and the notes take the GPU, so a work is separated as a whole before it is transcribed.
- A family can be split into its instruments and joined again from the multitrack lanes as well as from the Tracks panel.
- The listening selector says "Mixed" when some parts play as MIDI and others as the recording.
- The "Show the video" button above the multitrack is gone: the video button at the top right does that.

### Fixed

- The Windows installer no longer stops with error 1926 when the user's Windows Installer folder has damaged permissions: it repairs them before installing.
- The Linux packages pick the right ALSA library on Ubuntu 24.04, so sound works on minimal installs.
- A work whose audio is missing says so first, before any notice to reprocess.
- No track is named "Other" or "Roll", and percussion is never named "Drums".
- The import reads the chords and the song sections again.
- The viewers light the notes that sound and only frame the next one; before, the next note looked as if it were already sounding.
- Solo on a percussion instrument plays it alone as MIDI, and solo works on every child of a group.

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
