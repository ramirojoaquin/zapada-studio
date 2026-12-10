"""Genera el ícono de la app, los logos de Zapada Studio (todo el texto en curvas) y tokens.css desde tokens.json.

Uso: .venv/bin/python scripts/build-brand.py

Necesita fontTools (ya está en el entorno), Inkscape, rsvg-convert y la fuente Inter Display del sistema
(paquete fonts-inter). Caveat Brush viene en assets/brand/source/fonts/. Ver assets/brand/README.md.
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

REPOSITORY = Path(__file__).resolve().parent.parent
ASSETS = REPOSITORY / "assets"
BRAND = ASSETS / "brand"
CAVEAT_DIRECTORY = BRAND / "source" / "fonts"
CAVEAT = CAVEAT_DIRECTORY / "CaveatBrush-Regular.ttf"

AMBER, SKY, BACKGROUND = "#fa9b1d", "#56b4e9", "#14100d"
TEXT_ON_DARK, TEXT_ON_LIGHT = "#eee8e4", "#1b1715"
# Grilla de 128: las 2 notas naranjas son las rayas del "=" de Caveat Brush; las celestes, píldoras en escalera.
TOP_NOTE, BOTTOM_NOTE = (26, 26, 76, 17), (26, 85, 76, 17)
BLUE_NOTES = [(72, 47, 30, 10), (49, 59, 30, 10), (26, 71, 30, 10)]
MARK_VIEWBOX = (22, 22, 84, 84)
PNG_SIZES = (16, 32, 48, 64, 128, 256, 512)


def split_contours(recording):
    contours, current = [], []
    for operator, arguments in recording.value:
        current.append((operator, arguments))
        if operator in ("closePath", "endPath"):
            contours.append(current)
            current = []
    return contours


def replay(contour, pen):
    for operator, arguments in contour:
        getattr(pen, operator)(*arguments)


def contour_bounds(contour):
    pen = BoundsPen(None)
    replay(contour, pen)
    return pen.bounds


def vertical_center(contour):
    _, y_min, _, y_max = contour_bounds(contour)
    return (y_min + y_max) / 2


def path_into_rect(contours, rect):
    """Lleva contornos en unidades de fuente (y hacia arriba) al rectángulo destino en coordenadas SVG."""
    bounds = [contour_bounds(contour) for contour in contours]
    x_min, y_min = min(b[0] for b in bounds), min(b[1] for b in bounds)
    x_max, y_max = max(b[2] for b in bounds), max(b[3] for b in bounds)
    x, y, width, height = rect
    scale_x, scale_y = width / (x_max - x_min), height / (y_max - y_min)
    svg_pen = SVGPathPen(None)
    pen = TransformPen(svg_pen, (scale_x, 0, 0, -scale_y, x - x_min * scale_x, y + y_max * scale_y))
    for contour in contours:
        replay(contour, pen)
    return svg_pen.getCommands()


def equals_sign_strokes(font):
    recording = RecordingPen()
    font.getGlyphSet()[font.getBestCmap()[ord("=")]].draw(recording)
    contours = split_contours(recording)
    middle = sum(vertical_center(contour) for contour in contours) / len(contours)
    upper = [contour for contour in contours if vertical_center(contour) > middle]
    lower = [contour for contour in contours if vertical_center(contour) <= middle]
    return path_into_rect(upper, TOP_NOTE), path_into_rect(lower, BOTTOM_NOTE)


def build_mark_shapes(font):
    top, bottom = equals_sign_strokes(font)
    notes = "".join(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h / 2}" fill="{SKY}"/>'
                    for x, y, w, h in BLUE_NOTES)
    return f'<path d="{top}" fill="{AMBER}"/><path d="{bottom}" fill="{AMBER}"/>{notes}'


def write_icons(shapes):
    (ASSETS / "zapada.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">'
        f'<circle cx="64" cy="64" r="64" fill="{BACKGROUND}"/>{shapes}</svg>\n')
    x, y, width, height = MARK_VIEWBOX
    (BRAND / "zapada-mark.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {width} {height}" width="{width}" height="{height}">'
        f'{shapes}</svg>\n')


def write_lockup(name, shapes, font, fontconfig_file, with_circle, text_color):
    """Ícono y nombre: "Zapada" en Caveat Brush (lo improvisado) y "Studio" en Inter Display (lo ordenado)."""
    cap_height = font["OS/2"].sCapHeight / font["head"].unitsPerEm * 45
    baseline, mark_size = 60, 56
    mark_top = baseline - cap_height / 2 - mark_size / 2
    if with_circle:
        mark = (f'<g transform="translate(0 {mark_top:.2f}) scale({mark_size / 128})">'
                f'<circle cx="64" cy="64" r="64" fill="{BACKGROUND}"/>{shapes}</g>')
    else:
        scale = mark_size / MARK_VIEWBOX[2]
        mark = (f'<g transform="translate({-MARK_VIEWBOX[0] * scale:.3f} {mark_top - MARK_VIEWBOX[1] * scale:.3f}) '
                f'scale({scale:.5f})">{shapes}</g>')
    text = (f'<text x="{mark_size + 16}" y="{baseline}" fill="{text_color}">'
            '<tspan font-family="Caveat Brush" font-size="45">Zapada</tspan>'
            '<tspan font-family="Inter Display" font-weight="400" font-size="28" dx="9">Studio</tspan></text>')
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "lockup.svg"
        source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="120" viewBox="0 0 400 120">'
                          f'{mark}{text}</svg>')
        subprocess.run(["inkscape", str(source), "--export-text-to-path", "--export-plain-svg", "--export-area-drawing",
                        "--export-margin=0", f"--export-filename={BRAND / name}"],
                       check=True, env=dict(os.environ, FONTCONFIG_FILE=str(fontconfig_file)),
                       stdout=subprocess.DEVNULL)


def write_pngs():
    (BRAND / "png").mkdir(exist_ok=True)
    for size in PNG_SIZES:
        subprocess.run(["rsvg-convert", "-w", str(size), str(ASSETS / "zapada.svg"),
                        "-o", str(BRAND / "png" / f"zapada-icon-{size}.png")], check=True)


def flatten_tokens(group, path=(), inherited_type=None):
    """Recorre el árbol de tokens y devuelve {ruta: (tipo, valor)} sin las claves $ de metadatos."""
    tokens = {}
    token_type = group.get("$type", inherited_type)
    for key, child in group.items():
        if key.startswith("$"):
            continue
        if "$value" in child:
            tokens[(*path, key)] = (child.get("$type", token_type), child["$value"])
        else:
            tokens.update(flatten_tokens(child, (*path, key), token_type))
    return tokens


def css_value(token_type, value):
    if token_type == "fontFamily":
        return ", ".join(f'"{name}"' if " " in name else name for name in value)
    if token_type == "cubicBezier":
        return f"cubic-bezier({', '.join(str(number) for number in value)})"
    if token_type == "shadow":
        return f"{value['offsetX']} {value['offsetY']} {value['blur']} {value['spread']} {value['color']}"
    return str(value)


def css_variable(path):
    return "--zs-" + "-".join(path)


def render_tokens_css(tokens_tree):
    """tokens.css: los tokens de base en :root, el tema oscuro por defecto y el claro con data-theme="light"."""
    tokens = flatten_tokens(tokens_tree)

    def resolve(value):
        if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
            return f"var({css_variable(tuple(value[1:-1].split('.')))})"
        return value

    def theme_lines(theme):
        return [f"  --zs-{path[2]}: {resolve(value)};" for path, (_, value) in tokens.items()
                if path[:2] == ("semantic", theme)]

    base = [f"  {css_variable(path)}: {css_value(token_type, value)};"
            for path, (token_type, value) in tokens.items() if path[0] != "semantic"]
    return "\n".join([
        "/* Generado por scripts/build-brand.py desde tokens.json: no editar a mano. */",
        ":root {", *base, "}", "",
        ":root, [data-theme=\"dark\"] {", "  color-scheme: dark;", *theme_lines("dark"), "}", "",
        "[data-theme=\"light\"] {", "  color-scheme: light;", *theme_lines("light"), "}", "",
    ])


def write_tokens_css():
    tokens_tree = json.loads((BRAND / "tokens" / "tokens.json").read_text())
    (BRAND / "tokens" / "tokens.css").write_text(render_tokens_css(tokens_tree))


def main():
    write_tokens_css()
    font = TTFont(CAVEAT)
    shapes = build_mark_shapes(font)
    write_icons(shapes)
    with tempfile.TemporaryDirectory() as directory:
        # Inkscape encuentra Caveat Brush sin instalarla: fontconfig del sistema más la carpeta del repo.
        fontconfig_file = Path(directory) / "fonts.conf"
        fontconfig_file.write_text('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
                                   '<include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
                                   f'<dir>{CAVEAT_DIRECTORY}</dir></fontconfig>')
        write_lockup("zapada-studio-dark.svg", shapes, font, fontconfig_file, with_circle=False,
                     text_color=TEXT_ON_DARK)
        write_lockup("zapada-studio-light.svg", shapes, font, fontconfig_file, with_circle=True,
                     text_color=TEXT_ON_LIGHT)
    write_pngs()
    print("Generados: assets/zapada.svg, assets/brand/*.svg, assets/brand/png/ y assets/brand/tokens/tokens.css")


if __name__ == "__main__":
    main()
