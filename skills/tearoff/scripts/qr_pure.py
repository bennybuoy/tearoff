#!/usr/bin/env python3
"""Pure-Python ISO/IEC 18004 QR Code encoder (Byte mode, Versions 1–10).

Zero external dependencies for matrix generation; uses Pillow only when
rendering a grayscale image via ``render_qr_image``.
"""

from __future__ import annotations

from typing import Union

# ─────────────────────────── GF(256) arithmetic ────────────────────────────
# Primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D).
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf() -> None:
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    """Return Reed-Solomon generator polynomial coefficients (highest degree first)."""
    poly = [1]
    for i in range(degree):
        factor = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    """Compute ``ec_count`` Reed-Solomon error-correction codewords for ``data``."""
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for j in range(ec_count):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


# ─────────────────────── ISO/IEC 18004 tables (V1–V10) ─────────────────────
# ECC format indicator bits (2 bits): L=01, M=00, Q=11, H=10.
_ECC_FORMAT_BITS = {
    "L": 0b01,
    "M": 0b00,
    "Q": 0b11,
    "H": 0b10,
}

# Alignment pattern center coordinates per version (1..10).
_ALIGN_POSITIONS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

# Remainder bits appended after all interleaved codewords (ISO/IEC 18004 Table 1).
_REMAINDER_BITS: dict[int, int] = {
    1: 0,
    2: 7,
    3: 7,
    4: 7,
    5: 7,
    6: 7,
    7: 0,
    8: 0,
    9: 0,
    10: 0,
}

# Block structure table:
# (version, ecc) -> (ec_cw_per_block, ((g1_blocks, g1_data_cw), ...))
_ECC_TABLE: dict[tuple[int, str], tuple[int, tuple[tuple[int, int], ...]]] = {
    # Version 1 (26 total codewords)
    (1, "L"): (7, ((1, 19),)),
    (1, "M"): (10, ((1, 16),)),
    (1, "Q"): (13, ((1, 13),)),
    (1, "H"): (17, ((1, 9),)),
    # Version 2 (44 total codewords)
    (2, "L"): (10, ((1, 34),)),
    (2, "M"): (16, ((1, 28),)),
    (2, "Q"): (22, ((1, 22),)),
    (2, "H"): (28, ((1, 16),)),
    # Version 3 (70 total codewords)
    (3, "L"): (15, ((1, 55),)),
    (3, "M"): (26, ((1, 44),)),
    (3, "Q"): (18, ((2, 17),)),
    (3, "H"): (22, ((2, 13),)),
    # Version 4 (100 total codewords)
    (4, "L"): (20, ((1, 80),)),
    (4, "M"): (18, ((2, 32),)),
    (4, "Q"): (26, ((2, 24),)),
    (4, "H"): (16, ((4, 9),)),
    # Version 5 (134 total codewords)
    (5, "L"): (26, ((1, 108),)),
    (5, "M"): (24, ((2, 43),)),
    (5, "Q"): (18, ((2, 15), (2, 16))),
    (5, "H"): (22, ((2, 11), (2, 12))),
    # Version 6 (172 total codewords)
    (6, "L"): (18, ((2, 68),)),
    (6, "M"): (16, ((4, 27),)),
    (6, "Q"): (24, ((4, 19),)),
    (6, "H"): (28, ((4, 15),)),
    # Version 7 (196 total codewords)
    (7, "L"): (20, ((2, 78),)),
    (7, "M"): (18, ((4, 31),)),
    (7, "Q"): (18, ((2, 14), (4, 15))),
    (7, "H"): (26, ((4, 13), (1, 14))),
    # Version 8 (242 total codewords)
    (8, "L"): (24, ((2, 97),)),
    (8, "M"): (22, ((2, 38), (2, 39))),
    (8, "Q"): (22, ((4, 18), (2, 19))),
    (8, "H"): (26, ((4, 14), (2, 15))),
    # Version 9 (292 total codewords)
    (9, "L"): (30, ((2, 116),)),
    (9, "M"): (22, ((3, 36), (2, 37))),
    (9, "Q"): (20, ((4, 16), (4, 17))),
    (9, "H"): (24, ((4, 12), (4, 13))),
    # Version 10 (346 total codewords)
    (10, "L"): (18, ((2, 68), (2, 69))),
    (10, "M"): (26, ((4, 43), (1, 44))),
    (10, "Q"): (24, ((6, 19), (2, 20))),
    (10, "H"): (28, ((6, 15), (2, 16))),
}

MAX_VERSION = 10


def _total_data_codewords(version: int, ecc: str) -> int:
    _, groups = _ECC_TABLE[(version, ecc)]
    return sum(count * dcw for count, dcw in groups)


