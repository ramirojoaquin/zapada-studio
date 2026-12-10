# Zapada Studio

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/zapada-studio-dark.svg">
    <img src="assets/brand/zapada-studio-light.svg" alt="Zapada Studio" width="360">
  </picture>
</p>

App de escritorio para sacar temas de oído: abrís un video, un audio, un MIDI o una partitura y Zapada Studio te muestra las
notas, separa los instrumentos y te deja practicar con la obra a la velocidad y en el tono que quieras.

![Una obra abierta en Zapada Studio: notas que caen sobre el teclado, con las dos manos en colores distintos](docs/images/obra.png)

## Qué hace

- **Biblioteca de obras.** Cada obra es una carpeta con su video, su audio y todo lo que Zapada Studio saca de ella. Se crea
  desde una URL (yt-dlp), un archivo de video o audio, un MIDI o una partitura (PDF, imagen, MusicXML, MuseScore, MEI,
  ABC, Humdrum).
- **Reproductor de práctica.** Velocidad y altura independientes (Rubber Band R3), loops A y B, marcadores, cuadro a
  cuadro instantáneo, pantalla completa y atajos de teclado para todo (`Ctrl+K` abre la paleta de comandos).
- **Notas en pantalla.** Piano roll que se desplaza o notas que caen sobre el teclado, con mano izquierda y derecha en
  colores distintos, espectrograma por debajo y partitura sincronizada.
- **Transcripción.** Audio de piano a MIDI con Transkun (en GPU o en CPU), notas de cualquier pista separada con el
  motor de su familia (SwiftF0 en la voz, el bajo, los metales y las cuerdas frotadas; Basic Pitch en la guitarra y
  el resto) y golpes de cada pieza de la batería.
- **Separación de instrumentos.** Voz, bajo, batería, guitarra, piano y otros (BS-Roformer-SW), voz principal y coros,
  las 6 piezas de la batería (DrumSep) y hasta 53 instrumentos dentro de "otros" (Mega 53), con un mezclador por pista
  y el modo "Yo toco" para practicar sobre la banda sin tu parte.
- **Letra.** Versos, palabras y sílabas de la voz principal con WhisperX.
- **Partituras.** Lectura óptica de PDF e imágenes con Audiveris y una partitura borrador desde las notas transcriptas
  (music21 y MuseScore).
- **Acordes y estructura.** Acordes leídos del audio (Chordino) y secciones de la canción (intro, estrofa,
  estribillo), editables.
- **Práctica.** Metrónomo con cuenta previa, tomas grabadas encima de la obra, afinador y registro de práctica.
- **Exportar.** Video MP4 con los visores, audio de la mezcla, MIDI, DAWproject y paquete `.zapada` para llevar la
  obra a otra máquina.
- **Teclado MIDI.** Modo de espera: la obra avanza cuando tocás la nota que sigue.
- **Interfaz en español y en inglés**, con el cambio de idioma al instante.

![La biblioteca de obras](docs/images/biblioteca.png)

## Instalación

