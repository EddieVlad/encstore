from __future__ import annotations

import random
import statistics


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100) * (len(s) - 1)))))
    return s[idx]


def latency_summary(values: list[float]) -> dict:
    return {
        "n": len(values),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "median": statistics.median(values) if values else 0.0,
    }


def bootstrap_ci(values: list[float], seed: int = 42, reps: int = 2000) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(reps))
    return medians[int(0.025 * reps)], medians[int(0.975 * reps)]


def availability(events: list[dict], window_s: float = 5.0) -> list[dict]:
    """events: dicts with ts (float seconds) and ok (bool)."""
    if not events:
        return []
    start = min(e["ts"] for e in events)
    buckets: dict[int, list[bool]] = {}
    for e in events:
        buckets.setdefault(int((e["ts"] - start) // window_s), []).append(bool(e["ok"]))
    return [
        {"window": i, "availability": sum(v) / len(v), "n": len(v)}
        for i, v in sorted(buckets.items())
    ]
