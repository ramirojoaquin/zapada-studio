# Fichas de instrumentos

Cada instrumento de Zapada es una ficha de datos. Los visores (otra fase) leen estas fichas; los algoritmos de digitación
(`src/zapada/instruments/`) son puros y no conocen la interfaz. Agregar un instrumento a una familia existente es agregar
una ficha en el archivo de su familia, sin código.

## Dónde viven

- `src/zapada/instruments/data/<familia>.toml`: una tabla `[[instrument]]` por ficha. Hay 9 archivos, uno por familia:
  `keyboard`, `fretted`, `bowed`, `woodwind`, `brass`, `harmonica`, `percussion`, `voice`, `generic`.
- `src/zapada/instruments/data/percussion_pieces.toml`: piezas de batería (carril y nota GM).
- `src/zapada/instruments/data/layouts/`: disposiciones que referencia una ficha en `layout` (`bandoneon_142.toml`,
  `harmonica_richter_c.toml`, `harmonica_solo_c12.toml`, `harmonica_solo_c16.toml`).
- `src/zapada/instruments/catalog.py` carga y valida todo; un error indica archivo, ficha y campo.

## Campos de la ficha

| Campo | Tipo | Significado |
| --- | --- | --- |
| `id` | texto | Identificador único en inglés, kebab-case (lista de F4) (`guitar`, `alto-sax`). |
| `name` | texto | Nombre visible en español. La interfaz lo traduce con `tr()`. |
| `family` | texto | Una de las 9 familias. Debe coincidir con el archivo. |
| `description` | texto | Dato corto de configuración (sale del catálogo). |
| `icon` | texto | Ruta `assets/instruments/<id>.svg`. Solo la ruta: el ícono lo hace la fase de íconos. |
| `range_low`, `range_high` | nota | Rango en altura real (sonido), como `E2` o `Bb5`. Ausente si no tiene altura. |
| `transposition` | entero | Sonido real menos escrito, en semitonos (`-2` para trompeta en Sib, `-12` para guitarra). Valores: 0, 12, 24, -2, -7, -9, -12, -14, -21. |
| `[[instrument.tuning]]` | tabla | Afinación: `name` y `strings` (notas sonoras, en el orden de la ficha). La primera es la estándar. |
| `frets` | entero | Trastes. 0 = sin trastes. |
| `valves` | entero | Pistones (2 a 5). |
| `slide_positions` | entero | Posiciones de la vara (7 en el trombón). |
| `harmonic_base` | nota | Sonido del segundo armónico abierto del tubo: base del cálculo de pistones y vara. |
| `trigger_base` | nota | Solo en el corno doble: segundo armónico de la otra tonalidad, que suena con el gatillo (pulgar). |
| `holes`, `harmonica_kind` | entero, texto | Agujeros y `diatonic` o `chromatic`. |
| `layout` | texto | Disposición que usa el instrumento (`bandoneon_142`). Obligatoria en las armónicas. |
| `pitched` | (ausente) | Un instrumento sin `range_low` es sin altura (batería, congas). |
| `musician_review` | booleano | `true` mientras una digitación o un dato de técnica no lo revisó un músico. |
| `[[instrument.source]]` | tabla | Fuentes: `name`, `license`, `url` y `covers` (los campos que cubre). |

## Fuentes y licencias

Cada dato de la ficha tiene que estar cubierto por una fuente, en `covers`. El validador rechaza una ficha con un campo
sin fuente. La fuente dice de dónde sale el dato y con qué licencia, para que la sección Acerca de la pueda listar.

- Rangos, transposiciones, trastes y cuerdas del catálogo: elaboración propia del proyecto (licencia GPL-3.0-or-later).
  Son rangos aproximados.
- Bandoneón de 142 voces: Omar Caccia, layout del 142 (CC BY 4.0), con comprobación contra Krapovickas (2012) y Heveling.
  Los nombres de las fuentes de comprobación figuran en `bandoneon_142.toml`.
- Piezas de batería: números de nota de General MIDI (MIDI Manufacturers Association). Son solo números de nota; no se copió
  ninguna tabla con texto.
- Afinaciones: convención de la práctica musical; tabla propia.
- Digitaciones de maderas y metales: sin tabla. No se encontró una fuente abierta con licencia que permita redistribuirla
  (las tablas de WFG, Yamaha, las apps y los repositorios de digitación consultados no declaran licencia de reutilización).
  La ficha queda sin tabla hasta que haya una fuente, o hasta que un músico la escriba.

Las tablas de digitación se marcan para revisión de un músico con `musician_review = true`.

## Disposiciones de armónica

Cada armónica nombra en `layout` un archivo de `data/layouts/` escrito en Do. Encabezado: `kind` (`diatonic` o
`chromatic`, igual que `harmonica_kind`) y `key = "C"`. Después, una tabla `[[hole]]` por agujero, numerados desde 1:
`number`, `blow` (nota al soplar) y `draw` (nota al aspirar), en altura real. La tonalidad de la armónica corre todo el
mapa por el camino más corto (Sol suena Sol3, Fa# suena Fa#4).

- `harmonica_richter_c`: diatónica de 10 agujeros. Tabla `[[bend]]` con `hole`, `kind` y `note`: `draw` y `blow` bajan
  la nota del agujero 1 a 3 semitonos sin llegar a la otra lengüeta (los semitonos se calculan); `overblow` (agujeros 1, 4,
  5 y 6) y `overdraw` (7, 9 y 10) suben un semitono por encima de la nota más alta del agujero. Bendas encendidas por
  defecto; overblows y overdraws son avanzados y van apagados. El cargador rechaza una técnica que no corresponde a su
  agujero.
- `harmonica_solo_c16` y `harmonica_solo_c12`: cromáticas en afinación solista (cada 4 agujeros, soplar Do Mi Sol Do y
  aspirar Re Fa La Si). La corredera sube un semitono cualquier agujero y no se escribe: la de 16 va de Do3 a Do#7 y la de
  12 de Do4 a Do#7. Sin bendas modeladas.

## Cómo agregar una ficha

1. Abrir el archivo de la familia (por ejemplo `data/woodwind.toml`).
2. Agregar una tabla `[[instrument]]` con los campos de arriba y al menos una `[[instrument.source]]` que cubra cada dato.
3. Correr la suite. `tests/test_instruments_data.py` carga las fichas y valida rango, transposición, fuente y licencia.

Una ficha nueva en una familia existente no necesita código. Una familia nueva sí: requiere un algoritmo en
`src/zapada/instruments/families.py` (el test verifica que cada familia tenga uno).
