# Íconos de instrumentos

Set propio de Zapada Studio: un SVG por instrumento del catálogo, con el mismo id de su ficha, y un SVG por familia. Los dibujamos nosotros para esta app, sin copiar ni derivar de bibliotecas de íconos.

## Lenguaje visual

- Grilla de 24 x 24 (`viewBox="0 0 24 24"`).
- Un solo trazo de 1.5, extremos y uniones redondeados, el mismo peso en todos.
- Color con `currentColor`: el archivo no lleva colores fijos. La app lo pinta con el color del tema, claro u oscuro.
- Rellenos solo para puntos (agujeros, teclas, clavijas) y barras mínimas (tesituras), también en `currentColor`. No hay acento de color.
- Sin estilos, sin metadatos de editores, sin comentarios.
- Cada instrumento se reconoce por su silueta. Cuando dos siluetas se parecen, un detalle las separa:
  - Cuerdas con trastes: la guitarra de 6 tiene el mástil de 2 líneas, la de 7 suma una línea central y una cabeza más alta, la de 12 tiene 4 líneas en el mástil, los bajos son de doble corte con dos pastillas rectangulares, el de 4 cuerdas tiene 2 clavijas por lado, el de 5 tiene 3 y 2, el de 6 tiene 3 y 3, y el bajo sin trastes tiene puntos de referencia en lugar de trastes.
  - Cuerdas frotadas: el violín es el más chico, la viola es más grande, el violonchelo tiene puntal y el contrabajo un mástil muy largo.
  - Maderas: los saxos se distinguen por forma: el soprano es recto, el alto tiene un tudel corto, el tenor tiene una joroba y el barítono un lazo completo., el clarinete bajo tiene curva al final y el fagot, dos tubos.
  - Metales: la trompeta tiene pistones, el flugelhorn tiene pabellón redondo, la trompa tiene la espiral con el pabellón hacia el costado, y la tuba es más grande que el eufonio.
  - Armónicas: la diatónica no tiene pulsador; las cromáticas, sí, con 12 o 16 agujeros.
  - Teclados: el acordeón lado piano tiene teclas en el costado, el de botones tiene botones a la derecha, el de bajos Stradella tiene botones a la izquierda y el bandoneón tiene botones en los dos lados.
  - Voces: 6 tesituras en escalera, de la más aguda (arriba a la derecha) a la más grave (abajo a la izquierda), y el coro con 4 pentagramas.

## Archivos

- `<id>.svg`: un instrumento. El id es el del catálogo, en inglés y en kebab-case (`alto-sax`, `guitar-7-string`).
- `families/<family-id>.svg`: una familia (`keyboard`, `fretted`, `bowed`, `woodwind`, `brass`, `harmonica`, `percussion`, `voice`, `generic`).
- Si un instrumento no tiene dibujo propio, `instrument_icon` en `src/zapada/app/ui/instrument_icons.py` usa el de su familia.

## Cómo agregar un instrumento

1. Dibujar el SVG con este lenguaje, en `assets/instruments/<id>.svg`.
2. Sumar el id a `INSTRUMENT_IDS` en `tests/test_instrument_icons.py`.
3. Correr `PYTHONPATH=src QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_instrument_icons.py`.
