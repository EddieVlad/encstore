from __future__ import annotations

from encstore.common.hashring import HashRing, NodeInfo, hash_int


def movement_fraction(n_before: int, n_after: int, keys: int = 10000, method: str = "consistent") -> float:
    names = [f"file{i}" for i in range(keys)]
    if method == "modulo":
        before = [hash_int(k) % n_before for k in names]
        after = [hash_int(k) % n_after for k in names]
    else:
        ring_b = HashRing([NodeInfo(f"n{i+1}", f"z{(i % 3) + 1}") for i in range(n_before)])
        ring_a = HashRing([NodeInfo(f"n{i+1}", f"z{(i % 3) + 1}") for i in range(n_after)])
        before = [next(ring_b.walk(k)).node_id for k in names]
        after = [next(ring_a.walk(k)).node_id for k in names]
    return sum(1 for a, b in zip(before, after) if a != b) / keys


if __name__ == "__main__":
    for n in (5, 10, 20):
        print(n, "consistent", movement_fraction(n, n + 1), "expected", 1 / (n + 1), "modulo", movement_fraction(n, n + 1, method="modulo"))
