from __future__ import annotations

import random

VOCAB = [f"word{i}" for i in range(500)] + ["cloud", "storage", "failure", "replication", "erasure"]


def make_text(rng: random.Random, size: int) -> bytes:
    # Zipf-like word choice: low indices are much more likely.
    words = []
    total = 0
    while total < size:
        idx = int(rng.paretovariate(1.2)) % len(VOCAB)
        w = VOCAB[idx]
        words.append(w)
        total += len(w) + 1
    return " ".join(words)[:size].encode()


def generate_dataset(n: int = 500, seed: int = 42) -> list[tuple[str, bytes]]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        r = rng.random()
        size = 64 * 1024 if r < 0.5 else (1024 * 1024 if r < 0.9 else 8 * 1024 * 1024)
        out.append((f"file{i}.txt", make_text(rng, size)))
    return out
