# Screenshots

The images of the main README are real captures of Zapada Studio, taken headless at 1600x1000 with a 1.5 scale
factor (2400 pixels wide) and saved as WebP, except `chord-sheet.webp` (a grab of the dialog, 1140x960) and
`library.webp` (a crop of the library, 2400x600).

## The song

The screenshots show "Soy Milonga" by Luciano Tobaldi ([https://www.youtube.com/watch?v=vExVT7ibqkc](https://www.youtube.com/watch?v=vExVT7ibqkc)),
used with permission of the author. The song, its recording and the lyrics shown in the images are not covered by the
repository license and may not be reused.

Everything else on screen (separated tracks, notes, chords, sections and lyrics timing) was produced by Zapada Studio
itself from the audio of the song.

## How they were made

1. The song was imported and processed with the real pipeline (separation, lyrics, drums, analysis, beats, chords,
   structure and note transcription) on an NVIDIA GPU.
2. A copy of that work was opened in the app with every location (`zapada.runtime.locations` and the settings
   folder) pointing to temporary folders and with `ZAPADA_AUDIO_DEVICE=null` (no sound), inside a private, nested
   Wayland compositor (`kwin_wayland --virtual`), so the GPU viewers draw for real. Each view was opened with the
   app's own actions and saved with `QWidget.grab()`.

| File | Shows |
| --- | --- |
| `hero.webp` | The multitrack view: every instrument as a lane, with chords, sections and lyrics above |
| `tracks.webp` | The Tracks panel with the separated instruments, over the same multitrack view |
| `guitar.webp` | Guitar on the fingerboard, with the chord diagram and the tablature |
| `vocals.webp` | The sung melody on a piano roll, with the lyrics highlighted word by word |
| `drums.webp` | The drum kit and its pieces, with its lanes beside it |
| `mixer.webp` | The docked mixer, one strip per track |
| `chord-sheet.webp` | The chord sheet over the lyrics, by section |
| `library.webp` | The library of works |
