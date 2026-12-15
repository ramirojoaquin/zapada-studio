"""Generates the app icon, the Zapada Studio logos (all text as outlines) and tokens.css from tokens.json.

Usage: uv run python scripts/build-brand.py

Needs fontTools (already in the environment), Inkscape, rsvg-convert and the Inter Display font on the system
(package fonts-inter). Caveat Brush ships in assets/brand/source/fonts/. See assets/brand/README.md.
"""
import json
import os
import struct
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
# 128 grid: the 2 orange notes are the bars of the "=" of Caveat Brush; the light blue ones, pills in a staircase.
TOP_NOTE, BOTTOM_NOTE = (26, 26, 76, 17), (26, 85, 76, 17)
BLUE_NOTES = [(72, 47, 30, 10), (49, 59, 30, 10), (26, 71, 30, 10)]
MARK_VIEWBOX = (22, 22, 84, 84)
PNG_SIZES = (16, 32, 48, 64, 128, 256, 512)
# The video watermark: wide enough for the export to scale it down to any size it uses.
WATERMARK_WIDTH = 640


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
    """Maps outlines in font units (y up) to the destination rectangle in SVG coordinates."""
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
    """Icon and name: "Zapada" in Caveat Brush (the improvised) and "Studio" in Inter Display (the orderly)."""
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


def write_watermark():
    """The mark of the exported videos: the light-text logo with a soft dark shadow, so it reads over any image. The
    export lays it semi-transparent in a corner (zapada.app.export.video_export)."""
    lockup = (BRAND / "zapada-studio-dark.svg").read_text(encoding="utf-8")
    lockup = lockup[lockup.index("<svg"):]
    width, height = (float(lockup.split(f'{name}="', 1)[1].split('"', 1)[0]) for name in ("width", "height"))
    margin = 8
    outer_width, outer_height = width + 2 * margin, height + 2 * margin
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "watermark.svg"
        source.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{outer_width:.2f}" height="{outer_height:.2f}"'
            f' viewBox="{-margin} {-margin} {outer_width:.2f} {outer_height:.2f}">'
            '<filter id="shadow" x="-10%" y="-30%" width="120%" height="160%"><feDropShadow dx="0" dy="1.5"'
            ' stdDeviation="2.5" flood-color="#000000" flood-opacity="0.75"/></filter>'
            f'<g filter="url(#shadow)">{lockup}</g></svg>', encoding="utf-8")
        subprocess.run(["rsvg-convert", "-w", str(WATERMARK_WIDTH), str(source),
                        "-o", str(BRAND / "png" / "zapada-studio-watermark.png")], check=True)


def write_windows_icon():
    """Packs the PNGs of up to 256 px into zapada.ico (PNG-compressed entries, which Windows Vista and newer read)."""
    sizes = [size for size in PNG_SIZES if size <= 256]
    images = [(BRAND / "png" / f"zapada-icon-{size}.png").read_bytes() for size in sizes]
    offset = 6 + 16 * len(sizes)
    header, entries = struct.pack("<HHH", 0, 1, len(sizes)), b""
    for size, image in zip(sizes, images, strict=True):
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    (BRAND / "zapada.ico").write_bytes(header + entries + b"".join(images))


def flatten_tokens(group, path=(), inherited_type=None):
    """Walks the token tree and returns {path: (type, value)} without the $ metadata keys."""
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
    """tokens.css: the base tokens in :root, the dark theme by default and the light one with data-theme="light"."""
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
        "/* Generated by scripts/build-brand.py from tokens.json: do not edit by hand. */",
        ":root {", *base, "}", "",
        ":root, [data-theme=\"dark\"] {", "  color-scheme: dark;", *theme_lines("dark"), "}", "",
        "[data-theme=\"light\"] {", "  color-scheme: light;", *theme_lines("light"), "}", "",
    ])


def write_tokens_css():
    tokens_tree = json.loads((BRAND / "tokens" / "tokens.json").read_text(encoding="utf-8"))
    (BRAND / "tokens" / "tokens.css").write_text(render_tokens_css(tokens_tree), encoding="utf-8")


def main():
    write_tokens_css()
    font = TTFont(CAVEAT)
    shapes = build_mark_shapes(font)
    write_icons(shapes)
    with tempfile.TemporaryDirectory() as directory:
        # Inkscape finds Caveat Brush without installing it: the system fontconfig plus the repo folder.
        fontconfig_file = Path(directory) / "fonts.conf"
        fontconfig_file.write_text('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
                                   '<include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
                                   f'<dir>{CAVEAT_DIRECTORY}</dir></fontconfig>')
        write_lockup("zapada-studio-dark.svg", shapes, font, fontconfig_file, with_circle=False,
                     text_color=TEXT_ON_DARK)
        write_lockup("zapada-studio-light.svg", shapes, font, fontconfig_file, with_circle=True,
                     text_color=TEXT_ON_LIGHT)
    write_pngs()
    write_watermark()
    write_windows_icon()
    print("Generated: assets/zapada.svg, assets/brand/*.svg, assets/brand/png/ (icons and video watermark) and "
          "assets/brand/tokens/tokens.css")


if __name__ == "__main__":
    main()
