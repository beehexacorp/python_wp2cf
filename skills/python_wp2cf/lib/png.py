"""PNG read/write with the standard library (zlib) for the visual compare, and PHP's mt_rand, so the Python and PHP
editions pick the same sample pages."""
from __future__ import annotations

import struct
import zlib


def read_png(path: str):
    """→ (width, height, rows) with rows = list of bytes, 3 bytes (RGB) per pixel; None if unreadable."""
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        return None
    pos, idat, w = 8, [], 0
    h = depth = ctype = interlace = 0
    palette = b''
    while pos < len(data):
        ln, typ = struct.unpack('>I4s', data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b'IHDR':
            w, h, depth, ctype, _c, _f, interlace = struct.unpack('>IIBBBBB', chunk)
        elif typ == b'PLTE':
            palette = chunk
        elif typ == b'IDAT':
            idat.append(chunk)
        elif typ == b'IEND':
            break
    if depth != 8 or interlace or ctype not in (0, 2, 3, 4, 6):
        return None
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw = zlib.decompress(b''.join(idat))
    stride = w * ch
    rows, prev, i = [], bytearray(stride), 0
    for _y in range(h):
        ft = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if ft == 1:
            for x in range(ch, stride):
                line[x] = (line[x] + line[x - ch]) & 255
        elif ft == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif ft == 3:
            for x in range(stride):
                left = line[x - ch] if x >= ch else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif ft == 4:
            for x in range(stride):
                aa = line[x - ch] if x >= ch else 0
                b = prev[x]
                c = prev[x - ch] if x >= ch else 0
                p = aa + b - c
                pa, pb, pc = abs(p - aa), abs(p - b), abs(p - c)
                line[x] = (line[x] + (aa if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        prev = line
        if ch == 3:
            rows.append(bytes(line))
        elif ch == 4:
            rows.append(bytes(b for k, b in enumerate(line) if k % 4 != 3))
        elif ctype == 3:
            rows.append(b''.join(palette[v * 3:v * 3 + 3] for v in line))
        elif ch == 1:
            rows.append(bytes(v for v in line for _ in range(3)))
        else:  # grey + alpha
            rows.append(bytes(line[k] for k in range(0, stride, 2) for _ in range(3)))
    return w, h, rows


def write_png(path: str, w: int, h: int, rows) -> None:
    """rows: iterable of h bytes objects, RGB, w*3 bytes each"""
    raw = b''.join(b'\x00' + bytes(r) for r in rows)

    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


class MtRand:
    """PHP 7.1+ mt_srand($seed) / mt_rand($min, $max): MT19937 + PHP's unbiased range reduction."""
    def __init__(self, seed: int):
        s = [0] * 624
        s[0] = seed & 0xffffffff
        for i in range(1, 624):
            s[i] = (1812433253 * (s[i - 1] ^ (s[i - 1] >> 30)) + i) & 0xffffffff
        self.s = s
        self._reload()

    def _reload(self):
        s = self.s
        tw = lambda m, u, v: (m ^ (((u & 0x80000000) | (v & 0x7fffffff)) >> 1) ^ ((-(v & 1)) & 0x9908b0df)) & 0xffffffff
        for i in range(624 - 397):
            s[i] = tw(s[i + 397], s[i], s[i + 1])
        for i in range(624 - 397, 623):
            s[i] = tw(s[i - 227], s[i], s[i + 1])
        s[623] = tw(s[396], s[623], s[0])
        self.left, self.next = 624, 0

    def u32(self) -> int:
        if self.left == 0:
            self._reload()
        self.left -= 1
        y = self.s[self.next]
        self.next += 1
        y ^= y >> 11
        y ^= (y << 7) & 0x9d2c5680
        y ^= (y << 15) & 0xefc60000
        return (y ^ (y >> 18)) & 0xffffffff

    def range(self, lo: int, hi: int) -> int:
        umax, r = hi - lo, self.u32()
        if umax == 0xffffffff:
            return r + lo
        umax += 1
        if umax & (umax - 1):
            limit = 0xffffffff - (0xffffffff % umax) - 1
            while r > limit:
                r = self.u32()
        return r % umax + lo
