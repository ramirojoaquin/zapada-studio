# Scores: optical recognition and draft

Three commands, in `engines/omr/omr_tools/` (they run with the app's single Python environment; Audiveris, with its JRE, and MuseScore are 1-click add-ons in the `vendor` location, see "Environment"):

- `zapada-studio import-score <file> <output-folder>`: a score (printed, scanned or in digital notation) to MusicXML, MIDI, notes.json and PDF.
- `zapada-studio set-tempo <work-folder> <quarter-notes-per-minute>`: rewrites the MIDI and notes.json of an imported score at another tempo (`omr_tools/set_tempo.py`) and renders `audio.wav` again (`src/zapada/score/set_tempo.py`, which the app runs from the Tempo... button).
- `zapada-studio score <work-folder> [source]`: transcribed notes (`midi/<source>.notes.json`) to a draft `score/<source>.musicxml` and `score/<source>.pdf`.

## import-score

Two families, chosen by the extension (listed in `src/zapada/works/media.py` and `docs/formats.md`):

- Printed or scanned (`.pdf .png .jpg .jpeg .tif .tiff`): Audiveris recognizes the notes, the repairer normalizes the MusicXML and the notes source is `omr`.
- Digital notation (`.musicxml .xml .mxl .mscz .mscx .mei .abc .krn`): there is no recognition. MusicXML is copied (the `.mxl` is unzipped through its `container.xml`), MuseScore converts `.mscz` and `.mscx`, and music21 reads MEI, ABC and Humdrum. The notes source is `notation` and the MIDI is rewritten following the contract (120 BPM, piano).

In both, the PDF is engraved with MuseScore next to the MusicXML. If MuseScore is not installed (it is an optional add-on), the `engrave` step is skipped (`skip` event), no PDF is written and the command exits with code 0: the app offers to install it when the user asks for the PDF. If MuseScore is installed and fails, the notes stay, the command exits with code 2 and the `fail` event of `engrave` reports it. The `--work-folder` option sets the Transcription folder contract when `work.json` does not exist yet (`fetch` uses it). Hands: the first MIDI track with notes is the right hand and the others the left. An ABC file with inline voices (`[V:1]`) is serialized by music21 in sequence: for two hands it has to be written with `V:1` and `V:2` blocks.

Measured with the two-hand fixture (`tests/fixtures/two-hands.musicxml`, 13 notes, 8 in the right hand and 5 in the left): every digital format gives the 13 notes with their hands; PDF, png and tif recognize 12 or 13, and jpg or jpeg 11 (lossy compression costs notes).

## Audiveris

Engine: **Audiveris 5.11.0** (July 2026), installed with `zapada-studio install-addon audiveris` (`zapada.runtime.addons`): on Linux it unpacks the official Ubuntu 22.04 `.deb` (sha256 verified) into `<vendor>/audiveris`; Windows and macOS take their official package. It brings its own JRE: there is no Java on the system.

Why Audiveris and not homr (0.7.1) or oemer (0.1.8): it exports complete MusicXML (two staves, voices, ties, dynamics, pedal), runs on the CPU in about 2.5 minutes for 10 pages, has a recent release (5.11.0, July 2026) and does not depend on the GPU, which the transcription shares. homr and oemer are image neural networks; they were not tried here, so the choice does not rest on a measured comparison with the same score. No fallback engine is installed.

Output: if the output folder has `work.json` (it is a Transcription folder), it writes `score/omr.musicxml`, `midi/omr.mid`, `midi/omr.notes.json` (right hand = upper staff) and `score/omr.log`; if not, the same files loose in the folder. The MIDI keeps the tempo and time signature of the score (an exception foreseen in `formats.md`).

After Audiveris, `omr_tools/musicxml_repair.py` normalizes the MusicXML so that MuseScore 4 imports it whole: it infers the time signature of each bar from the duration of its voices (Audiveris only reads the time signature at the start of each system and loses the changes in the middle of a system) and writes the missing `<time>`, including 5/8 and 7/8; a symbol that 2 or more voices contradict by all running over is taken as misread (Audiveris reads 7/8 as 3/4); it splits each staff into at most 4 fixed voices without overlap (voices 1 to 4 on top, 5 to 8 below), because Audiveris numbers up to 12 voices per system and repeats numbers between staves, and MuseScore assigns the voices only once per part, so the notes shifted in later bars; it completes incomplete tuplets (reduces 6:4 to 3:2, fills with hidden rests or rewrites them as plain note values, and drops them if there is no room); it fills with `<forward>` the short bars that do not fall on the MuseScore 1/128 grid; it removes the breath marks MuseScore would place after the barline; and it drops what goes past the bar. Then `zapada/runtime/musescore.py` engraves `score/omr.pdf` with MuseScore 4 without a window, in a single pass; if it fails, the error comes from its log in `<omr_state>/data/MuseScore/MuseScore4/logs/`. The MIDI and `omr.notes.json` come from the same repaired MusicXML.

Audiveris receives three constants (`-constant`): `WedgesBuilder.minLengthLow/High=500`, which disables hairpin detection (its exporter fails with a null exception on them and drops whole bars), `ImageLoading.pdfResolution` (300 dpi, variable `ZAPADA_OMR_PDF_DPI`) and `ProcessingSwitches.implicitTuplets=true`, which lets it infer triplets without a printed 3 (the Moonlight Sonata has eighth-note triplets without a number: without this constant Audiveris dropped notes for overfull voices). If groups that do not close remain even so, `musicxml_repair.py` infers the triplet from the group's duration.

Known limits of Audiveris in the test (Chopin, Ballade No. 1, Mutopia): see the quality section at the end.

## Tempo of the score

The MIDI of an imported score carries a tempo chosen as follows (`omr_tools/tempo_marking.py`), the first one that exists:

1. The metronome mark of the MusicXML (`<metronome>` or `<sound tempo>`), converted to quarter notes per minute (the beat unit and its dots are taken into account).
2. The tempo word that appears in the text of the score (words, credits, movement or work title, composer: Audiveris often leaves "Adagio sostenuto" in any of them), with the midpoint of its range. Table (ranges in quarter notes per minute, from the Wikipedia "Tempo" page, checked live on 2026-11-28; the midpoint is what is used): larghissimo 24, adagissimo and grave 24-40, largo 40-66, larghetto 44-66, lento 40-60, adagio 44-66 (55), adagietto 46-80, andante 56-108, andantino 80-108, marcia moderato 66-80, andante moderato 80-108, moderato 108-120, allegretto 112-120, allegro moderato 116-120, allegro 120-156, molto allegro and allegro vivace 124-156, vivace 156-176, vivacissimo and allegrissimo 172-176, presto 168-200, prestissimo 200. It is in `TEMPO_RANGES`.
3. 120 quarter notes per minute.

The tempo of the work is a piecewise map in quarter notes (`TempoMap` in `notes_io.py`): the initial tempo chosen above and each later change of the first instrument, whether a metronome mark or `<sound tempo>`, or a tempo word (same table of words, midpoint of the range), at its exact position in the bar (`read_tempo_marks`) and with the repeats unfolded. It is used to compute the seconds of notes.json and of the pedal and the `set_tempo` events of the MIDI (ticks = quarter notes times 480); the staff uses that MIDI for its clock. With a manual tempo the whole map is scaled by new / initial and the report keeps that new tempo as the work's. The chosen tempo and its origin (`metronome`, `word`, `default` or `manual`) are stored in `score/<source>.report.json`. The app lets you change it with Tempo... in the work's actions (between 20 and 300 quarter notes per minute): it runs `set-tempo` as a queue job with the progress dialog and reloads the work.

## Quality report

`import-score` of an image or PDF writes `score/<source>.report.json` with what the repair did (repaired bars, inferred and completed tuplets, cut notes). The "Import score" step shows those numbers in its detail, and when the work is opened, if notes were cut, the notice "The optical reading cut N notes; check the score." appears. The new work dialog with a local file reminds that MusicXML and MuseScore are exact and that PDFs and images are read optically.

## score

Steps (all in `engines/omr/omr_tools/`):

1. Source: the first of `piano-stem`, `audio` and `midi` that exists (or the one given).
2. Tempo map (`tempo_map.py`), the first source that works of these three. `score_cli` prints which one it used and stores it in `score/<source>.tempo.json` (format in `formats.md`):
   - **Alignment with the score** (`align.py`, `score_reference.py`), if `score/omr.musicxml` exists. music21 reads the onsets of the score (in quarter notes, without grace notes or tie continuations) and the bars with their meter. Bars the OMR lost (gaps in the numbering) are put back empty with the length of the previous one. The meter of each bar is the written one if it fits its content (a sixteenth-note tolerance); if not, the most common one among the 3 bars on each side. Then, subsequence DTW over onset events (chords grouped at 50 ms in the performance) with normalized chroma: the score is traversed whole and the performance has a free start and end, so an intro or music that continues at the end stays out. An event without a partner on one side costs at most 0.5 plus a penalty (0.1 if it is extra in the performance, 0.4 if it is missing from it), to tolerate notes the OMR lost or added. The larger penalty on the score side keeps the free end from piling the last bars into one instant, an output that would otherwise be cheaper than skipping the extra material at the end. Anchors come from the path (first onset of each score event with a chroma cost of 0.45 or less); those that stray more than a quarter note from the line between their neighbors are dropped and the rest are forced to increase (isotonic regression). If even so some bar ends up played at less than a quarter of the work's median tempo, its anchors are released (with a warning): it is interpolated between the neighbors or, at an edge, extrapolated at the tempo of the nearby anchors. Each bar is split into even beats in quarter notes and taken to seconds by interpolating between anchors (with the edge tempo outside them). Notes outside the aligned stretch stay out of the draft, with a warning giving the time range. If less than 30 % of the score is anchored, a warning is given and the next source is used. Memory: one byte per pair of events (about 5.5 MB for the Ballade No. 1), in less than 1 second.
   - **Downbeats marked in the app** (`downbeats` in `markers.json`), with 2 or more. Each one is an exact bar start; the first one is bar 1 (earlier notes stay out, with a warning). The inner beats are those of Beat This in that stretch if their count matches; the numerator is the bar's duration divided by the local beat, rounded. After the last marked one it continues with the Beat This downbeats. If there is also an alignment, the marked ones correct it locally: each one is assigned to the nearest aligned bar (within half a bar; the others are ignored with a warning), becomes exact there, is interpolated between neighboring marked ones, and the correction fades out over 2 bars.
   - **Beat This 1.1.0** (CPJKU, 2024) on `audio.wav`, on the processor that `zapada.runtime.device` chooses (GPU if there is one; on the CPU it uses the measured threads and priority, see docs/app.md). The `final0.ckpt` model lives in `beat_this/` inside the Torch folder (`torch_home` in docs/formats.md). The result is saved in `analysis/beats.json` and reused while it is newer than the audio. Without `audio.wav` or a cache a fixed tempo is estimated from the notes (it does not follow the rubato) and a warning is given. With strong rubato Beat This gets confused: on the Ballade No. 1 it gave 380 to 389 bars against 264 real ones.
3. Quantization (`grid.py`): each note is placed by interpolating between beats (so it follows the rubato) and taken to sixteenth notes; per beat a triplet is chosen if the onsets fit thirds better. With alignment the bars and meters are those of the score; with Beat This they come from its downbeats, with an anacrusis if the first downbeat is not the first beat, and the numerator is the number of beats in the bar. The meter of the draft is always in quarter notes (`n/4`): a 6/8 from the OMR comes out as 3/4.
4. Hands (`src/zapada/transcription/hands.py`): uses `hand` if every note has it; if not, dynamic programming per chord that splits by register, avoids hands spanning more than 14 semitones, keeps continuity and does not cross hands.
5. Score (`build_score.py`, music21): key by Krumhansl with notes weighted by duration, spelling according to the key signature, one chord per onset and hand (it lasts until its end or the next onset of that hand, so long notes under fast figures are cut), ties across bars, each triplet piece cut at the beat it crosses (MuseScore rejects incomplete groups), metronome marks when the smoothed tempo changes by 15 % or more.
6. PDF (skipped if MuseScore is not installed): **MuseScore 4.7.8** (`ZAPADA_MUSESCORE_BIN` if set, else the 1-click add-on in `<vendor>/musescore` from `zapada-studio install-addon musescore`, else `<bin>/MuseScore4.AppImage` or `MuseScore4.exe`, the standard macOS install, or `mscore4portable` or `mscore` on the PATH) with `QT_QPA_PLATFORM=offscreen`, without a window.

It is a readable draft, not an edition: a single voice per hand, no pedal, no articulations.

## Environment

- `zapada.runtime.engines.omr_environment()` is applied by `zapada-studio` and the score commands: it points `XDG_*`, the Java preferences, the JavaCPP cache (`-Dorg.bytedeco.javacpp.cachedir`) and `user-dirs.dirs` to the `omr_state` location (`<cache>/omr-state`, `ZAPADA_OMR_STATE_DIR`), so that neither Audiveris nor MuseScore creates anything at the root of `~` (`.javacpp` and `Documents` would otherwise appear on the first run). `ls -A ~` shows nothing new after a run.
- Dependencies: the `omr` extra of the root `pyproject.toml` (`uv sync --extra omr --extra cpu`, or `--extra cuda`); the engine runs with the same Python environment as the app, which already brings librosa, music21 and Beat This.
- Audiveris and MuseScore: `zapada-studio install-addon audiveris` and `zapada-studio install-addon musescore` install them in the `vendor` location (`<data>/vendor`, `ZAPADA_VENDOR_DIR`). A development checkout also reads Audiveris and tessdata from `engines/omr/vendor/` (ignored by git).
- Audiveris OCR: it uses the Tesseract legacy engine, which needs the full `eng.traineddata` (the system one only brings the LSTM engine). `zapada-studio install-addon audiveris` downloads it with Audiveris, and `zapada-studio install-tessdata` alone, to `<vendor>/tessdata/` from tesseract-ocr/tessdata (commit `ced78752cc61322fb554c280d13360b35b8684e4`, Apache-2.0 license, 23466654 bytes, sha256 `daa0c97d651c19fba3b25e81317cd697e9908c8208090c94c3905381c23fc047`, verified) and `zapada-studio score` and `import-score` point `TESSDATA_PREFIX` there.

## Tests

```
QT_QPA_PLATFORM=offscreen uv run pytest -q tests/test_omr*.py tests/test_score*.py tests/test_align*.py
```

`tests/test_score_build.py` is skipped only if `music21` is missing. The synthetic fixture (8 bars of G minor with rubato and a triplet) is in `tests/fixtures/score_work/`; it is regenerated with `tests/fixtures/score_make_fixture.py`. Its reference score for the alignment (the same notes in quarter notes, missing 1 in every 9 as an OMR would) is `tests/fixtures/align_reference.musicxml`, regenerated with `tests/fixtures/align_make_reference.py`. `tests/test_align_reference.py` is skipped without `music21`.

## Quality (Moonlight Sonata, 1st movement, 69 bars)

Measured with `zapada-studio import-score` on the PDF, comparing the raw Audiveris export with the result after the constants and the triplet inference. Right-hand notes per bar in the first bars: 9, 9, 9, 9, 6, 10, 11, 11 in the raw export; 12, 12, 12, 12, 6, 15, 14, 15 after the repair (the bars of eighth-note triplets have 12 notes).

| | Raw export | After the repair |
|---|---|---|
| Pitched events in the MusicXML | 854 | 1009 |
| Notes in the MIDI and notes.json | (raw export) | 1103 |
| Tempo | 120 | 55 (Adagio sostenuto) |
| Repaired bars / inferred triplets / cut notes | not measured | 13 / 13 / 49 |
| Duration | (at 120) 138 s | 301 s (at 55); 251 s after changing it to 66 |

The 49 cut notes are announced when the work is opened.

## Quality (Chopin, Ballade No. 1, Mutopia, 10 pages, 264 real bars)

Measured on the real `import-score` run. An "inconsistent bar" is a bar whose longest voice does not match the declared time signature.

| | Raw export | After the repair |
|---|---|---|
| Bars found | 249 of 264 | 263 of 264 |
| Inconsistent bars | 178 | 191 in the raw export (without the 6/4 time signature), 75 in the final MusicXML (shorter than the bar, completed with `<forward>`) |
| Time signatures | a single one (4/4) | 4/4 (1 to 7), 6/4 (8 to 206), 4/4 (207 to 263) |
| Notes in the MIDI | 4479 | 4152 |
| Notes in `omr.musicxml` | 4479 | 4528 (of 4673 in the raw export), 0 empty bars |
| MuseScore 4 | code 40, no PDF (then 80 bars replaced by rests) | code 0, a 16-page `score/omr.pdf`, no bar rejected |

What the repair addresses: the lost bars were an Audiveris exception when exporting hairpins (disabled with the constants above); the 6/4 time signature is inferred from the voices; and the MuseScore rejection came mostly from the Audiveris voice numbering (up to 12 per system, repeated between staves), plus incomplete tuplets, short bars off the grid and a breath mark after the barline (bar 185).

What is still wrong, unsolved:
- Bar 264 is missing (263 of 264): the raw Audiveris export already has 263 bars, so it is a reading problem and not a repair one (cause unconfirmed).
- 131 notes in 32 bars are dropped: 127 from voices that ran over the bar and 4 from single-note triplets with no room to be completed.
- The trimmed bars (32) and the dropped notes may be real notes misread by Audiveris; they were not checked note by note against the PDF.
- The time signature is inferred only from the duration of the voices: a change to a shorter time signature that Audiveris did not read is not detected (in a keyboard suite the section in 3/4 stays as 7/8, with the notes complete and half an eighth note empty per bar). Dropping the time signature after a run of bars that do not fill it is not done, because it cuts more notes. 300 dpi was not compared with 400 dpi on the full piece.

## Consistency between the staff and the piano roll

The notes of `notes.json` and of the MIDI of score works (`omr` and `notation`) are read by the same program that draws the staff: Verovio, on the already repaired `<source>.musicxml` (`omr_tools/score_notes.py`). The time comes from `renderToTimemap` with the repeats unfolded as the viewer does, the pitch from `getMIDIValuesForElement`, the staff from the MEI Verovio generates (with 2 or more staves the first one is the right hand and the others the left; with only one, `hand` stays `null`) and the pedal from the `<pedal>` marks of the MusicXML. Tied notes are merged into one (the tie is joined only if the next one starts where the previous one ends, within each pass of a repeat). Grace notes without duration are dropped and the velocity is 90, because Verovio does not provide it. Each note carries `score_id`, the id of the Verovio element: the engine and the app set the same seed (`xmlIdSeed`, constant `XML_ID_SEED` in `src/zapada/score/verovio_ids.py`) so that the ids are the same on each load, layout and transposition. That is why the engine runs with the Verovio of the `engines/omr` environment and the app with its own: they have to be the same version (6.4.1) or the ids change.

music21 stays only where it is needed: repair, key, building the transcription and format conversion. The consistency check is a test assertion (`tests/test_omr_reading.py`): it reads the MusicXML again with Verovio and requires `notes.json` to have the same ids, pitches and onsets. Measured with the three movements of the Moonlight Sonata, the staff and the roll have the same notes in every bar.

## Quality (a keyboard suite, 7/8 and 3/4, 363 bars)

Measured against the MIDI MuseScore exports from the same part (1965 notes), with a note comparison script (not included). Audiveris read the 7/8 as 3/4 and the repair cut what was left over in each bar.

| | Notes | Pitches found | DTW F1 | Cut notes |
|---|---|---|---|---|
| Without 7/8 among the candidate time signatures | 1645 | 83.7 % | 0.944 | 451 |
| With 7/8 among them | 1966 | 99.7 % | 0.996 | 2 |

Moonlight I, II and III and the Ballade No. 1 give the same inferred time signature and the same cut notes with and without 7/8 among the candidates.
