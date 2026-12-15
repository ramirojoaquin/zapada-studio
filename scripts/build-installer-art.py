"""Draws the images of the installers from the brand files (assets/brand): the Windows installer banner and dialog
bitmaps (packaging/windows) and the background of the macOS disk image window (packaging/macos).

  .venv/bin/python scripts/build-installer-art.py [--preview <folder>]

Needs Pillow and rsvg-convert (librsvg). The generated files are committed; tests/test_installer_art.py checks their
sizes. WixUI draws its text over these bitmaps, so the areas under the text stay plain and light: the banner keeps the
logo at the right and the dialog bitmap keeps the left 164 px (of 493) for the brand panel. `--preview` also writes
PNG mocks of the Windows installer pages with the text where WixUI puts it, to check the contrast.
"""
from __future__ import annotations

import argparse
import io
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
BRAND_DIR = REPOSITORY_DIR / "assets" / "brand"
WINDOWS_DIR = REPOSITORY_DIR / "packaging" / "windows"
MACOS_DIR = REPOSITORY_DIR / "packaging" / "macos"

# Sizes WixUI expects (WixUIBannerBmp and WixUIDialogBmp) and the window of create-dmg (scripts/build-macos.sh).
BANNER_SIZE = (493, 58)
DIALOG_SIZE = (493, 312)
DMG_SIZE = (600, 380)
DMG_APP_POSITION = (150, 190)
DMG_APPLICATIONS_POSITION = (450, 190)
DIALOG_PANEL_WIDTH = 164

# Brand tokens (assets/brand/tokens/tokens.json).
BACKGROUND = (20, 16, 13)
SURFACE = (33, 29, 26)
PAPER = (254, 249, 245)
AMBER = (250, 155, 29)
AMBER_TINT = (255, 239, 224)
SKY = (86, 180, 233)
TEXT_ON_DARK = (238, 232, 228)


def render_svg(name: str, width: int) -> Image.Image:
    command = ["rsvg-convert", "-w", str(width), str(BRAND_DIR / name)]
    png = subprocess.run(command, check=True, capture_output=True).stdout
    return Image.open(io.BytesIO(png)).convert("RGBA")


