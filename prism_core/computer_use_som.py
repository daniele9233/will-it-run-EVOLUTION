"""Pure-Python PNG Codec & Set-of-Mark (SoM) Overlay Renderer (Zero PIL / Zero GPU VRAM).

Decodes standard 8-bit RGB/RGBA/Grayscale PNG screenshots, draws crisp high-contrast
bounding boxes and 5x7 bitmap badge labels (`[e1]`, `[d3]`, etc.) color-coded by risk,
crops Approval Gate previews around a target control, and encodes valid PNG output
using only Python's standard library (`zlib`, `struct`, `base64`).
"""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Any

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Compact 5x7 uppercase/digit bitmap font for legible Set-of-Mark badges
_FONT_5X7: dict[str, tuple[str, ...]] = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "M": ("10001", "11011", "10101", "10001", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "W": ("10001", "10001", "10001", "10001", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}

RISK_COLORS: dict[str, tuple[int, int, int, int]] = {
    "low": (118, 224, 128, 255),      # green
    "medium": (235, 178, 72, 255),    # amber
    "high": (238, 92, 108, 255),      # crimson red
    "focus": (96, 208, 245, 255),     # bright cyan
}


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_rgba(data: bytes) -> tuple[int, int, bytearray]:
    """Decode an 8-bit non-interlaced PNG (Gray/RGB/RGBA/Palette) into (width, height, RGBA bytearray)."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("Dati PNG non validi (firma mancante).")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat_chunks: list[bytes] = []
    palette: bytes = b""
    trns: bytes = b""

    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            break
        chunk = data[chunk_start:chunk_end]
        pos = chunk_end + 4
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat_chunks.append(chunk)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0:
        raise ValueError("Dimensioni PNG non valide.")
    if bit_depth != 8 or interlace != 0:
        raise ValueError(f"Formato PNG non supportato (bit_depth={bit_depth}, interlace={interlace}).")

    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in bpp_map:
        raise ValueError(f"Color type PNG non supportato: {color_type}")
    bpp = bpp_map[color_type]
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat_chunks))

    recon = bytearray(height * stride)
    in_pos = 0
    for y in range(height):
        if in_pos >= len(raw):
            break
        filt = raw[in_pos]
        in_pos += 1
        row_start = y * stride
        prev_start = (y - 1) * stride
        for i in range(stride):
            x = raw[in_pos + i]
            a = recon[row_start + i - bpp] if i >= bpp else 0
            b = recon[prev_start + i] if y > 0 else 0
            c = recon[prev_start + i - bpp] if (y > 0 and i >= bpp) else 0
            if filt == 0:
                val = x
            elif filt == 1:
                val = (x + a) & 0xFF
            elif filt == 2:
                val = (x + b) & 0xFF
            elif filt == 3:
                val = (x + ((a + b) >> 1)) & 0xFF
            elif filt == 4:
                val = (x + _paeth(a, b, c)) & 0xFF
            else:
                raise ValueError(f"Filtro PNG sconosciuto: {filt}")
            recon[row_start + i] = val
        in_pos += stride

    if color_type == 6:
        return width, height, recon

    rgba = bytearray(width * height * 4)
    if color_type == 2:  # RGB
        out_i = 0
        for i in range(0, len(recon), 3):
            rgba[out_i] = recon[i]
            rgba[out_i + 1] = recon[i + 1]
            rgba[out_i + 2] = recon[i + 2]
            rgba[out_i + 3] = 255
            out_i += 4
    elif color_type == 0:  # Grayscale
        out_i = 0
        for g in recon:
            rgba[out_i] = g
            rgba[out_i + 1] = g
            rgba[out_i + 2] = g
            rgba[out_i + 3] = 255
            out_i += 4
    elif color_type == 4:  # Gray + Alpha
        out_i = 0
        for i in range(0, len(recon), 2):
            g = recon[i]
            rgba[out_i] = g
            rgba[out_i + 1] = g
            rgba[out_i + 2] = g
            rgba[out_i + 3] = recon[i + 1]
            out_i += 4
    elif color_type == 3:  # Indexed palette
        out_i = 0
        for idx in recon:
            pi = idx * 3
            rgba[out_i] = palette[pi] if pi + 2 < len(palette) else 0
            rgba[out_i + 1] = palette[pi + 1] if pi + 2 < len(palette) else 0
            rgba[out_i + 2] = palette[pi + 2] if pi + 2 < len(palette) else 0
            rgba[out_i + 3] = trns[idx] if idx < len(trns) else 255
            out_i += 4

    return width, height, rgba


def encode_png_rgba(width: int, height: int, rgba: bytes | bytearray) -> bytes:
    """Encode an RGBA pixel buffer into a valid 8-bit PNG byte stream."""
    if len(rgba) != width * height * 4:
        raise ValueError("Dimensione buffer RGBA non coerente con width/height.")

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    stride = width * 4
    raw = bytearray((stride + 1) * height)
    mv = memoryview(rgba)
    for y in range(height):
        dst = y * (stride + 1)
        raw[dst] = 0  # Filter None
        raw[dst + 1 : dst + 1 + stride] = mv[y * stride : (y + 1) * stride]
    compressed = zlib.compress(bytes(raw), level=6)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")


def encode_bgra_to_png(width: int, height: int, bgra: bytes | bytearray, *, top_down: bool = True) -> bytes:
    """Convert Win32 32-bit BGRA DIB pixels directly into an RGBA PNG byte stream."""
    rgba = bytearray(width * height * 4)
    stride = width * 4
    for y in range(height):
        src_y = y if top_down else (height - 1 - y)
        s_off = src_y * stride
        d_off = y * stride
        for x in range(0, stride, 4):
            rgba[d_off + x] = bgra[s_off + x + 2]      # R
            rgba[d_off + x + 1] = bgra[s_off + x + 1]  # G
            rgba[d_off + x + 2] = bgra[s_off + x]      # B
            rgba[d_off + x + 3] = 255                  # A
    return encode_png_rgba(width, height, rgba)


def generate_blank_png(width: int, height: int, bg: tuple[int, int, int, int] = (18, 22, 26, 255)) -> bytes:
    """Create a solid-color PNG (useful for tests and synthetic grounding canvases)."""
    row = bytes(bg) * width
    return encode_png_rgba(width, height, row * height)


def _blend_pixel(buf: bytearray, width: int, height: int, x: int, y: int, color: tuple[int, int, int, int]) -> None:
    if x < 0 or y < 0 or x >= width or y >= height:
        return
    idx = (y * width + x) * 4
    a = color[3]
    if a >= 255:
        buf[idx] = color[0]
        buf[idx + 1] = color[1]
        buf[idx + 2] = color[2]
        buf[idx + 3] = 255
        return
    if a <= 0:
        return
    inv = 255 - a
    buf[idx] = (color[0] * a + buf[idx] * inv) // 255
    buf[idx + 1] = (color[1] * a + buf[idx + 1] * inv) // 255
    buf[idx + 2] = (color[2] * a + buf[idx + 2] * inv) // 255
    buf[idx + 3] = 255


def _fill_rect(
    buf: bytearray,
    width: int,
    height: int,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color: tuple[int, int, int, int],
) -> None:
    cx1 = max(0, min(width, x1))
    cy1 = max(0, min(height, y1))
    cx2 = max(0, min(width, x2))
    cy2 = max(0, min(height, y2))
    if cx2 <= cx1 or cy2 <= cy1:
        return
    if color[3] >= 255:
        row = bytes(color) * (cx2 - cx1)
        row_len = len(row)
        for y in range(cy1, cy2):
            off = (y * width + cx1) * 4
            buf[off : off + row_len] = row
        return
    for y in range(cy1, cy2):
        for x in range(cx1, cx2):
            _blend_pixel(buf, width, height, x, y, color)


def _stroke_rect(
    buf: bytearray,
    width: int,
    height: int,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color: tuple[int, int, int, int],
    thickness: int = 2,
) -> None:
    t = max(1, thickness)
    _fill_rect(buf, width, height, x1, y1, x2, y1 + t, color)
    _fill_rect(buf, width, height, x1, y2 - t, x2, y2, color)
    _fill_rect(buf, width, height, x1, y1, x1 + t, y2, color)
    _fill_rect(buf, width, height, x2 - t, y1, x2, y2, color)


def _draw_text(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    text: str,
    color: tuple[int, int, int, int],
    scale: int = 1,
) -> None:
    cx = x
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    _fill_rect(
                        buf,
                        width,
                        height,
                        cx + gx * scale,
                        y + gy * scale,
                        cx + (gx + 1) * scale,
                        y + (gy + 1) * scale,
                        color,
                    )
        cx += 6 * scale


def render_som_overlay(
    png_bytes: bytes,
    elements: list[dict[str, Any]],
    *,
    highlight_ref: str | None = None,
    max_marks: int = 60,
) -> bytes:
    """Render Set-of-Mark (SoM) bounding boxes and numbered badges onto a PNG screenshot."""
    width, height, rgba = decode_png_rgba(png_bytes)
    drawn = 0
    for item in elements:
        if drawn >= max_marks:
            break
        bbox = item.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        x1, y1, x2, y2 = [int(round(float(v))) for v in bbox]
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        ref = str(item.get("ref") or f"e{drawn + 1}")
        risk = str(item.get("risk") or "low").lower()
        is_hl = bool(highlight_ref and ref == highlight_ref)
        color = RISK_COLORS["focus"] if is_hl else RISK_COLORS.get(risk, RISK_COLORS["low"])
        fill = (color[0], color[1], color[2], 56 if is_hl else 26)
        _fill_rect(rgba, width, height, x1, y1, x2, y2, fill)
        _stroke_rect(rgba, width, height, x1, y1, x2, y2, color, thickness=3 if is_hl else 2)

        badge = f"[{ref}]"
        scale = 1 if width < 1400 else 2
        tw = len(badge) * 6 * scale + 4
        th = 7 * scale + 4
        bx = max(0, min(width - tw, x1))
        by = y1 - th if y1 - th >= 0 else min(height - th, y1)
        _fill_rect(rgba, width, height, bx, by, bx + tw, by + th, (10, 12, 14, 230))
        _stroke_rect(rgba, width, height, bx, by, bx + tw, by + th, color, thickness=1)
        _draw_text(rgba, width, height, bx + 2, by + 2, badge, color, scale=scale)
        drawn += 1

    return encode_png_rgba(width, height, rgba)


def render_target_crop_preview(
    png_bytes: bytes,
    target_bbox: list[float] | tuple[float, float, float, float],
    *,
    label: str = "TARGET",
    risk: str = "high",
    padding: int = 84,
) -> bytes:
    """Crop a padded preview around a target element with a clear highlight box for Approval Gate UI."""
    width, height, rgba = decode_png_rgba(png_bytes)
    x1, y1, x2, y2 = [int(round(float(v))) for v in target_bbox]
    cx1 = max(0, x1 - padding)
    cy1 = max(0, y1 - padding)
    cx2 = min(width, x2 + padding)
    cy2 = min(height, y2 + padding)
    cw = max(16, cx2 - cx1)
    ch = max(16, cy2 - cy1)
    if cx1 + cw > width:
        cx1 = max(0, width - cw)
    if cy1 + ch > height:
        cy1 = max(0, height - ch)
    cw = min(cw, width - cx1)
    ch = min(ch, height - cy1)

    crop = bytearray(cw * ch * 4)
    for y in range(ch):
        src_off = ((cy1 + y) * width + cx1) * 4
        dst_off = y * cw * 4
        crop[dst_off : dst_off + cw * 4] = rgba[src_off : src_off + cw * 4]

    rel_x1 = max(0, x1 - cx1)
    rel_y1 = max(0, y1 - cy1)
    rel_x2 = min(cw, x2 - cx1)
    rel_y2 = min(ch, y2 - cy1)
    color = RISK_COLORS.get(risk.lower(), RISK_COLORS["high"])
    _fill_rect(crop, cw, ch, rel_x1, rel_y1, rel_x2, rel_y2, (color[0], color[1], color[2], 45))
    _stroke_rect(crop, cw, ch, rel_x1, rel_y1, rel_x2, rel_y2, color, thickness=3)
    badge = f"[{label[:10]}]"
    tw = len(badge) * 6 + 6
    th = 13
    bx = max(0, min(cw - tw, rel_x1))
    by = rel_y1 - th if rel_y1 >= th else min(ch - th, rel_y1)
    _fill_rect(crop, cw, ch, bx, by, bx + tw, by + th, (12, 10, 12, 235))
    _stroke_rect(crop, cw, ch, bx, by, bx + tw, by + th, color, thickness=1)
    _draw_text(crop, cw, ch, bx + 3, by + 3, badge, color, scale=1)
    return encode_png_rgba(cw, ch, crop)


def png_to_data_url(png_bytes: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
