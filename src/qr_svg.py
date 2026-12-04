"""
Pure-Python zero-dependency ISO/IEC 18004 QR Code SVG Generator.
Supports Byte mode, ECC Level M, Versions 1-10 auto-fit, GF(256) Reed-Solomon,
and standard 8-mask penalty scoring.
"""

from __future__ import annotations

from typing import List, Tuple
from xml.sax.saxutils import escape as xml_escape

# ISO/IEC 18004 Version 1-10 ECC Level M parameters:
# version -> (total_data_codewords, num_blocks_g1, data_cw_g1, num_blocks_g2, data_cw_g2, ec_cw_per_block, align_coords)
_VERSION_TABLE_M = {
    1: (16, 1, 16, 0, 0, 10, []),
    2: (28, 1, 28, 0, 0, 16, [6, 18]),
    3: (44, 1, 44, 0, 0, 26, [6, 22]),
    4: (64, 2, 32, 0, 0, 18, [6, 26]),
    5: (86, 2, 43, 0, 0, 24, [6, 30]),
    6: (108, 4, 27, 0, 0, 16, [6, 34]),
    7: (124, 4, 31, 0, 0, 18, [6, 22, 38]),
    8: (154, 2, 38, 2, 39, 22, [6, 24, 42]),
    9: (182, 3, 36, 2, 37, 22, [6, 26, 46]),
    10: (216, 4, 43, 1, 44, 26, [6, 28, 50]),
}

_REMAINDER_BITS = {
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

# GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        # Multiply poly by (x - alpha^i) in GF(256)
        factor = [1, _GF_EXP[i]]
        nxt = [0] * (len(poly) + 1)
        for p_idx, p_val in enumerate(poly):
            for f_idx, f_val in enumerate(factor):
                nxt[p_idx + f_idx] ^= _gf_mul(p_val, f_val)
        poly = nxt
    return poly


def _rs_encode(data: List[int], ec_count: int) -> List[int]:
    gen = _rs_generator_poly(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data):]


def _bch_digit(val: int) -> int:
    digit = 0
    while val != 0:
        digit += 1
        val >>= 1
    return digit


def _format_bits_m(mask_id: int) -> int:
    # ECC Level M indicator = 00 -> 5-bit data = (0 << 3) | mask_id
    data = mask_id & 0x07
    d = data << 10
    poly = 0x537  # x^10 + x^8 + x^5 + x^4 + x^2 + x + 1
    while _bch_digit(d) - _bch_digit(poly) >= 0:
        d ^= poly << (_bch_digit(d) - _bch_digit(poly))
    return ((data << 10) | d) ^ 0x5412


def _version_bits(version: int) -> int:
    d = version << 12
    poly = 0x1F25
    while _bch_digit(d) - _bch_digit(poly) >= 0:
        d ^= poly << (_bch_digit(d) - _bch_digit(poly))
    return (version << 12) | d


def _select_version_m(byte_len: int) -> int:
    # Byte mode uses 4-bit mode + 8-bit count (V1-V9) or 16-bit count (V10+) + 4-bit terminator
    for version in range(1, 11):
        total_cw = _VERSION_TABLE_M[version][0]
        count_bits = 8 if version <= 9 else 16
        required_bits = 4 + count_bits + byte_len * 8
        if required_bits <= total_cw * 8:
            return version
    raise ValueError(f"QR payload too long ({byte_len} bytes); max supported for Version 10-M is ~213 bytes")


