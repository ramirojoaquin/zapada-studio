# Instrument data files

Each instrument in Zapada Studio is a data file entry. The viewers (`src/zapada/app/viewers/`) read these entries; the
fingering algorithms (`src/zapada/instruments/`) are pure and know nothing about the interface. Adding an instrument to
an existing family means adding an entry to its family's file, with no code.

## Where they live

- `src/zapada/instruments/data/<family>.toml`: one `[[instrument]]` table per entry. There are 9 files, one per family:
  `keyboard`, `fretted`, `bowed`, `woodwind`, `brass`, `harmonica`, `percussion`, `voice`, `generic`.
- `src/zapada/instruments/data/fingerings/`: woodwind fingering tables that an entry references in `fingering_table`
  (see below).
- `src/zapada/instruments/data/percussion_pieces.toml`: drum pieces, one `[[piece]]` per piece: `id`, `name`, `lane`, `gm_note` and `staff_position`.
- `src/zapada/instruments/data/percussion_sounds.toml`: the lanes of the percussion transcription and viewer (`[[lane]]`: `id`, `kit_lane` if it is a drum kit piece) and every sound the classifier can name (`[[sound]]`: `class`, `lane`, `articulation`, `drum`, `gm_note` and, for the Zapada extension notes, `playback_note`); see docs/formats.md, "Percussion".
- `src/zapada/instruments/data/layouts/`: layouts that an entry references in `layout` (`bandoneon_142.toml`,
  `harmonica_richter_c.toml`, `harmonica_solo_c12.toml`, `harmonica_solo_c16.toml`).
- `src/zapada/instruments/catalog.py` loads and validates everything; an error names the file, the entry and the field.

