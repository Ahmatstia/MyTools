"""Generate razor-sharp, full-bleed multi-size desktop (.ico) and web icons from assets/mytools-hd.png."""

import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SOURCE_HD = ROOT / "assets" / "mytools-hd.png"
SOURCE_ICO = ROOT / "assets" / "mytools.ico"
OUT_ICO = ROOT / "desktop" / "mytools.ico"
WEB_FAVICON = ROOT / "apps" / "web" / "public" / "favicon.ico"
WEB_ICON_32 = ROOT / "apps" / "web" / "public" / "icon-32.png"
WEB_ICON_48 = ROOT / "apps" / "web" / "public" / "icon-48.png"
WEB_ICON_PNG = ROOT / "apps" / "web" / "public" / "icon-256.png"
WEB_LOGO_PNG = ROOT / "apps" / "web" / "public" / "logo.png"


def _load_master_rgba() -> Image.Image:
    if SOURCE_HD.is_file():
        rgba = Image.open(SOURCE_HD).convert("RGBA")
    elif SOURCE_ICO.is_file():
        im = Image.open(SOURCE_ICO)
        if hasattr(im, "ico") and im.ico:
            largest = max(im.ico.sizes(), key=lambda s: s[0] * s[1])
            rgba = im.ico.getimage(largest).convert("RGBA")
        else:
            rgba = im.convert("RGBA")
    else:
        raise FileNotFoundError(f"Master logo tidak ditemukan: {SOURCE_HD} / {SOURCE_ICO}")
    bbox = rgba.getchannel("A").point(lambda a: 255 if a >= 10 else 0).getbbox()
    return rgba.crop(bbox) if bbox else rgba


def _premul_resize(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Premultiplied-alpha float Lanczos downsampling for zero edge fringing."""
    arr = np.asarray(img, dtype=np.float32)
    alpha = arr[:, :, 3:4] / 255.0
    premul = np.concatenate([arr[:, :, :3] * alpha, arr[:, :, 3:4]], axis=-1)
    channels = []
    for c in range(4):
        resized_ch = Image.fromarray(premul[:, :, c]).resize((target_w, target_h), Image.Resampling.LANCZOS)
        channels.append(np.asarray(resized_ch, dtype=np.float32))
    out_a = np.clip(channels[3], 0.0, 255.0)
    a_norm = out_a / 255.0
    safe = np.where(a_norm > 0.01, a_norm, 1.0)
    out_rgb = [np.where(a_norm > 0.01, np.clip(channels[c] / safe, 0.0, 255.0), 0.0) for c in range(3)]
    return Image.fromarray(np.stack([*out_rgb, out_a], axis=-1).astype(np.uint8))


def _render_sized(cropped: Image.Image, size: int, fill_ratio: float = 0.97) -> Image.Image:
    cw, ch = cropped.size
    target = max(1, int(round(size * fill_ratio)))
    scale = min(target / cw, target / ch)
    nw = max(1, int(round(cw * scale)))
    nh = max(1, int(round(ch * scale)))
    resized = _premul_resize(cropped, nw, nh)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(resized, ((size - nw) // 2, (size - nh) // 2), resized)
    return canvas


def _encode_32bit_dib(frame: Image.Image) -> bytes:
    """Encode an RGBA image as a lossless 32-bit BGRA Windows ICO DIB (compatible with Win32, Explorer, and .NET 4.x)."""
    w, h = frame.size
    rgba = np.asarray(frame.convert("RGBA"), dtype=np.uint8)
    # Bottom-up BGRA pixel array
    flipped = rgba[::-1, :, :]
    bgra = flipped[:, :, [2, 1, 0, 3]].tobytes()
    # 1-bit AND mask (rows padded to 4-byte boundary); 1 = transparent (alpha == 0)
    mask_stride = ((w + 31) // 32) * 4
    and_mask = bytearray(mask_stride * h)
    alpha_flipped = flipped[:, :, 3]
    for y in range(h):
        row_off = y * mask_stride
        for x in range(w):
            if alpha_flipped[y, x] == 0:
                and_mask[row_off + (x >> 3)] |= 0x80 >> (x & 7)
    # BITMAPINFOHEADER (40 bytes): height is 2*h (XOR + AND masks)
    bih = struct.pack("<IIIHHIIIIII", 40, w, h * 2, 1, 32, 0, len(bgra) + len(and_mask), 0, 0, 0, 0)
    return bih + bgra + bytes(and_mask)


def _write_lossless_png_ico(dest: Path, frames: list[Image.Image]) -> None:
    """Write a lossless Windows 11 HD ICO: 32-bit BGRA DIB for <256px (100% .NET/Win32 compatible) + PNG for 256px."""
    payloads: list[tuple[int, int, bytes]] = []
    for frame in frames:
        if frame.width >= 256 or frame.height >= 256:
            buf = io.BytesIO()
            frame.save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
        else:
            data = _encode_32bit_dib(frame)
        payloads.append((frame.width, frame.height, data))

    header = struct.pack("<HHH", 0, 1, len(payloads))
    entries = bytearray()
    offset = 6 + 16 * len(payloads)
    for w, h, data in payloads:
        bw = 0 if w >= 256 else w
        bh = 0 if h >= 256 else h
        entries.extend(struct.pack("<BBBBHHII", bw, bh, 0, 0, 1, 32, len(data), offset))
        offset += len(data)

    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as handle:
        handle.write(header)
        handle.write(entries)
        for _w, _h, data in payloads:
            handle.write(data)


def main():
    cropped = _load_master_rgba()
    desktop_sizes = [16, 24, 32, 48, 64, 128, 256]
    desktop_frames = [_render_sized(cropped, s, fill_ratio=0.97) for s in desktop_sizes]

    _write_lossless_png_ico(OUT_ICO, desktop_frames)
    _write_lossless_png_ico(SOURCE_ICO, desktop_frames)

    WEB_FAVICON.parent.mkdir(parents=True, exist_ok=True)
    # Place 48px and 32px first so legacy/Chrome ICO parsers never pick 16px for taskbar icons
    fav_frames = [_render_sized(cropped, s, fill_ratio=0.97) for s in [48, 32, 64, 24, 16]]
    _write_lossless_png_ico(WEB_FAVICON, fav_frames)
    _render_sized(cropped, 32, fill_ratio=0.97).save(WEB_ICON_32, format="PNG", optimize=True)
    _render_sized(cropped, 48, fill_ratio=0.97).save(WEB_ICON_48, format="PNG", optimize=True)
    desktop_frames[-1].save(WEB_ICON_PNG, format="PNG", optimize=True)
    _render_sized(cropped, 128, fill_ratio=0.96).save(WEB_LOGO_PNG, format="PNG", optimize=True)

    print(f"Generated lossless HD ICO: {OUT_ICO} ({OUT_ICO.stat().st_size} bytes)")
    print(f"Generated lossless HD ICO: {SOURCE_ICO} ({SOURCE_ICO.stat().st_size} bytes)")
    print(f"Generated lossless favicon: {WEB_FAVICON}")
    print(f"Generated HD PNGs: {WEB_ICON_PNG}, {WEB_LOGO_PNG}")


if __name__ == "__main__":
    main()