def paste_centered(canvas: Image.Image, image: Image.Image, center_x: int, top: int) -> None:
    canvas.alpha_composite(image, (center_x - image.width // 2, top))


def horizontal_gradient(size: tuple[int, int], left: tuple[int, ...], right: tuple[int, ...]) -> Image.Image:
    width = size[0]
    row = Image.new("RGB", (width, 1))
    for x in range(width):
        fraction = x / max(width - 1, 1)
        row.putpixel((x, 0), tuple(round(a + (b - a) * fraction) for a, b in zip(left, right, strict=True)))
    return row.resize(size)


def draw_banner() -> Image.Image:
    """The strip over the inner pages: black title text at the left, the logo at the right."""
    width, height = BANNER_SIZE
    banner = Image.new("RGBA", BANNER_SIZE, (*PAPER, 255))
    tint_width = 190
    banner.paste(horizontal_gradient((tint_width, height), PAPER, AMBER_TINT), (width - tint_width, 0))
    icon = Image.open(BRAND_DIR / "png" / "zapada-icon-128.png").convert("RGBA").resize((44, 44), Image.LANCZOS)
    banner.alpha_composite(icon, (width - 44 - 10, (height - 44) // 2))
    return banner


def draw_dialog() -> Image.Image:
    """The welcome and finish pages: a dark brand panel at the left, plain paper where WixUI writes its text."""
    dialog = Image.new("RGBA", DIALOG_SIZE, (*PAPER, 255))
    panel = Image.new("RGBA", (DIALOG_PANEL_WIDTH, DIALOG_SIZE[1]), (*BACKGROUND, 255))
    shade = Image.linear_gradient("L").rotate(90).resize(panel.size)
    panel.paste(Image.new("RGBA", panel.size, (*SURFACE, 255)), (0, 0), shade.point(lambda value: value * 0.55))
    dialog.alpha_composite(panel, (0, 0))
    draw = ImageDraw.Draw(dialog)
    draw.rectangle((DIALOG_PANEL_WIDTH, 0, DIALOG_PANEL_WIDTH + 2, DIALOG_SIZE[1]), fill=AMBER)
    center = DIALOG_PANEL_WIDTH // 2
    paste_centered(dialog, render_svg("zapada-mark.svg", 96), center, 46)
    paste_centered(dialog, render_svg("zapada-studio-dark.svg", 140), center, 168)
    return dialog


def load_label_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Inter when the machine has it (the brand typeface), Pillow's own font otherwise."""
    try:
        return ImageFont.truetype("/usr/share/fonts/opentype/inter/Inter-Medium.otf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def draw_dmg_background(scale: int) -> Image.Image:
    """The disk image window, light so that Finder's black icon labels read in light mode: the app at the left,
    Applications at the right, a sky blue arrow between them and the instruction under it."""
    width, height = DMG_SIZE[0] * scale, DMG_SIZE[1] * scale
    background = Image.new("RGBA", (width, height), (*PAPER, 255))
    background.paste(horizontal_gradient((width, height), PAPER, AMBER_TINT), (0, 0))
    draw = ImageDraw.Draw(background)
    draw.rectangle((0, 0, width, 5 * scale), fill=AMBER)
    logo = render_svg("zapada-studio-light.svg", 190 * scale)
    paste_centered(background, logo, width // 2, 34 * scale)
    y = DMG_APP_POSITION[1] * scale
    start_x = (DMG_APP_POSITION[0] + 78) * scale
    end_x = (DMG_APPLICATIONS_POSITION[0] - 78) * scale
    thickness = 7 * scale
    draw.rounded_rectangle((start_x, y - thickness // 2, end_x - 16 * scale, y + thickness // 2),
                           radius=thickness // 2, fill=SKY)
    draw.polygon([(end_x - 24 * scale, y - 16 * scale), (end_x, y), (end_x - 24 * scale, y + 16 * scale)], fill=SKY)
    label = "Drag Zapada Studio to Applications"
    font = load_label_font(13 * scale)
    label_width = draw.textlength(label, font=font)
    draw.text(((width - label_width) / 2, y + 26 * scale), label, font=font, fill=(90, 80, 72))
    return background


def save_bitmap(image: Image.Image, path: Path) -> None:
    image.convert("RGB").save(path, format="BMP")


def mock_windows_pages(banner: Image.Image, dialog: Image.Image, folder: Path) -> None:
    """The pages as WixUI composes them (370 x 270 dialog units are 493 x 360 pixels), with the black text in place."""
    font = ImageFont.load_default(size=13)
    title_font = ImageFont.load_default(size=19)
    welcome = Image.new("RGB", (493, 360), (240, 240, 240))
    welcome.paste(dialog.convert("RGB"), (0, 0))
    draw = ImageDraw.Draw(welcome)
    draw.text((180, 27), "Install Zapada Studio", fill=(0, 0, 0), font=title_font)
    text = ("Zapada Studio installs for your user, without\nadministrator rights, in the default folders.\n"
            "Choose Advanced to pick the install folder,\nwhere your projects go and where temporary\nfiles go.")
    draw.text((180, 107), text, fill=(0, 0, 0), font=font, spacing=4)
    for label, x in (("Advanced", 27), ("Install", 315), ("Cancel", 400)):
        draw.rectangle((x, 324, x + 75, 346), outline=(120, 120, 120), fill=(225, 225, 225))
        draw.text((x + 12, 329), label, fill=(0, 0, 0), font=font)
    welcome.save(folder / "mock-welcome-page.png")
    inner = Image.new("RGB", (493, 360), (240, 240, 240))
    inner.paste(banner.convert("RGB"), (0, 0))
    draw = ImageDraw.Draw(inner)
    draw.text((20, 8), "Advanced", fill=(0, 0, 0), font=title_font)
    draw.text((20, 33), "Choose where things go", fill=(0, 0, 0), font=font)
    draw.line((0, 58, 493, 58), fill=(160, 160, 160))
    for index, label in enumerate(("Install folder", "Projects folder", "Temporary files folder")):
        top = 80 + index * 62
        draw.text((27, top), label, fill=(0, 0, 0), font=font)
        draw.rectangle((27, top + 20, 373, top + 38), outline=(120, 120, 120), fill=(255, 255, 255))
        draw.rectangle((381, top + 18, 466, top + 40), outline=(120, 120, 120), fill=(225, 225, 225))
        draw.text((398, top + 22), "Browse...", fill=(0, 0, 0), font=font)
    inner.save(folder / "mock-inner-page.png")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preview", type=Path, help="folder where the PNG previews and mocks are written")
    arguments = parser.parse_args()
    banner, dialog = draw_banner(), draw_dialog()
    save_bitmap(banner, WINDOWS_DIR / "WixUIBannerBmp.bmp")
    save_bitmap(dialog, WINDOWS_DIR / "WixUIDialogBmp.bmp")
    draw_dmg_background(1).convert("RGB").save(MACOS_DIR / "dmg-background.png", optimize=True)
    draw_dmg_background(2).convert("RGB").save(MACOS_DIR / "dmg-background@2x.png", optimize=True)
    if arguments.preview:
        arguments.preview.mkdir(parents=True, exist_ok=True)
        for name, image in (("banner", banner), ("dialog", dialog)):
            image.convert("RGB").save(arguments.preview / f"{name}.png")
        mock_windows_pages(banner, dialog, arguments.preview)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
