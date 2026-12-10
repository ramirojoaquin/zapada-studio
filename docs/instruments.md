# Fichas de instrumentos

Cada instrumento de Zapada Studio es una ficha de datos. Los visores (`src/zapada/app/viewers/`) leen estas fichas; los algoritmos de digitación
(`src/zapada/instruments/`) son puros y no conocen la interfaz. Agregar un instrumento a una familia existente es agregar
una ficha en el archivo de su familia, sin código.

## Dónde viven

- `src/zapada/instruments/data/<familia>.toml`: una tabla `[[instrument]]` por ficha. Hay 9 archivos, uno por familia:
  `keyboard`, `fretted`, `bowed`, `woodwind`, `brass`, `harmonica`, `percussion`, `voice`, `generic`.
- `src/zapada/instruments/data/fingerings/`: tablas de digitación de maderas que referencia una ficha en
  `fingering_table` (ver abajo).
- `src/zapada/instruments/data/percussion_pieces.toml`: piezas de batería (carril y nota GM).
- `src/zapada/instruments/data/layouts/`: disposiciones que referencia una ficha en `layout` (`bandoneon_142.toml`,
  `harmonica_richter_c.toml`, `harmonica_solo_c12.toml`, `harmonica_solo_c16.toml`).
- `src/zapada/instruments/catalog.py` carga y valida todo; un error indica archivo, ficha y campo.

## Campos de la ficha

| Campo | Tipo | Significado |
| --- | --- | --- |
| `id` | texto | Identificador único en inglés, kebab-case (`guitar`, `alto-sax`). |
| `name` | texto | Nombre visible en español. La interfaz lo traduce con `tr()`. |
| `family` | texto | Una de las 9 familias. Debe coincidir con el archivo. |
| `description` | texto | Dato corto de configuración (sale del catálogo). |
| `icon` | texto | Ruta `assets/instruments/<id>.svg`. Un SVG por instrumento. |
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
| `pitched` | booleano | Informativo, el código no lo lee: la altura sale de `range_low` (un instrumento sin `range_low` es sin altura: batería, congas). |
| `fingering_table` | texto | Solo maderas: tabla de `data/fingerings/<id>.toml` (`saxophone`, `flute`). |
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
- Digitaciones de maderas: "Zapada Studio, elaboración propia" (GPL-3.0-or-later). No se encontró una fuente abierta con
  licencia que permita redistribuirla (las tablas de WFG, Yamaha, las apps y los repositorios consultados no declaran
  licencia de reutilización), así que las tablas se escribieron desde el conocimiento del instrumento, sin copiar la
  presentación de ninguna tabla de terceros. Las digitaciones dudosas llevan `doubt`.
- Metales: sin tabla; los pistones y la vara se calculan desde la serie armónica (`brass.py`).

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

## Tablas de digitación de maderas

Una tabla por sistema de digitación en `data/fingerings/<id>.toml`, en nota escrita (lo que lee el músico; la ficha
dice la transposición). Varias fichas pueden compartir una tabla: soprano, alto y tenor usan `saxophone`.

| Campo | Tipo | Significado |
| --- | --- | --- |
| `name` | texto | Nombre de la tabla. |
| `low`, `high` | nota | Rango escrito que cubre la tabla, sin huecos. Tiene que entrar en el rango escrito de la ficha. |
| `register_keys` | lista | Llaves de registro (octava, portavoz, llaves al ataque del fagot). |
| `extends` | texto | Tabla madre (un solo nivel): hereda sus llaves y digitaciones. |
| `drop_keys` | lista | Llaves de la madre que este instrumento no tiene (el pie de Do en el flautín). |
| `[[key]]` | tabla | Diagrama: `id`, `name` (visible), `x` (a lo ancho) e `y` (a lo largo, desde la boquilla). |
| `[[fingering]]` | tabla | `note`, `register` (1 = fundamental), `keys` (llaves apretadas o agujeros tapados), `half` (agujeros a medio tapar), `alternate` (alterna), `label` (nombre de la alterna) y `doubt` (por qué queda en duda). |

Una nota escrita en la tabla hija reemplaza todas las digitaciones de esa nota en la madre. El cargador
(`load_fingering_table` en `catalog.py`) rechaza una tabla con un semitono sin digitación principal o con dos, una
digitación fuera de `low` y `high`, una llave que no está en el diagrama, o una ficha cuya tabla se sale de su rango
escrito. Los tests de `tests/test_instruments_fingering_tables.py` comprueban además que ninguna principal repite la de
otra nota del mismo registro, que en los saxos de Re5 a Do#6 escritos la digitación es la de la octava de abajo más la
llave de octava y que en los clarinetes de Si4 a Do6 es la del chalumeau más el registro (a la duodécima).

| Tabla | Fichas | Rango escrito |
| --- | --- | --- |
| `saxophone` | saxos soprano, alto y tenor | Sib3 a Fa#6 |
| `baritone-saxophone` | saxo barítono (`saxophone` más La grave) | La3 a Fa#6 |
| `flute` | flauta, sistema Boehm con pie de Do | Do4 a Do7 |
| `piccolo` | flautín (`flute` sin pie de Do) | Re4 a Do7 |
| `recorder-baroque` | flauta dulce soprano, digitación barroca | Do4 a Re6 |
| `quena` | quena en Sol | Sol4 a La6 |
| `clarinet` | clarinete en Sib, sistema Boehm | Mi3 a Do6 |
| `bass-clarinet` | clarinete bajo (`clarinet` más Mib grave) | Mib3 a Do6 |
| `oboe` | oboe, sistema conservatorio | Sib3 a Do6 |
| `english-horn` | corno inglés (`oboe` sin Sib grave) | Si3 a Do6 |
| `bassoon` | fagot, sistema Heckel | Sib1 a Re4 |

Quedan fuera de las tablas: el altísimo del saxo y del clarinete, el extremo agudo del oboe y del corno inglés (desde
Do#6 escrito) y el registro de tenor del fagot (desde Mib4). La flauta dulce tiene solo la digitación barroca.

## Cómo agregar una ficha

1. Abrir el archivo de la familia (por ejemplo `data/woodwind.toml`).
2. Agregar una tabla `[[instrument]]` con los campos de arriba y al menos una `[[instrument.source]]` que cubra cada dato.
3. Correr la suite. `tests/test_instruments_data.py` carga las fichas y valida rango, transposición, fuente y licencia.

Una ficha nueva en una familia existente no necesita código. Una familia nueva sí: requiere un algoritmo en
`src/zapada/instruments/families.py` (el test verifica que cada familia tenga uno).
