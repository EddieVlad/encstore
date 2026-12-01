"""Systematic Reed-Solomon over GF(256), pure Python.

Sufficient for the project's small parameters (default k=3, m=2) and keeps the
repo runnable without native dependencies. The strategy interface allows
swapping in zfec/reedsolo for larger parameters; see docs/DECISIONS.md.
"""
from __future__ import annotations

# GF(256) with primitive polynomial x^8+x^4+x^3+x^2+1 (0x11d)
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


def gf_mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def gf_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError
    return 0 if a == 0 else _EXP[(_LOG[a] - _LOG[b]) % 255]


def gf_pow(a: int, p: int) -> int:
    return 1 if p == 0 else (0 if a == 0 else _EXP[(_LOG[a] * p) % 255])


def _parity_row(j: int, k: int) -> list[int]:
    return [gf_pow(j + 1, i) for i in range(k)]


def _row_for_shard(idx: int, k: int) -> list[int]:
    if idx < k:
        row = [0] * k
        row[idx] = 1
        return row
    return _parity_row(idx - k, k)


def _invert(matrix: list[list[int]]) -> list[list[int]]:
    n = len(matrix)
    aug = [row[:] + [1 if i == j else 0 for j in range(n)] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if pivot is None:
            raise ValueError("shard set is not decodable")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        inv = gf_div(1, aug[col][col])
        aug[col] = [gf_mul(v, inv) for v in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                factor = aug[r][col]
                aug[r] = [v ^ gf_mul(factor, pv) for v, pv in zip(aug[r], aug[col])]
    return [row[n:] for row in aug]


def encode(data: bytes, k: int = 3, m: int = 2) -> list[bytes]:
    chunk = (len(data) + k - 1) // k or 1
    padded = data.ljust(chunk * k, b"\x00")
    data_shards = [padded[i * chunk : (i + 1) * chunk] for i in range(k)]
    shards = list(data_shards)
    for j in range(m):
        row = _parity_row(j, k)
        parity = bytearray(chunk)
        for pos in range(chunk):
            acc = 0
            for i in range(k):
                acc ^= gf_mul(row[i], data_shards[i][pos])
            parity[pos] = acc
        shards.append(bytes(parity))
    return shards


def decode(shards: dict[int, bytes], k: int, m: int, orig_len: int) -> bytes:
    if len(shards) < k:
        raise ValueError(f"need at least k={k} shards, got {len(shards)}")
    chosen = sorted(shards)[:k]
    inverse = _invert([_row_for_shard(idx, k) for idx in chosen])
    chunk = len(shards[chosen[0]])
    out = bytearray()
    for i in range(k):
        block = bytearray(chunk)
        for pos in range(chunk):
            acc = 0
            for j, idx in enumerate(chosen):
                acc ^= gf_mul(inverse[i][j], shards[idx][pos])
            block[pos] = acc
        out.extend(block)
    return bytes(out[:orig_len])
