# Marca de Zapada Studio

El logo, sus fuentes, los design tokens y el manual de marca. El manual completo está en
[`manual/index.html`](manual/index.html): abrilo servido por HTTP desde la raíz del repo (lee `tokens/tokens.json` y
las capturas de `docs/images/`).

## La idea

"Zapada" es lo que se improvisa: va con trazo a mano (Caveat Brush) y en ámbar. "Studio" es lo ordenado: va en
Inter Display y en la grilla. La Z del ícono es una melodía de piano roll: 2 notas largas pintadas con las rayas del
signo "=" de Caveat Brush y 3 notas cortas celestes, prolijas, en escalera, sobre un círculo tostado oscuro.

## Archivos

| Archivo | Para qué |
| --- | --- |
| `../zapada.svg` | Ícono de la app: lo usan la ventana Acerca de y el instalador de escritorio |
| `zapada-mark.svg` | La Z sola, sin círculo, para usar sobre fondo tostado |
| `zapada-studio-dark.svg` | Logo completo para fondos oscuros |
| `zapada-studio-light.svg` | Logo completo para fondos claros (con el círculo) |
| `png/zapada-icon-<px>.png` | El ícono de 16 a 512 px |
| `tokens/tokens.json` | Design tokens en formato W3C DTCG: la fuente de verdad para la web |
| `tokens/tokens.css` | Variables CSS `--zs-*` generadas desde `tokens.json`; tema claro con `data-theme="light"` |
| `manual/index.html` | Manual de marca |
| `source/fonts/` | Caveat Brush y su licencia OFL |
| `source/exploration/` | Las páginas con las que se eligió el logo, en orden: conceptos, variantes de la Z, fuentes, nombre a mano, trazos y trazos de Caveat Brush |

Todos los SVG tienen el texto pasado a curvas: no dependen de fuentes instaladas.

## Cómo se regenera

Nada de esto se edita a mano: se cambia el generador o `tokens.json` y se regenera.

```bash
.venv/bin/python scripts/build-brand.py
```

Necesita Inkscape, `rsvg-convert` y la fuente Inter Display del sistema (paquete `fonts-inter`). fontTools ya está en
el entorno. Caveat Brush se toma de `source/fonts/` sin instalarla.

`tests/test_brand_tokens.py` comprueba que los colores de `tokens.json` sean los de `src/zapada/app/theme.py`, que
`tokens.css` esté al día y que los textos lleguen al contraste AA.