Bajá el instalador de tu sistema de la [última versión](https://github.com/ramirojoaquin/zapada-studio/releases/latest).
No hace falta Python ni nada más: el instalador trae todo lo que la app necesita para abrir obras, reproducirlas y
practicar. La primera vez que abrís la app, Zapada Studio mira tu placa de video y baja solo su motor de IA (el que
separa instrumentos, transcribe y saca la letra): te dice antes cuánto baja (de 0,5 GB sin placa a unos 4 GB con una
NVIDIA) y podés dejarlo para más tarde con "Más tarde". Si la descarga se corta, sigue desde donde quedó.

### Linux

En una terminal, una sola línea (deja la app en `~/.local/bin` y en el menú de aplicaciones):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-linux.sh | sh
```

O a mano: bajá `Zapada-Studio-<versión>-x86_64.AppImage`, dale permiso de ejecución (en Archivos, clic derecho >
Propiedades > "Ejecutable como programa", o `chmod +x` en la terminal) y abrila con doble clic. La primera vez se agrega
sola al menú de aplicaciones. Funciona en distribuciones con glibc 2.34 o más nueva (Ubuntu 22.04, Debian 12, Fedora
35 y posteriores).

### Windows

Bajá `Zapada-Studio-<versión>-x64.msi` y abrilo con doble clic. Se instala para tu usuario, sin pedir permisos de
administrador, y queda en el menú Inicio. Si Windows muestra "Windows protegió tu PC", elegí "Más información" y
después "Ejecutar de todas formas".

### macOS (Apple Silicon)

En la Terminal, una sola línea (copia la app a Aplicaciones y macOS no pide nada más):

```bash
curl -fsSL https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/install-macos.sh | sh
```

O a mano: bajá `Zapada-Studio-<versión>-arm64.dmg`, abrilo y arrastrá Zapada Studio a Aplicaciones. Como la app no
está notarizada por Apple, la primera vez macOS no la deja abrir. Se destraba una sola vez:

1. Abrí Zapada Studio. Aparece un aviso de que Apple no pudo verificarla: tocá "Listo".
2. Abrí Ajustes del Sistema > Privacidad y seguridad y bajá hasta el mensaje sobre Zapada Studio.
3. Tocá "Abrir igualmente", confirmá en el segundo aviso con "Abrir igualmente" y poné tu contraseña de la Mac.

Desde ahí abre normal, también después de cada actualización que baje la propia app.

### Requisitos

- **Placa de video (opcional).** Con una NVIDIA, una AMD Radeon RX 7000 o 9000 (Linux), una Intel Arc o una Mac con
  Apple Silicon los motores de IA van mucho más rápido. Sin placa, o si la placa no responde, todo corre en el
  procesador: funciona igual, más lento. La app elige sola y avisa si no pudo usar la placa.
- **Espacio en disco.** El instalador ocupa unos 0,5 GB y el motor de IA de 1 a 9 GB según la placa (con CUDA, unos
  7,5 GB); los modelos de separación, unos 2,6 GB más.
- **Instalar desde el código** (para desarrollar o en otro sistema): ver [CONTRIBUTING.md](CONTRIBUTING.md).

## Uso desde la terminal

Todo lo que hace la app también se puede correr a mano con `zapada-studio`:

| Comando | Qué hace |
| --- | --- |
| `zapada-studio app` | Abre la app |
| `zapada-studio fetch <url o archivo> <carpeta-obra>` | Crea una obra: baja el video, arma el proxy y el audio |
| `zapada-studio transcribe-audio <carpeta-obra>` | Audio de piano a MIDI (Transkun) |
| `zapada-studio separate-stems <carpeta-obra>` | Separa los instrumentos |
| `zapada-studio lyrics <carpeta-obra>` | Saca la letra de la voz principal |
| `zapada-studio import-score <archivo> <carpeta>` | Partitura a MusicXML, MIDI y PDF |

`zapada-studio` sin argumentos lista todos. La guía completa de la app y sus atajos está en [docs/app.md](docs/app.md) y el
formato de las carpetas de obra en [docs/formats.md](docs/formats.md).

## Pruebas

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q           # en paralelo (8 workers); `-n 0` la corre en serie
```

Las pruebas corren sin ventana y sin GPU. Para contribuir: [CONTRIBUTING.md](CONTRIBUTING.md); la estructura del código
y las reglas del proyecto están en [AGENTS.md](AGENTS.md).

## Licencia

Zapada Studio es software libre bajo la [GNU General Public License](LICENSE), versión 3 o (a tu elección) cualquier versión
posterior (GPL-3.0-or-later).

**Sin garantía y sin obligación de soporte.** Zapada Studio se ofrece "tal cual", sin ninguna garantía, en la medida en que lo
permita la ley (secciones 15 y 16 de la GPL). Es un proyecto personal: no hay obligación de dar soporte, responder
consultas, arreglar errores ni sacar actualizaciones. Los issues y los pull requests son bienvenidos, pero se atienden
cuando se puede.

## Créditos y licencias de terceros

Zapada Studio se apoya en software, modelos y datos de otras personas. El diálogo **Acerca de Zapada Studio** (botón ⓘ arriba a la
derecha) lista cada componente, motor, modelo, dataset y fuente de datos con su licencia y su enlace, y marca "sin
confirmar" lo que no se pudo verificar. El detalle de cada verificación, con la fuente consultada, está en
[docs/licencias.md](docs/licencias.md).

![El diálogo Acerca de Zapada Studio con la licencia, las donaciones y los créditos](docs/images/acerca-de.png)

Importante si pensás redistribuir Zapada Studio o usarla con fines comerciales: algunos modelos que usa hoy no declaran
licencia (BS-Roformer-SW, el karaoke de frazer y becruily, DrumSep). Desde el 2026-12-03 la letra usa solo modelos de
alineación con licencia libre (el croata sale por versos). Los pesos no vienen en el repositorio: se bajan aparte. Ver
[docs/licencias.md](docs/licencias.md).

## Contacto y soporte

Para reportar un problema, en la app abrí la paleta de comandos (`Ctrl+K`) y elegí "Reportar un problema..." ("Report a problem..." con la interfaz en inglés) (o el botón del
diálogo de atajos, `F1`). También podés abrir un
[issue en GitHub](https://github.com/ramirojoaquin/zapada-studio/issues) o escribir a contacto@zapada.com.ar. Es un
proyecto personal: no hay obligación de dar soporte.

## Donaciones

Si Zapada Studio te sirve y querés apoyar el proyecto, podés hacerlo en
[GitHub Sponsors](https://github.com/sponsors/ramirojoaquin). Las donaciones son voluntarias y no compran soporte:
ayudan a que el proyecto siga.