def _byte_count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def _select_version(payload_len: int, ecc: str, eci_bits: int = 0) -> int:
    """Pick the smallest QR version (1..10) that fits ``payload_len`` bytes."""
    for version in range(1, MAX_VERSION + 1):
        cap_bits = _total_data_codewords(version, ecc) * 8
        needed_bits = eci_bits + 4 + _byte_count_bits(version) + payload_len * 8
        if needed_bits <= cap_bits:
            return version
    max_cap = (_total_data_codewords(MAX_VERSION, ecc) * 8 - eci_bits - 4 - _byte_count_bits(MAX_VERSION)) // 8
    raise ValueError(
        f"Payload too long for QR Version 1–{MAX_VERSION} at ECC {ecc}: "
        f"{payload_len} bytes (max {max_cap} bytes)."
    )


# ─────────────────────── Data & ECC codeword encoding ──────────────────────
def _encode_data_codewords(
    payload: bytes,
    version: int,
    ecc: str,
    *,
    utf8_eci: bool = False,
) -> list[int]:
    total_cw = _total_data_codewords(version, ecc)
    cap_bits = total_cw * 8
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Optional ECI 26 (UTF-8) header for non-ASCII strings
    if utf8_eci:
        push(0b0111, 4)
        push(26, 8)

    # Byte mode indicator (0100) + character count + raw payload bytes
    push(0b0100, 4)
    push(len(payload), _byte_count_bits(version))
    for b in payload:
        push(b, 8)

    # Terminator (up to 4 zero bits)
    term = min(4, cap_bits - len(bits))
    bits.extend([0] * term)

    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    # Pack into bytes
    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i : i + 8]:
            byte = (byte << 1) | b
        codewords.append(byte)

    # Pad codewords alternating 0xEC, 0x11
    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(codewords) < total_cw:
        codewords.append(pad_bytes[idx & 1])
        idx += 1
    return codewords


def _interleave_blocks(data_cw: list[int], version: int, ecc: str) -> list[int]:
    ec_per_block, groups = _ECC_TABLE[(version, ecc)]
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for block_count, block_len in groups:
        for _ in range(block_count):
            blk = data_cw[pos : pos + block_len]
            pos += block_len
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_per_block))

    out: list[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_per_block):
        for ec in ec_blocks:
            out.append(ec[i])
    return out


# ─────────────────────── Format & Version BCH codes ────────────────────────
def _format_bits(ecc: str, mask: int) -> int:
    """Compute 15-bit masked BCH(15, 5) format information."""
    data = (_ECC_FORMAT_BITS[ecc] << 3) | mask
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    """Compute 18-bit BCH(18, 6) version information (versions >= 7)."""
    rem = version << 12
    for shift in range(5, -1, -1):
        if rem & (1 << (shift + 12)):
            rem ^= 0x1F25 << shift
    return (version << 12) | rem


# ─────────────────────── Matrix construction & masking ─────────────────────
def _place_finder(modules: list[list[bool]], is_func: list[list[bool]], r0: int, c0: int) -> None:
    size = len(modules)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = r0 + dr, c0 + dc
            if 0 <= r < size and 0 <= c < size:
                is_func[r][c] = True
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dist = max(abs(dr - 3), abs(dc - 3))
                    modules[r][c] = dist != 2
                else:
                    modules[r][c] = False


def _place_alignment(modules: list[list[bool]], is_func: list[list[bool]], cr: int, cc: int) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            is_func[cr + dr][cc + dc] = True
            modules[cr + dr][cc + dc] = max(abs(dr), abs(dc)) != 1


