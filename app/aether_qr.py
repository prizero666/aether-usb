#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Aether QR - tiny dependency-free QR Code (Model 2, byte mode) + PNG writer.

Why this file exists:
  A live USB may not have python3-qrcode / Pillow / OpenCV installed.
  This module implements enough of ISO/IEC 18004 to render a scannable QR
  directly, and writes a PNG using only zlib + struct from the stdlib.

The Reed-Solomon block table and the matrix layout follow the public QR spec
and the well-known BSD-licensed `qrcode` project by Lincoln Loop.
Only byte mode is implemented (enough for JSON / URLs).

Public API:
    matrix, version = make_qr("hello", ecc="M")
    png = to_png(matrix, scale=8, border=4)
    save_png(path, matrix, scale=8, border=4)
"""

from __future__ import annotations

import struct
import zlib
from typing import List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# ISO/IEC 18004 tables
# ---------------------------------------------------------------------------

# (count, total_codewords, data_codewords) per block, for versions 1..40 and
# ECC levels L, M, Q, H (in that order inside each version tuple).
RS_BLOCK_TABLE = (
    ((1, 26, 19), (1, 26, 16), (1, 26, 13), (1, 26, 9)),
    ((1, 44, 34), (1, 44, 28), (1, 44, 22), (1, 44, 16)),
    ((1, 70, 55), (1, 70, 44), (2, 35, 17), (2, 35, 13)),
    ((1, 100, 80), (2, 50, 32), (2, 50, 24), (4, 25, 9)),
    ((1, 134, 108), (2, 67, 43), (2, 33, 15, 2, 34, 16), (2, 33, 11, 2, 34, 12)),
    ((2, 86, 68), (4, 43, 27), (4, 43, 19), (4, 43, 15)),
    ((2, 98, 78), (4, 49, 31), (2, 32, 14, 4, 33, 15), (4, 39, 13, 1, 40, 14)),
    ((2, 121, 97), (2, 60, 38, 2, 61, 39), (4, 40, 18, 2, 41, 19), (4, 40, 14, 2, 41, 15)),
    ((2, 146, 116), (3, 58, 36, 2, 59, 37), (4, 36, 16, 4, 37, 17), (4, 36, 12, 4, 37, 13)),
    ((2, 86, 68, 2, 87, 69), (4, 69, 43, 1, 70, 44), (6, 43, 19, 2, 44, 20), (6, 43, 15, 2, 44, 16)),
    ((4, 101, 81), (1, 80, 50, 4, 81, 51), (4, 50, 22, 4, 51, 23), (3, 36, 12, 8, 37, 13)),
    ((2, 116, 92, 2, 117, 93), (6, 58, 36, 2, 59, 37), (4, 46, 20, 6, 47, 21), (7, 42, 14, 4, 43, 15)),
    ((4, 133, 107), (8, 59, 37, 1, 60, 38), (8, 44, 20, 4, 45, 21), (12, 33, 11, 4, 34, 12)),
    ((3, 145, 115, 1, 146, 116), (4, 64, 40, 5, 65, 41), (11, 36, 16, 5, 37, 17), (11, 36, 12, 5, 37, 13)),
    ((5, 109, 87, 1, 110, 88), (5, 65, 41, 5, 66, 42), (5, 54, 24, 7, 55, 25), (11, 36, 12, 7, 37, 13)),
    ((5, 122, 98, 1, 123, 99), (7, 73, 45, 3, 74, 46), (15, 43, 19, 2, 44, 20), (3, 45, 15, 13, 46, 16)),
    ((1, 135, 107, 5, 136, 108), (10, 74, 46, 1, 75, 47), (1, 50, 22, 15, 51, 23), (2, 42, 14, 17, 43, 15)),
    ((5, 150, 120, 1, 151, 121), (9, 69, 43, 4, 70, 44), (17, 50, 22, 1, 51, 23), (2, 42, 14, 19, 43, 15)),
    ((3, 141, 113, 4, 142, 114), (3, 70, 44, 11, 71, 45), (17, 47, 21, 4, 48, 22), (9, 39, 13, 16, 40, 14)),
    ((3, 135, 107, 5, 136, 108), (3, 67, 41, 13, 68, 42), (15, 54, 24, 5, 55, 25), (15, 43, 15, 10, 44, 16)),
    ((4, 144, 116, 4, 145, 117), (17, 68, 42), (17, 50, 22, 6, 51, 23), (19, 46, 16, 6, 47, 17)),
    ((2, 139, 111, 7, 140, 112), (17, 74, 46), (7, 54, 24, 16, 55, 25), (34, 37, 13)),
    ((4, 151, 121, 5, 152, 122), (4, 75, 47, 14, 76, 48), (11, 54, 24, 14, 55, 25), (16, 45, 15, 14, 46, 16)),
    ((6, 147, 117, 4, 148, 118), (6, 73, 45, 14, 74, 46), (11, 54, 24, 16, 55, 25), (30, 46, 16, 2, 47, 17)),
    ((8, 132, 106, 4, 133, 107), (8, 75, 47, 13, 76, 48), (7, 54, 24, 22, 55, 25), (22, 45, 15, 13, 46, 16)),
    ((10, 142, 114, 2, 143, 115), (19, 74, 46, 4, 75, 47), (28, 50, 22, 6, 51, 23), (33, 46, 16, 4, 47, 17)),
    ((8, 152, 122, 4, 153, 123), (22, 73, 45, 3, 74, 46), (8, 53, 23, 26, 54, 24), (12, 45, 15, 28, 46, 16)),
    ((3, 147, 117, 10, 148, 118), (3, 73, 45, 23, 74, 46), (4, 54, 24, 31, 55, 25), (11, 45, 15, 31, 46, 16)),
    ((7, 146, 116, 7, 147, 117), (21, 73, 45, 7, 74, 46), (1, 53, 23, 37, 54, 24), (19, 45, 15, 26, 46, 16)),
    ((5, 145, 115, 10, 146, 116), (19, 75, 47, 10, 76, 48), (15, 54, 24, 25, 55, 25), (23, 45, 15, 25, 46, 16)),
    ((13, 145, 115, 3, 146, 116), (2, 74, 46, 29, 75, 47), (42, 54, 24, 1, 55, 25), (23, 45, 15, 28, 46, 16)),
    ((17, 145, 115), (10, 74, 46, 23, 75, 47), (10, 54, 24, 35, 55, 25), (19, 45, 15, 35, 46, 16)),
    ((17, 145, 115, 1, 146, 116), (14, 74, 46, 21, 75, 47), (29, 54, 24, 19, 55, 25), (11, 45, 15, 46, 46, 16)),
    ((13, 145, 115, 6, 146, 116), (14, 74, 46, 23, 75, 47), (44, 54, 24, 7, 55, 25), (59, 46, 16, 1, 47, 17)),
    ((12, 151, 121, 7, 152, 122), (12, 75, 47, 26, 76, 48), (39, 54, 24, 14, 55, 25), (22, 45, 15, 41, 46, 16)),
    ((6, 151, 121, 14, 152, 122), (6, 75, 47, 34, 76, 48), (46, 54, 24, 10, 55, 25), (2, 45, 15, 64, 46, 16)),
    ((17, 152, 122, 4, 153, 123), (29, 74, 46, 14, 75, 47), (49, 54, 24, 10, 55, 25), (24, 45, 15, 46, 46, 16)),
    ((4, 152, 122, 18, 153, 123), (13, 74, 46, 32, 75, 47), (48, 54, 24, 14, 55, 25), (42, 45, 15, 32, 46, 16)),
    ((20, 147, 117, 4, 148, 118), (40, 75, 47, 7, 76, 48), (43, 54, 24, 22, 55, 25), (10, 45, 15, 67, 46, 16)),
    ((19, 148, 118, 6, 149, 119), (18, 75, 47, 31, 76, 48), (34, 54, 24, 34, 55, 25), (20, 45, 15, 61, 46, 16)),
)

PATTERN_POSITION_TABLE = (
    (), (6, 18), (6, 22), (6, 26), (6, 30), (6, 34), (6, 22, 38), (6, 24, 42),
    (6, 26, 46), (6, 28, 50), (6, 30, 54), (6, 32, 58), (6, 34, 62),
    (6, 26, 46, 66), (6, 26, 48, 70), (6, 26, 50, 74), (6, 30, 54, 78),
    (6, 30, 56, 82), (6, 30, 58, 86), (6, 34, 62, 90), (6, 28, 50, 72, 94),
    (6, 26, 50, 74, 98), (6, 30, 54, 78, 102), (6, 28, 54, 80, 106),
    (6, 32, 58, 84, 110), (6, 30, 58, 86, 114), (6, 34, 62, 90, 118),
    (6, 26, 50, 74, 98, 122), (6, 30, 54, 78, 102, 126), (6, 26, 52, 78, 104, 130),
    (6, 30, 56, 82, 108, 134), (6, 34, 60, 86, 112, 138), (6, 30, 58, 86, 114, 142),
    (6, 34, 62, 90, 118, 146), (6, 30, 54, 78, 102, 126, 150),
    (6, 24, 50, 76, 102, 128, 154), (6, 28, 54, 80, 106, 132, 158),
    (6, 32, 58, 84, 110, 136, 162), (6, 26, 54, 82, 110, 138, 166),
    (6, 30, 58, 86, 114, 142, 170),
)

EC_INDEX = {"L": 0, "M": 1, "Q": 2, "H": 3}
FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}

G15 = (1 << 10) | (1 << 8) | (1 << 5) | (1 << 4) | (1 << 2) | (1 << 1) | 1
G18 = (1 << 12) | (1 << 11) | (1 << 10) | (1 << 9) | (1 << 8) | (1 << 5) | (1 << 2) | 1
G15_MASK = (1 << 14) | (1 << 12) | (1 << 10) | (1 << 4) | (1 << 1)

# GF(256) tables, polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gexp(n: int) -> int:
    return _EXP[n % 255]


def _glog(n: int) -> int:
    if n == 0:
        raise ValueError("log(0)")
    return _LOG[n]


def _poly_mul(a: Sequence[int], b: Sequence[int]) -> List[int]:
    out = [0] * (len(a) + len(b) - 1)
    for i, av in enumerate(a):
        if av == 0:
            continue
        for j, bv in enumerate(b):
            if bv:
                out[i + j] ^= _gexp(_glog(av) + _glog(bv))
    return out


def _rs_generator(degree: int) -> List[int]:
    g = [1]
    for i in range(degree):
        g = _poly_mul(g, [1, _gexp(i)])
    return g


def _rs_encode(data: Sequence[int], ec_count: int) -> List[int]:
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            lf = _glog(factor)
            for i in range(ec_count):
                rem[i] ^= _gexp(_glog(gen[i + 1]) + lf)
    return rem


def _rs_blocks(version: int, ecc: str) -> List[Tuple[int, int]]:
    raw = RS_BLOCK_TABLE[version - 1][EC_INDEX[ecc.upper()]]
    blocks: List[Tuple[int, int]] = []
    for i in range(0, len(raw), 3):
        count, total, data = raw[i], raw[i + 1], raw[i + 2]
        blocks.extend([(total, data)] * count)
    return blocks


def _bch_digit(data: int) -> int:
    n = 0
    while data:
        n += 1
        data >>= 1
    return n


def _bch_type_info(data: int) -> int:
    d = data << 10
    while _bch_digit(d) - _bch_digit(G15) >= 0:
        d ^= G15 << (_bch_digit(d) - _bch_digit(G15))
    return ((data << 10) | d) ^ G15_MASK


def _bch_type_number(data: int) -> int:
    d = data << 12
    while _bch_digit(d) - _bch_digit(G18) >= 0:
        d ^= G18 << (_bch_digit(d) - _bch_digit(G18))
    return (data << 12) | d


def _mask(pattern: int, i: int, j: int) -> bool:
    if pattern == 0:
        return (i + j) % 2 == 0
    if pattern == 1:
        return i % 2 == 0
    if pattern == 2:
        return j % 3 == 0
    if pattern == 3:
        return (i + j) % 3 == 0
    if pattern == 4:
        return (i // 2 + j // 3) % 2 == 0
    if pattern == 5:
        return (i * j) % 2 + (i * j) % 3 == 0
    if pattern == 6:
        return ((i * j) % 2 + (i * j) % 3) % 2 == 0
    if pattern == 7:
        return ((i * j) % 3 + (i + j) % 2) % 2 == 0
    raise ValueError("bad mask")


def _penalty(modules: List[List[bool]]) -> int:
    n = len(modules)
    score = 0
    # Rule 1: runs of 5+
    for rows in (modules, list(zip(*modules))):
        for row in rows:
            run = 1
            prev = row[0]
            for v in row[1:]:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
                    prev = v
            if run >= 5:
                score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            if modules[r][c] == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3
    # Rule 3: 1:1:3:1:1 patterns with 4 light modules
    pat1 = (True, False, True, True, True, False, True, False, False, False, False)
    pat2 = (False, False, False, False, True, False, True, True, True, False, True)
    for rows in (modules, list(zip(*modules))):
        for row in rows:
            for i in range(n - 10):
                seg = tuple(row[i:i + 11])
                if seg == pat1 or seg == pat2:
                    score += 40
    # Rule 4: dark ratio
    dark = sum(1 for row in modules for v in row if v)
    ratio = dark * 100 // (n * n)
    score += abs(ratio - 50) // 5 * 10
    return score


def _bit_buffer() -> Tuple[List[int], List[int]]:
    # returns (bits as list of 0/1, mutable length holder)
    return [], [0]


def _put(bits: List[int], length: List[int], value: int, nbits: int) -> None:
    for i in range(nbits):
        bits.append((value >> (nbits - i - 1)) & 1)
        length[0] += 1


def _data_codewords(data: bytes, version: int, ecc: str) -> List[int]:
    bits: List[int] = []
    length = [0]
    _put(bits, length, 0b0100, 4)  # byte mode
    cbits = 8 if version <= 9 else 16
    if len(data) >= (1 << cbits):
        raise ValueError("data too long for QR version")
    _put(bits, length, len(data), cbits)
    for b in data:
        _put(bits, length, b, 8)

    blocks = _rs_blocks(version, ecc)
    bit_limit = sum(dc for _, dc in blocks) * 8
    if len(bits) > bit_limit:
        raise ValueError("data does not fit")
    for _ in range(min(bit_limit - len(bits), 4)):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    i = 0
    while len(codewords) < bit_limit // 8:
        codewords.append(pad[i % 2])
        i += 1

    # split into blocks, RS encode, interleave
    dc_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    pos = 0
    for total, dc in blocks:
        chunk = codewords[pos:pos + dc]
        pos += dc
        dc_blocks.append(chunk)
        ec_blocks.append(_rs_encode(chunk, total - dc))

    out: List[int] = []
    max_dc = max(len(b) for b in dc_blocks)
    max_ec = max(len(b) for b in ec_blocks)
    for i in range(max_dc):
        for b in dc_blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(max_ec):
        for b in ec_blocks:
            if i < len(b):
                out.append(b[i])
    return out


def _base_matrix(version: int) -> List[List[Optional[bool]]]:
    n = version * 4 + 17
    m: List[List[Optional[bool]]] = [[None] * n for _ in range(n)]

    def finder(row: int, col: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = row + r, col + c
                if not (0 <= rr < n and 0 <= cc < n):
                    continue
                m[rr][cc] = (
                    (0 <= r <= 6 and c in (0, 6))
                    or (0 <= c <= 6 and r in (0, 6))
                    or (2 <= r <= 4 and 2 <= c <= 4)
                )

    finder(0, 0)
    finder(n - 7, 0)
    finder(0, n - 7)

    # Alignment patterns must be placed BEFORE the timing patterns (the
    # spec/qrcode order).  Otherwise patterns centred on row/column 6 are
    # incorrectly skipped for versions 2..40.
    positions = PATTERN_POSITION_TABLE[version - 1]
    for row in positions:
        for col in positions:
            if m[row][col] is not None:
                continue
            for r in range(-2, 3):
                for c in range(-2, 3):
                    m[row + r][col + c] = (
                        r in (-2, 2) or c in (-2, 2) or (r == 0 and c == 0)
                    )

    for r in range(8, n - 8):
        if m[r][6] is None:
            m[r][6] = r % 2 == 0
    for c in range(8, n - 8):
        if m[6][c] is None:
            m[6][c] = c % 2 == 0
    return m


def _place_format(m: List[List[bool]], ecc: str, mask: int) -> None:
    n = len(m)
    data = (FORMAT_BITS[ecc.upper()] << 3) | mask
    bits = _bch_type_info(data)
    for i in range(15):
        mod = ((bits >> i) & 1) == 1
        if i < 6:
            m[i][8] = mod
        elif i < 8:
            m[i + 1][8] = mod
        else:
            m[n - 15 + i][8] = mod
    for i in range(15):
        mod = ((bits >> i) & 1) == 1
        if i < 8:
            m[8][n - i - 1] = mod
        elif i < 9:
            m[8][15 - i - 1 + 1] = mod
        else:
            m[8][15 - i - 1] = mod
    m[n - 8][8] = True


def _place_version(m: List[List[bool]], version: int) -> None:
    if version < 7:
        return
    n = len(m)
    bits = _bch_type_number(version)
    for i in range(18):
        mod = ((bits >> i) & 1) == 1
        m[i // 3][i % 3 + n - 8 - 3] = mod
        m[i % 3 + n - 8 - 3][i // 3] = mod


def _place_data(m: List[List[bool]], codewords: Sequence[int], mask: int) -> None:
    n = len(m)
    inc = -1
    row = n - 1
    bit_index = 7
    byte_index = 0
    total = len(codewords)
    for col in range(n - 1, 0, -2):
        if col <= 6:
            col -= 1
        while True:
            for c in (col, col - 1):
                if m[row][c] is None:
                    dark = False
                    if byte_index < total:
                        dark = ((codewords[byte_index] >> bit_index) & 1) == 1
                    if _mask(mask, row, c):
                        dark = not dark
                    m[row][c] = dark
                    bit_index -= 1
                    if bit_index == -1:
                        byte_index += 1
                        bit_index = 7
            row += inc
            if row < 0 or row >= n:
                row -= inc
                inc = -inc
                break


def _build(data: bytes, version: int, ecc: str, mask: int) -> List[List[bool]]:
    m = _base_matrix(version)  # type: ignore[assignment]
    _place_format(m, ecc, mask)  # type: ignore[arg-type]
    _place_version(m, version)  # type: ignore[arg-type]
    _place_data(m, _data_codewords(data, version, ecc), mask)  # type: ignore[arg-type]
    return m  # type: ignore[return-value]


def capacity_bytes(version: int, ecc: str = "M") -> int:
    """Approximate max byte-mode payload for a version/ECC."""
    dc = sum(d for _, d in _rs_blocks(version, ecc))
    cbits = 8 if version <= 9 else 16
    return max(0, (dc * 8 - 4 - cbits) // 8)


def make_qr(text: str, ecc: str = "M", min_version: int = 1) -> Tuple[List[List[bool]], int]:
    """Return (matrix, version). Matrix excludes the quiet-zone border."""
    data = text.encode("utf-8")
    ecc = ecc.upper()
    version = max(1, min_version)
    while version <= 40 and len(data) > capacity_bytes(version, ecc):
        version += 1
    if version > 40:
        raise ValueError("payload too large for a QR code")

    best = None
    best_score = None
    for mask in range(8):
        m = _build(data, version, ecc, mask)
        score = _penalty(m)
        if best_score is None or score < best_score:
            best, best_score = m, score
    assert best is not None
    return best, version


def to_png(matrix: Sequence[Sequence[bool]], scale: int = 8, border: int = 4) -> bytes:
    """Encode a 1-bit grayscale PNG. Black modules are 0, white is 1."""
    n = len(matrix)
    scale = max(1, int(scale))
    border = max(0, int(border))
    width = (n + border * 2) * scale
    height = width
    row_bytes = (width + 7) // 8

    raw = bytearray()
    for py in range(height):
        raw.append(0)  # filter type 0
        my = py // scale - border
        row = bytearray(row_bytes)
        src = matrix[my] if 0 <= my < n else None
        for px in range(width):
            mx = px // scale - border
            if src is not None and 0 <= mx < n and src[mx]:
                # black module -> bit 0 in 1-bit grayscale (0 = black)
                pass
            else:
                # quiet zone / white module -> bit 1 (white)
                row[px >> 3] |= 0x80 >> (px & 7)
        raw.extend(row)

    def chunk(tag: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def save_png(path: str, matrix: Sequence[Sequence[bool]], scale: int = 8, border: int = 4) -> None:
    with open(path, "wb") as fh:
        fh.write(to_png(matrix, scale=scale, border=border))


def to_ascii(matrix: Sequence[Sequence[bool]], border: int = 2) -> str:
    n = len(matrix)
    lines = []
    for r in range(-border, n + border):
        line = []
        for c in range(-border, n + border):
            line.append("  " if 0 <= r < n and 0 <= c < n and matrix[r][c] else "██")
        lines.append("".join(line))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    text = " ".join(sys.argv[1:]) or "AETHER DIAGNOSTICS OK"
    mat, ver = make_qr(text, ecc="M")
    print(f"version={ver} size={len(mat)} capacity={capacity_bytes(ver, 'M')} bytes")
    print(to_ascii(mat, border=1))
