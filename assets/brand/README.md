# Zapada Studio brand

The logo, its fonts, the design tokens and the brand manual. The full manual is in
[`manual/index.html`](manual/index.html): open it served over HTTP from the root of the repository (it reads
`tokens/tokens.json` and the screenshots in `docs/images/`).

## The idea

"Zapada" (a jam session in Rioplatense Spanish) is what gets improvised: it is hand drawn (Caveat Brush) and amber.
"Studio" is the orderly part: it is set in Inter Display and on the grid. The Z of the icon is a piano roll melody: 2
long notes painted with the strokes of the "=" sign of Caveat Brush and 3 short, tidy sky blue notes in a staircase, on
a dark toasted circle.

## Files

| File | What for |
| --- | --- |
| `../zapada.svg` | App icon: the window and taskbar icon and the installers' icon |
| `zapada-mark.svg` | The Z alone, without the circle, for use on a toasted background |
| `zapada-studio-dark.svg` | Full logo for dark backgrounds |
| `zapada-studio-light.svg` | Full logo for light backgrounds (with the circle) |
| `png/zapada-icon-<px>.png` | The icon from 16 to 512 px |
| `png/zapada-studio-watermark.png` | The watermark of the exported videos: the icon with the name in a light color and a soft shadow, 640 px wide on a transparent background (`scripts/build-brand.py`) |
| `zapada.ico` | The icon of the Windows installer (16 to 256 px, packed from the PNGs) |
| `tokens/tokens.json` | Design tokens in the W3C DTCG format: the source of truth for the web |
| `tokens/tokens.css` | `--zs-*` CSS variables generated from `tokens.json`; light theme with `data-theme="light"` |
| `manual/index.html` | Brand manual |
| `source/fonts/` | Caveat Brush and its OFL license |

Every SVG has its text converted to curves: they do not depend on installed fonts.

## How it is regenerated

None of this is edited by hand: change the generator or `tokens.json` and regenerate.

```bash
.venv/bin/python scripts/build-brand.py
```

It needs Inkscape, `rsvg-convert` and the system Inter Display font (package `fonts-inter`). fontTools is already in the
environment. Caveat Brush is taken from `source/fonts/` without installing it.

`tests/test_brand_tokens.py` checks that the colors of `tokens.json` are those of `src/zapada/app/ui/theme.py`, that
`tokens.css` is up to date and that the texts reach AA contrast.
