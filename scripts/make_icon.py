"""Generate assets/QDKP_wow_launcher.ico (gold "Q" emblem on a dark tile).

Pure standard library - run it again after tweaking the design:

    python scripts/make_icon.py
"""

import math
import os
import struct

ICON_SIZES = (16, 32, 48, 64, 256)

TOP = (0x23, 0x2F, 0x55)
BOTTOM = (0x0D, 0x14, 0x24)
BORDER = (0x39, 0x45, 0x6E)
GOLD_TOP = (0xFF, 0xE0, 0x8A)
GOLD_BOTTOM = (0xD9, 0x9A, 0x2B)

TILE_HALF = 0.94
TILE_RADIUS = 0.30
RING_CENTER = (0.0, -0.05)
RING_INNER = 0.40
RING_OUTER = 0.56
RING_SOFT = 0.035
TAIL_START = (0.24, 0.20)
TAIL_END = (0.58, 0.58)
TAIL_HALF_WIDTH = 0.085


def _clamp(value, low=0.0, high=1.0):
    return low if value < low else high if value > high else value


def _mix(first, second, ratio):
    ratio = _clamp(ratio)
    return tuple(a + (b - a) * ratio for a, b in zip(first, second))


def _tile_coverage(u, v):
    half = TILE_HALF - TILE_RADIUS
    qx = abs(u) - half
    qy = abs(v) - half
    distance = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - TILE_RADIUS
    return distance


def _segment_distance(u, v, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_sq = dx * dx + dy * dy
    t = _clamp(((u - start[0]) * dx + (v - start[1]) * dy) / length_sq)
    px, py = start[0] + t * dx, start[1] + t * dy
    return math.hypot(u - px, v - py)


def _sample(u, v):
    """Colour of one sample point; returns (r, g, b, a) floats in 0..1."""
    distance = _tile_coverage(u, v)
    if distance > 0.0:
        return (0.0, 0.0, 0.0, 0.0)

    vertical = (v + 1.0) / 2.0
    color = _mix(TOP, BOTTOM, vertical)

    edge = -distance
    if edge < 0.045:
        color = _mix(color, BORDER, 1.0 - edge / 0.045)

    gold = _mix(GOLD_TOP, GOLD_BOTTOM, (v + 0.6) / 1.4)

    radial = math.hypot(u - RING_CENTER[0], v - RING_CENTER[1])
    rings = abs(radial - (RING_INNER + RING_OUTER) / 2.0) - (RING_OUTER - RING_INNER) / 2.0
    if rings < RING_SOFT:
        color = _mix(color, gold, _clamp(1.0 - rings / RING_SOFT))

    tail = _segment_distance(u, v, TAIL_START, TAIL_END) - TAIL_HALF_WIDTH
    if tail < RING_SOFT:
        color = _mix(color, gold, _clamp(1.0 - tail / RING_SOFT))

    return (color[0] / 255.0, color[1] / 255.0, color[2] / 255.0, 1.0)


def render_rgba(size, supersample=4):
    """Render the icon at `size` pixels, returning top-down RGBA bytes."""
    pixels = bytearray(size * size * 4)
    samples = supersample * supersample
    for y in range(size):
        for x in range(size):
            red = green = blue = alpha = 0.0
            for sy in range(supersample):
                v = -1.0 + (y + (sy + 0.5) / supersample) * (2.0 / size)
                for sx in range(supersample):
                    u = -1.0 + (x + (sx + 0.5) / supersample) * (2.0 / size)
                    r, g, b, a = _sample(u, v)
                    red += r * a
                    green += g * a
                    blue += b * a
                    alpha += a
            index = (y * size + x) * 4
            if alpha > 0.0:
                pixels[index] = round(255 * red / alpha)
                pixels[index + 1] = round(255 * green / alpha)
                pixels[index + 2] = round(255 * blue / alpha)
            pixels[index + 3] = round(255 * alpha / samples)
    return bytes(pixels)


def _bmp_entry(pixels, size):
    header = struct.pack(
        "<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0
    )
    xor_bitmap = bytearray()
    for y in range(size - 1, -1, -1):
        row = pixels[y * size * 4 : (y + 1) * size * 4]
        for x in range(size):
            r, g, b, a = row[x * 4 : x * 4 + 4]
            xor_bitmap += bytes((b, g, r, a))

    mask_row_bytes = ((size + 31) // 32) * 4
    and_mask = bytearray()
    for y in range(size - 1, -1, -1):
        bits = bytearray(mask_row_bytes)
        for x in range(size):
            if pixels[(y * size + x) * 4 + 3] < 128:
                bits[x >> 3] |= 0x80 >> (x & 7)
        and_mask += bits

    return header + bytes(xor_bitmap) + bytes(and_mask)


def build_ico(sizes=ICON_SIZES):
    images = []
    for size in sizes:
        supersample = 3 if size >= 128 else 4
        images.append((size, _bmp_entry(render_rgba(size, supersample), size)))

    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    directory = bytearray()
    blob = bytearray()
    for size, data in images:
        dimension = 0 if size >= 256 else size
        directory += struct.pack(
            "<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(data), offset
        )
        offset += len(data)
        blob += data
    return header + bytes(directory) + bytes(blob)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    assets = os.path.join(os.path.dirname(here), "assets")
    os.makedirs(assets, exist_ok=True)
    target = os.path.join(assets, "QDKP_wow_launcher.ico")
    with open(target, "wb") as f:
        f.write(build_ico())
    print(f"Wrote {target} ({os.path.getsize(target)} bytes)")


if __name__ == "__main__":
    main()
