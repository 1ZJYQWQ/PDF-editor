import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "icons")

ACCENT = (37, 99, 235)
WHITE = (255, 255, 255)
FOLD = (191, 219, 254)

def rounded(x, y, w, h, r):
    if x < 0 or y < 0 or x >= w or y >= h:
        return False
    cx = min(max(x, r), w - 1 - r)
    cy = min(max(y, r), h - 1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

def render(size):
    px = [[(0, 0, 0, 0)] * size for _ in range(size)]
    r = max(2, int(size * 0.22))
    for y in range(size):
        for x in range(size):
            if rounded(x, y, size, size, r):
                px[y][x] = ACCENT + (255,)

    m = max(2, int(size * 0.24))
    pw = size - 2 * m
    ph = int(pw * 1.28)
    px0, py0 = m, max(1, (size - ph) // 2)
    fold = max(2, int(pw * 0.30))
    for y in range(ph):
        for x in range(pw):
            gx, gy = px0 + x, py0 + y
            if 0 <= gx < size and 0 <= gy < size:
                if x >= pw - fold and y < fold and (x - (pw - fold)) + (fold - y) > fold:
                    continue
                px[gy][gx] = WHITE + (255,)
    for y in range(fold):
        for x in range(pw - fold, pw):
            gx, gy = px0 + x, py0 + y
            if 0 <= gx < size and 0 <= gy < size:
                if (x - (pw - fold)) + (fold - y) <= fold:
                    px[gy][gx] = FOLD + (255,)
    return px

def write_png(path, px):
    h = len(px)
    w = len(px[0])
    raw = b"".join(b"\x00" + bytes(v for p in row for v in p) for row in px)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fp:
        fp.write(png)

os.makedirs(OUT, exist_ok=True)
for s in (16, 32, 48, 128):
    p = os.path.join(OUT, "icon%d.png" % s)
    write_png(p, render(s))
    print("写入 %s（%d 字节）" % (p, os.path.getsize(p)))