def _build_base_matrix(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    # 1. Finder patterns + separators
    _place_finder(modules, is_func, 0, 0)
    _place_finder(modules, is_func, 0, size - 7)
    _place_finder(modules, is_func, size - 7, 0)

    # 2. Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2 == 0)
        is_func[6][i] = True
        modules[6][i] = dark
        is_func[i][6] = True
        modules[i][6] = dark

    # 3. Alignment patterns (versions >= 2); skip only the 3 finder corners
    coords = _ALIGN_POSITIONS[version]
    last_idx = len(coords) - 1
    for i, r in enumerate(coords):
        for j, c in enumerate(coords):
            if (i == 0 and j == 0) or (i == 0 and j == last_idx) or (i == last_idx and j == 0):
                continue
            _place_alignment(modules, is_func, r, c)

    # 4. Reserve format information strips + dark module
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
        is_func[size - 1 - i][8] = True
    # Dark module at (4 * version + 9, 8) == (size - 8, 8)
    is_func[size - 8][8] = True
    modules[size - 8][8] = True

    # 5. Version information (versions >= 7)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            is_func[a][b] = True
            modules[a][b] = bit
            is_func[b][a] = True
            modules[b][a] = bit

    return modules, is_func


def _place_data_bits(
    modules: list[list[bool]],
    is_func: list[list[bool]],
    bitstream: list[int],
) -> None:
    size = len(modules)
    bit_idx = 0
    total_bits = len(bitstream)
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:  # Skip vertical timing column
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[row][c]:
                    modules[row][c] = bool(bitstream[bit_idx]) if bit_idx < total_bits else False
                    bit_idx += 1
        upward = not upward
        col -= 2


def _write_format_info(modules: list[list[bool]], ecc: str, mask: int) -> None:
    size = len(modules)
    bits = _format_bits(ecc, mask)

    # Copy 1: around top-left finder (bit 14 -> (8, 0) ... bit 0 -> (0, 8))
    tl_coords = (
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    )
    for idx, (r, c) in enumerate(tl_coords):
        modules[r][c] = bool((bits >> (14 - idx)) & 1)

    # Copy 2: bottom-left (bits 14..8) and top-right (bits 7..0)
    for idx in range(7):
        modules[size - 1 - idx][8] = bool((bits >> (14 - idx)) & 1)
    for idx in range(8):
        modules[8][size - 8 + idx] = bool((bits >> (7 - idx)) & 1)


def _mask_condition(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _apply_mask(
    base: list[list[bool]],
    is_func: list[list[bool]],
    ecc: str,
    mask: int,
) -> list[list[bool]]:
    size = len(base)
    out = [row[:] for row in base]
    for r in range(size):
        row_out = out[r]
        row_fn = is_func[r]
        for c in range(size):
            if not row_fn[c] and _mask_condition(mask, r, c):
                row_out[c] = not row_out[c]
    _write_format_info(out, ecc, mask)
    return out


def _penalty_score(mat: list[list[bool]]) -> int:
    """Compute ISO/IEC 18004 mask evaluation penalty (rules N1–N4)."""
    size = len(mat)
    penalty = 0

    # N1: adjacent modules in row/column with same color (>= 5)
    # N3: finder-like 1:1:3:1:1 ratio with 4-module quiet zone on either side
    pat_a = (True, False, True, True, True, False, True, False, False, False, False)
    pat_b = (False, False, False, False, True, False, True, True, True, False, True)

    for r in range(size):
        row = mat[r]
        run_color = row[0]
        run_len = 1
        for c in range(1, size):
            if row[c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_color = row[c]
                run_len = 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)

        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat_a or seg == pat_b:
                penalty += 40

    for c in range(size):
        col = [mat[r][c] for r in range(size)]
        run_color = col[0]
        run_len = 1
        for r in range(1, size):
            if col[r] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_color = col[r]
                run_len = 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)

        for r in range(size - 10):
            seg = tuple(col[r : r + 11])
            if seg == pat_a or seg == pat_b:
                penalty += 40

    # N2: 2x2 blocks of same color
    for r in range(size - 1):
        r0 = mat[r]
        r1 = mat[r + 1]
        for c in range(size - 1):
            v = r0[c]
            if v == r0[c + 1] == r1[c] == r1[c + 1]:
                penalty += 3

    # N4: dark/light balance
    dark = sum(1 for row in mat for v in row if v)
    total = size * size
    pct = dark * 100.0 / total
    k = int(abs(pct - 50.0) // 5)
    penalty += k * 10

    return penalty


# ────────────────────────────── Public API ─────────────────────────────────
def encode_qr_matrix(data: Union[str, bytes], ecc: str = "M") -> list[list[bool]]:
    """Encode ``data`` as a QR Code boolean matrix (True = dark, False = light).

    Supports ISO/IEC 18004 Byte mode for Versions 1–10 and ECC levels L/M/Q/H
    (default ``"M"``).
    """
    ecc_up = ecc.upper()
    if ecc_up not in _ECC_FORMAT_BITS:
        raise ValueError(f"Unsupported ECC level {ecc!r}; expected one of L, M, Q, H.")

    is_str = isinstance(data, str)
    payload = data.encode("utf-8") if is_str else bytes(data)
    utf8_eci = is_str and any(b >= 0x80 for b in payload)
    version = _select_version(len(payload), ecc_up, eci_bits=12 if utf8_eci else 0)

    data_cw = _encode_data_codewords(payload, version, ecc_up, utf8_eci=utf8_eci)
    interleaved = _interleave_blocks(data_cw, version, ecc_up)

    bitstream: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            bitstream.append((cw >> shift) & 1)
    bitstream.extend([0] * _REMAINDER_BITS[version])

    base, is_func = _build_base_matrix(version)
    _place_data_bits(base, is_func, bitstream)

    best_mat: list[list[bool]] | None = None
    best_score = 10**9
    for mask in range(8):
        cand = _apply_mask(base, is_func, ecc_up, mask)
        score = _penalty_score(cand)
        if score < best_score:
            best_score = score
            best_mat = cand

    assert best_mat is not None
    return best_mat


def render_qr_image(
    data: Union[str, bytes],
    size: int = 340,
    border: int = 2,
    ecc: str = "M",
):
    """Render ``data`` as a crisp grayscale ('L', 0/255) PIL Image for thermal printing."""
    from PIL import Image

    if border < 0:
        raise ValueError("border must be >= 0")
    matrix = encode_qr_matrix(data, ecc=ecc)
    n = len(matrix)
    total_mods = n + 2 * border
    scale = max(1, size // total_mods)

    base = Image.new("L", (total_mods, total_mods), 255)
    pix = base.load()
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                pix[c + border, r + border] = 0

    if scale > 1:
        return base.resize((total_mods * scale, total_mods * scale), Image.NEAREST)
    return base
