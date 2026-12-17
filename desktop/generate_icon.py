"""Generate the MyTools desktop (.ico) and web favicon matching the brand mark."""

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_ICO = ROOT / "desktop" / "mytools.ico"
WEB_FAVICON = ROOT / "apps" / "web" / "public" / "favicon.ico"
WEB_ICON_PNG = ROOT / "apps" / "web" / "public" / "icon-256.png"


def draw_mytools_icon(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()

    # Rounded square mask + diagonal teal gradient (#15aa9b -> #087b72)
    margin = int(size * 0.06)
    radius = int(size * 0.24)
    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        [margin, margin, size - margin - 1, size - margin - 1],
        radius=radius,
        fill=255,
    )

    c1 = (21, 170, 155)
    c2 = (8, 123, 114)
    span = max(1, (size - 2 * margin) * 2)
    for y in range(margin, size - margin):
        for x in range(margin, size - margin):
            t = min(1.0, max(0.0, ((x - margin) + (y - margin)) / span))
            r = int(c1[0] + (c2[0] - c1[0]) * t)
            g = int(c1[1] + (c2[1] - c1[1]) * t)
            b = int(c1[2] + (c2[2] - c1[2]) * t)
            px[x, y] = (r, g, b, 255)

    img.putalpha(mask)

    # Subtle inner highlight border
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [margin + 2, margin + 2, size - margin - 3, size - margin - 3],
        radius=max(1, radius - 2),
        outline=(255, 255, 255, 45),
        width=max(2, size // 128),
    )

    # Stylized white scissors mark (matching Lucide Scissors in brand-mark)
    s = size / 24.0
    stroke = max(4, int(round(2.15 * s)))
    white = (255, 255, 255, 255)

    # Two handle rings on left
    def ring(cx: float, cy: float, r: float):
        bbox = [
            int(round((cx - r) * s)),
            int(round((cy - r) * s)),
            int(round((cx + r) * s)),
            int(round((cy + r) * s)),
        ]
        draw.ellipse(bbox, outline=white, width=stroke)

    ring(7.2, 7.2, 2.7)
    ring(7.2, 16.8, 2.7)

    # Crossing blades
    def line(x1: float, y1: float, x2: float, y2: float):
        p1 = (int(round(x1 * s)), int(round(y1 * s)))
        p2 = (int(round(x2 * s)), int(round(y2 * s)))
        draw.line([p1, p2], fill=white, width=stroke)
        cap_r = stroke // 2
        for px_c, py_c in (p1, p2):
            draw.ellipse([px_c - cap_r, py_c - cap_r, px_c + cap_r, py_c + cap_r], fill=white)

    line(9.3, 9.1, 18.8, 17.6)
    line(9.3, 14.9, 18.8, 6.4)

    return img


def main():
    icon_512 = draw_mytools_icon(512)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

    OUT_ICO.parent.mkdir(parents=True, exist_ok=True)
    icon_512.save(OUT_ICO, format="ICO", sizes=sizes)

    WEB_FAVICON.parent.mkdir(parents=True, exist_ok=True)
    icon_512.save(WEB_FAVICON, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    icon_512.resize((256, 256), Image.Resampling.LANCZOS).save(WEB_ICON_PNG, format="PNG")
    print(f"Generated: {OUT_ICO}")
    print(f"Generated: {WEB_FAVICON}")
    print(f"Generated: {WEB_ICON_PNG}")


if __name__ == "__main__":
    main()
