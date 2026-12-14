# Instrument icons

Zapada Studio's own set: one SVG per instrument of the catalog, with the same id as its entry, and one SVG per family.
They are drawn for this app, without copying or deriving from icon libraries.

## Visual language

- A 24 x 24 grid (`viewBox="0 0 24 24"`).
- A single 1.5 stroke with round caps and joins, the same weight everywhere.
- Color through `currentColor`: the files carry no fixed colors. The app paints them with the theme color, light or
  dark.
- Fills only for dots (holes, keys, pegs) and small noteheads (the voices), also in `currentColor`. No accent color.
- No styles, no editor metadata, no comments.
- Each instrument is recognized by its silhouette. When two silhouettes look alike, a detail tells them apart:
  - Fretted strings: the 6-string guitar has a 2-line neck, the 7-string adds a center line and a taller head, the
    12-string has 4 lines on the neck; the basses are double cutaway with two rectangular pickups, the 4-string has 2
    pegs per side, the 5-string 3 and 2, the 6-string 3 and 3, and the fretless bass has reference dots instead of
    frets.
  - Bowed strings: the violin is the smallest, the viola is bigger, the cello has an endpin and the double bass a very
    long neck.
  - Woodwinds: the saxophones differ by shape: the soprano is straight, the alto has a short neck, the tenor has a hump
    and the baritone a full loop; the bass clarinet curves at the end and the bassoon has two tubes.
  - Brass: the trumpet has valves, the flugelhorn a round bell, the French horn the coil with the bell to the side, and
    the tuba is bigger than the euphonium.
  - Harmonicas: the diatonic has no slide button; the chromatics do, with 12 or 16 holes.
  - Keyboards: the piano accordion has keys on its side, the button accordion buttons on the right, the Stradella bass
    accordion buttons on the left and the bandoneon buttons on both sides.
  - Voices: each voice is a singing head with sound arcs over a 5-line staff with one note, which sits higher on the
    staff for the higher voices; the choir is 3 heads with their shoulders.

## Files

- `<id>.svg`: one instrument. The id is the catalog's, in English and kebab-case (`alto-sax`, `guitar-7-string`).
- `families/<family-id>.svg`: one family (`keyboard`, `fretted`, `bowed`, `woodwind`, `brass`, `harmonica`,
  `percussion`, `voice`, `generic`).
- If an instrument has no drawing of its own, `instrument_icon` in `src/zapada/app/ui/instrument_icons.py` uses its
  family's.

## Adding an instrument

1. Draw the SVG with this language in `assets/instruments/<id>.svg`.
2. Add the id to `INSTRUMENT_IDS` in `tests/test_instrument_icons.py`.
3. Run `QT_QPA_PLATFORM=offscreen uv run pytest -q tests/test_instrument_icons.py`.
