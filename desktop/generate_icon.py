"""Generate full-bleed multi-size desktop (.ico) and web icons from assets/mytools.ico."""

from pathlib import Path
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SOURCE_ICO = ROOT / "assets" / "mytools.ico"
OUT_ICO = ROOT / "desktop" / "mytools.ico"
WEB_FAVICON = ROOT / "apps" / "web" / "public" / "favicon.ico"
WEB_ICON_PNG = ROOT / "apps" / "web" / "public" / "icon-256.png"
WEB_LOGO_PNG = ROOT / "apps" / "web" / "public" / "logo.png"


def _load_master_rgba(path: Path) -> Image.Image:
    im = Image.open(path)
    if hasattr(im, "ico") and im.ico:
        largest = max(im.ico.sizes(), key=lambda s: s[0] * s[1])
        rgba = im.ico.getimage(largest).convert("RGBA")
    else:
        rgba = im.convert("RGBA")
    alpha = rgba.getchannel("A")
    bbox = alpha.point(lambda a: 255 if a >= 10 else 0).getbbox()
    return rgba.crop(bbox) if bbox else rgba


def _render_sized(cropped: Image.Image, size: int, fill_ratio: float = 0.97) -> Image.Image:
    cw, ch = cropped.size
    target = max(1, int(round(size * fill_ratio)))
    scale = min(target / cw, target / ch)
    nw = max(1, int(round(cw * scale)))
    nh = max(1, int(round(ch * scale)))

    resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
    if size <= 48:
        # Sharpen RGB channels only so transparent edges remain silky smooth
        r, g, b, a = resized.split()
        rgb = Image.merge("RGB", (r, g, b)).filter(ImageFilter.UnsharpMask(radius=0.7, percent=80, threshold=2))
        resized = Image.merge("RGBA", (*rgb.split(), a))

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(resized, ((size - nw) // 2, (size - nh) // 2), resized)
    return canvas


def main():
    if not SOURCE_ICO.is_file():
        raise FileNotFoundError(f"Master icon tidak ditemukan: {SOURCE_ICO}")

    cropped = _load_master_rgba(SOURCE_ICO)

    desktop_sizes = [16, 24, 32, 48, 64, 128, 256]
    desktop_frames = [_render_sized(cropped, s, fill_ratio=0.97) for s in desktop_sizes]

    OUT_ICO.parent.mkdir(parents=True, exist_ok=True)
    desktop_frames[-1].save(OUT_ICO, format="ICO", append_images=desktop_frames[:-1])
    desktop_frames[-1].save(SOURCE_ICO, format="ICO", append_images=desktop_frames[:-1])

    WEB_FAVICON.parent.mkdir(parents=True, exist_ok=True)
    fav_frames = [_render_sized(cropped, s, fill_ratio=0.97) for s in [16, 24, 32, 48, 64]]
    fav_frames[-1].save(WEB_FAVICON, format="ICO", append_images=fav_frames[:-1])
    desktop_frames[-1].save(WEB_ICON_PNG, format="PNG", optimize=True)
    _render_sized(cropped, 128, fill_ratio=0.96).save(WEB_LOGO_PNG, format="PNG", optimize=True)

    print(f"Generated: {OUT_ICO}")
    print(f"Generated: {SOURCE_ICO}")
    print(f"Generated: {WEB_FAVICON}")
    print(f"Generated: {WEB_ICON_PNG}")
    print(f"Generated: {WEB_LOGO_PNG}")


if __name__ == "__main__":
    main()