## Entry fields

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | Unique identifier in English, kebab-case (`guitar`, `alto-sax`). |
| `name` | text | Stored name, in English. The interface translates it with `tr()` through the name of the id (`app/ui/data_names.py`). |
| `family` | text | One of the 9 families. Must match the file. |
| `description` | text | Short configuration note (comes from the catalog). |
| `icon` | text | Path `assets/instruments/<id>.svg`. One SVG per instrument. |
| `range_low`, `range_high` | note | Range in concert pitch (sounding), such as `E2` or `Bb5`. Absent if it has no pitch. |
| `transposition` | integer | Sounding minus written pitch, in semitones (`-2` for the B flat trumpet, `-12` for the guitar). Values: 0, 3, 12, 24, -2, -3, -5, -7, -9, -12, -14, -21. |
| `[[instrument.tuning]]` | table | Tuning: `name` and `strings` (sounding notes, in the entry's order). The first one is the standard. |
| `frets` | integer | Frets. 0 = fretless. |
| `valves` | integer | Valves (3 or 4 in the catalog). |
| `slide_positions` | integer | Slide positions (7 on the trombone). |
| `harmonic_base` | note | Sound of the second open harmonic of the tube: base of the valve and slide calculation. |
| `trigger_base` | note | Only on the double horn: second harmonic of the other key, which sounds with the trigger (thumb). |
| `holes`, `harmonica_kind` | integer, text | Holes and `diatonic` or `chromatic`. |
| `layout` | text | Layout the instrument uses (`bandoneon_142`). Required for harmonicas. |
| `pitched` | boolean | Informative, the code does not read it: the pitch comes from `range_low` (an instrument without `range_low` is unpitched: drums, congas). |
| `fingering_table` | text | Woodwinds only: table in `data/fingerings/<id>.toml` (`saxophone`, `flute`). |
| `musician_review` | boolean | `true` while a fingering or a technique detail has not been reviewed by a musician. |
| `[[instrument.source]]` | table | Sources: `name`, `license`, `url` and `covers` (the fields it covers). |

## Sources and licenses

Every value in the entry has to be covered by a source, in `covers`. The validator rejects an entry with a field
without a source. The source says where the value comes from and under which license, so that the About section can
list it.

- Ranges, transpositions, frets and strings of the catalog: the project's own work (GPL-3.0-or-later license). They are
  approximate ranges.
- 142-voice bandoneon: Omar Caccia, layout of the 142 (CC BY 4.0), checked against Krapovickas (2012) and Heveling. The
  names of the checking sources are in `bandoneon_142.toml`.
- Drum pieces: General MIDI note numbers (MIDI Manufacturers Association). They are only note numbers; no table with
  text was copied.
- Tunings: convention of musical practice; own table.
- Woodwind fingerings: "Zapada Studio, own work" (GPL-3.0-or-later). No open source with a license allowing
  redistribution was found (the WFG and Yamaha tables, the apps and the repositories consulted declare no reuse
  license), so the tables were written from knowledge of the instrument, without copying the presentation of any
  third-party table. Doubtful fingerings carry `doubt`.
- Brass: no table; valves and slide are computed from the harmonic series (`brass.py`).

The fingering tables are marked for review by a musician with `musician_review = true`.

## Own estimates

Most of the catalog (ranges, transpositions, descriptions, frets and strings) is the project's own estimate, not
copied from a published table. The values are approximations written from knowledge of each instrument, so they are
marked `musician_review = true` and can be corrected by any musician who finds a mistake: open an issue or a pull
request with the right value and, if possible, a reference.

## Harmonica layouts

Each harmonica names in `layout` a file in `data/layouts/` written in C. Header: `kind` (`diatonic` or `chromatic`,
same as `harmonica_kind`) and `key = "C"`. Then one `[[hole]]` table per hole, numbered from 1: `number`, `blow` (note
when blowing) and `draw` (note when drawing), in concert pitch. The harmonica's key shifts the whole map by the shortest
way (G sounds G3, F sharp sounds F#4).

- `harmonica_richter_c`: 10-hole diatonic. A `[[bend]]` table with `hole`, `kind` and `note`: `draw` and `blow` lower the
  hole's note by 1 to 3 semitones without reaching the other reed (the semitones are computed); `overblow` (holes 1, 4,
  5 and 6) and `overdraw` (7, 9 and 10) go one semitone above the hole's highest note. Bends are on by default;
  overblows and overdraws are advanced and off. The loader rejects a technique that does not belong to its hole.
- `harmonica_solo_c16` and `harmonica_solo_c12`: chromatics in solo tuning (every 4 holes, blow C E G C and draw D F A
  B). The slide raises any hole by a semitone and is not written: the 16-hole goes from C3 to C#7 and the 12-hole from
  C4 to C#7. No bends modeled.

## Woodwind fingering tables

One table per fingering system in `data/fingerings/<id>.toml`, in written pitch (what the musician reads; the entry
gives the transposition). Several entries can share a table: soprano, alto and tenor use `saxophone`.

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | text | Name of the table. |
| `low`, `high` | note | Written range the table covers, without gaps. It has to fit within the entry's written range. |
| `register_keys` | list | Register keys (octave, speaker, the bassoon's flick keys). |
| `extends` | text | Parent table (a single level): inherits its keys and fingerings. |
| `drop_keys` | list | Keys of the parent this instrument does not have (the C foot on the piccolo). |
| `[[key]]` | table | Diagram: `id`, `name` (visible), `x` (across) and `y` (along, from the mouthpiece). |
| `[[fingering]]` | table | `note`, `register` (1 = fundamental), `keys` (pressed keys or covered holes), `half` (half-covered holes), `alternate` (alternate fingering), `label` (name of the alternate) and `doubt` (why it stays in doubt). |

A written note in the child table replaces all the fingerings of that note in the parent. The loader
(`load_fingering_table` in `catalog.py`) rejects a table with a semitone without a main fingering or with two, a
fingering outside `low` and `high`, a key that is not in the diagram, or an entry whose table goes outside its written
range. The tests in `tests/test_instruments_fingering_tables.py` also check that no main fingering repeats that of
another note in the same register, that on the saxophones from written D5 to C#6 the fingering is the octave below plus
the octave key, and that on the clarinets from B4 to C6 it is the chalumeau one plus the register key (at the twelfth).

| Table | Entries | Written range |
| --- | --- | --- |
| `saxophone` | soprano, alto and tenor saxophones | Bb3 to F#6 |
| `baritone-saxophone` | baritone saxophone (`saxophone` plus low A) | A3 to F#6 |
| `flute` | flute, Boehm system with C foot | C4 to C7 |
| `piccolo` | piccolo (`flute` without the C foot) | D4 to C7 |
| `recorder-baroque` | soprano and tenor recorders, baroque fingering (C fingering) | C4 to D6 |
| `recorder-alto` | alto and sopranino recorders, baroque fingering in F (`recorder-baroque` five semitones up, written at the sounding pitch of the alto) | F4 to G6 |
| `quena` | quena in G | G4 to A6 |
| `clarinet` | B flat clarinet, Boehm system | E3 to C6 |
| `bass-clarinet` | bass clarinet (`clarinet` plus low E flat) | Eb3 to C6 |
| `oboe` | oboe, conservatory system | Bb3 to C6 |
| `english-horn` | English horn (`oboe` without low B flat) | B3 to C6 |
| `bassoon` | bassoon, Heckel system | Bb1 to D4 |

Left out of the tables: the altissimo of the saxophone and the clarinet, the top end of the oboe and the English horn
(from written C#6) and the tenor register of the bassoon (from E flat 4). The recorders have only the baroque fingering.

The woodwinds that share a table (alto and bass flutes with `flute`, clarinets in A and E flat with `clarinet`, the contrabassoon with `bassoon`, the tenor recorder with `recorder-baroque`) have the same fingering as their model and differ only in range and transposition (alto flute in G, -5; bass flute, -12; clarinet in A, -3; clarinet in E flat, +3; contrabassoon, -12; sopranino recorder, +12). They are derived from the family, not from a third-party chart. Not added for lack of a fingering chart we could write without copying: the tin whistle and the pan flute (a pan flute has one pipe per note, there is nothing to finger).

## Saxophone suggestion

When the Keys viewer reads a part that is a saxophone without a type, or is not a woodwind, it suggests the saxophone
(`woodwind.suggest_saxophones`, editable in the bar). The register gives each saxophone the fraction of the melody that
fits its real range, minus 0.1 per shifted octave and note. When the part's track has audio, the timbre adds up to 0.5
(`TIMBRE_WEIGHT`): `zapada.audio.note_brightness` reads 0.4 s from the middle of the 32 longest notes and measures
the harmonic centroid of each one (the mean harmonic number of the first 12, weighted by their power, at the
transcribed pitch), and `woodwind.timbre_scores` compares it with the brightness a saxophone has at that point of its
range: rich low in the range (3.9) and close to a sine at the top (1.8). That curve (`BRIGHTNESS_CURVE`, quadratic,
spread 0.94) was measured on the 300 samples of the four MTG SoloSax saxophones with
`scripts/measure-sax-brightness.py`; it is the same on the four sizes, so on a melody that fits several of them the
brightness says where in its range the instrument is playing. The notice of the bar says "suggested by timbre and
register" or, without the track's audio, "suggested by register".

## Piano accordion and Stradella bass

The piano accordion entry (`piano-accordion`) has the usual treble keyboard of 41 keys, F3 to A6 (`range_low` and
`range_high`); its viewer draws those keys on top and the left-hand Stradella bass below. The bass follows the
standard 120-bass layout (`zapada.instruments.stradella`): 20 columns along the circle of fifths, from B double flat
to A sharp, with C in column 9, and 6 rows from the bellows out: counterbass (the major third above the column's
root), bass (the root), and the major, minor, 7th and diminished chords of the root. The 7th and diminished buttons
leave out the fifth, as on the instrument. Each attack of the left hand goes to buttons by `assign_stradella`: a single
note to the bass or counterbass button closest to the previous one (counterbass costs 1.5 columns more, so it is used
only when it is nearer); a chord whose notes match a chord row (7th, diminished, major or minor, in that order) to that
chord button with its root, with a separate bass under it (7 semitones or more below the chord) on its own bass
button; anything else, one bass button per note. The first button is the one closest to C. Which notes the left hand
plays: those of the left hand of the part (the hand split by pitch of `zapada.transcription.hands`, editable in the
piano hands editor) when it has both hands, otherwise those below the treble keyboard. Source of the layout: Wikipedia "Stradella bass system"; the entry stays marked `musician_review`, the
choice of buttons is our own rule and has not been checked by an accordionist. The free-bass systems (converter
basses) are not drawn.

The Stradella bass entry (`stradella-accordion`) has no range of its own (its octave depends on the reeds); a part
with that instrument opens the same viewer.

## How to add an entry

1. Open the family's file (for example `data/woodwind.toml`).
2. Add an `[[instrument]]` table with the fields above and at least one `[[instrument.source]]` that covers each value.
3. Run the suite. `tests/test_instruments_data.py` loads the entries and validates range, transposition, source and
   license.

A new entry in an existing family needs no code. A new family does: it needs its own fingering or assignment module
in `src/zapada/instruments/` and the viewer that draws it.