def _encode_codewords_m(payload: bytes, version: int) -> List[int]:
    total_cw, nb1, dc1, nb2, dc2, ec_per_block, _ = _VERSION_TABLE_M[version]
    count_bits = 8 if version <= 9 else 16

    bits: List[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(payload), count_bits)
    for b in payload:
        push_bits(b, 8)

    max_bits = total_cw * 8
    terminator = min(4, max_bits - len(bits))
    push_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: List[int] = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[i : i + 8]:
            byte_val = (byte_val << 1) | bit
        data_cw.append(byte_val)

    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_cw:
        data_cw.append(pad_cycle[pad_idx % 2])
        pad_idx += 1

    # Split into blocks and compute Reed-Solomon EC blocks
    data_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    offset = 0
    for _ in range(nb1):
        blk = data_cw[offset : offset + dc1]
        offset += dc1
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_per_block))
    for _ in range(nb2):
        blk = data_cw[offset : offset + dc2]
        offset += dc2
        data_blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_per_block))

    interleaved: List[int] = []
    max_dc = max(dc1, dc2)
    for col in range(max_dc):
        for blk in data_blocks:
            if col < len(blk):
                interleaved.append(blk[col])
    for col in range(ec_per_block):
        for ec in ec_blocks:
            interleaved.append(ec[col])

    # Convert to bit stream + remainder bits
    out_bits: List[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            out_bits.append((cw >> shift) & 1)
    out_bits.extend([0] * _REMAINDER_BITS[version])
    return out_bits


def _build_base_matrix(version: int) -> Tuple[List[List[int]], List[List[bool]]]:
    """Return (modules, is_function) where modules[r][c] in {0, 1}."""
    size = 17 + 4 * version
    modules = [[0] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        modules[r][c] = val
        is_func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = top + dr, left + dc
                if 0 <= rr < size and 0 <= cc < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        dark = (
                            dr in (0, 6)
                            or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                        set_func(rr, cc, 1 if dark else 0)
                    else:
                        set_func(rr, cc, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    coords = _VERSION_TABLE_M[version][6]
    for r_center in coords:
        for c_center in coords:
            if is_func[r_center][c_center]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(r_center + dr, c_center + dc, 1 if dark else 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not is_func[6][i]:
            set_func(6, i, val)
        if not is_func[i][6]:
            set_func(i, 6, val)

    # Dark module
    set_func(4 * version + 9, 8, 1)

    # Reserve format info strips (filled after mask selection)
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(size - 8, size):
        is_func[8][i] = True
    for i in range(size - 7, size):
        is_func[i][8] = True

    # Version info for V7+
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = (vbits >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    return modules, is_func


def _place_data_bits(
    modules: List[List[int]], is_func: List[List[bool]], data_bits: List[int]
) -> None:
    size = len(modules)
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    modules[r][c] = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    if mask_id == 7:
        return (((r + c) % 2 + (r * c) % 3) % 2) == 0
    raise ValueError(f"Unknown mask_id: {mask_id}")


def _write_format_info(modules: List[List[int]], mask_id: int) -> None:
    size = len(modules)
    fmt = _format_bits_m(mask_id)
    for i in range(15):
        bit = (fmt >> i) & 1
        # Vertical strip (bit 0 at bottom-left -> bit 14 at (0, 8))
        if i < 6:
            modules[i][8] = bit
        elif i < 8:
            modules[i + 1][8] = bit
        else:
            modules[size - 15 + i][8] = bit

        # Horizontal strip (bit 0 at (8, size-1) -> bit 14 at (8, 0))
        if i < 8:
            modules[8][size - i - 1] = bit
        elif i < 9:
            modules[8][15 - i] = bit
        else:
            modules[8][15 - i - 1] = bit


def _penalty_score(modules: List[List[int]]) -> int:
    size = len(modules)
    score = 0

    # N1: 5+ consecutive modules in a row or column
    for r in range(size):
        run_color = modules[r][0]
        run_len = 1
        for c in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_color = modules[0][c]
        run_len = 1
        for r in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # N2: 2x2 same-color blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = modules[r][c]
            if v == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3

    # N3: finder-like 1:1:3:1:1 patterns
    p1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    p2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(size):
        row = modules[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == p1 or seg == p2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(modules[r + k][c] for k in range(11))
            if seg == p1 or seg == p2:
                score += 40

    # N4: dark ratio balance
    dark_count = sum(sum(row) for row in modules)
    pct = (dark_count * 100) / (size * size)
    prev5 = int(abs(pct - 50) // 5)
    score += prev5 * 10
    return score


def build_qr_matrix(text: str) -> List[List[int]]:
    """Encode UTF-8 text into a 2D QR module matrix (1 = dark, 0 = light)."""
    payload = text.encode("utf-8")
    version = _select_version_m(len(payload))
    data_bits = _encode_codewords_m(payload, version)
    base_modules, is_func = _build_base_matrix(version)
    _place_data_bits(base_modules, is_func, data_bits)

    size = len(base_modules)
    best_score = None
    best_matrix = None

    for mask_id in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_condition(mask_id, r, c):
                    cand[r][c] ^= 1
        _write_format_info(cand, mask_id)
        sc = _penalty_score(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_matrix = cand

    return best_matrix  # type: ignore[return-value]


def render_qr_svg(
    text: str,
    box_size: int = 10,
    border: int = 4,
    dark: str = "#00172E",
    light: str = "#FFFFFF",
) -> str:
    """Render an offline crisp SVG QR code for the given URL or text."""
    matrix = build_qr_matrix(text)
    size = len(matrix)
    total = size + 2 * border
    px_size = total * box_size

    path_parts: List[str] = []
    for r, row in enumerate(matrix):
        y = r + border
        c = 0
        while c < size:
            if row[c]:
                start_c = c
                while c < size and row[c]:
                    c += 1
                run_w = c - start_c
                path_parts.append(f"M{start_c + border},{y}h{run_w}v1h-{run_w}z")
            else:
                c += 1

    path_d = "".join(path_parts)
    safe_title = xml_escape(text)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {total} {total}" width="{px_size}" height="{px_size}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR Code for {safe_title}">'
        f'<rect width="{total}" height="{total}" fill="{xml_escape(light)}"/>'
        f'<path d="{path_d}" fill="{xml_escape(dark)}"/>'
        f"</svg>"
    )


generate_qr_svg = render_qr_svg
