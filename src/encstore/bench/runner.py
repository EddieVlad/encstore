"""Benchmark runner. Logs every request; never hand-edit raw results.

Example (local):
  python -m encstore.bench.runner --coordinator http://localhost:8000 --mode replication --scenario S0 --files 50
Fault injection is driven separately (see bench/faults/docker_driver.py and
docs/experiments.md) so fault timestamps can be overlaid on the results.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import time
from pathlib import Path

from encstore.client.api import EncStoreClient
from .metrics import availability, bootstrap_ci, latency_summary
from .workload import generate_dataset


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def run(coordinator: str, mode: str, scenario: str, n_files: int, seed: int, out_root: str) -> Path:
    rng = random.Random(seed)
    run_id = f"{scenario}-{mode}-{int(time.time())}"
    out = Path(out_root) / run_id
    out.mkdir(parents=True, exist_ok=True)
    config = {"scenario": scenario, "mode": mode, "n_files": n_files, "seed": seed, "coordinator": coordinator, "git_commit": git_commit()}
    (out / "config.json").write_text(json.dumps(config, indent=2))

    client = EncStoreClient(coordinator)
    user = f"bench-{run_id}"
    client.register(user, "bench-password", iterations=10_000)
    client.login(user, "bench-password")

    events: list[dict] = []
    ids: list[str] = []
    dataset = generate_dataset(n_files, seed)
    for name, data in dataset:
        t0 = time.monotonic()
        ok, err = True, ""
        try:
            ids.append(client.upload_bytes(name, data, mode=mode))
        except Exception as exc:  # noqa: BLE001 - bench records failures
            ok, err = False, type(exc).__name__
        events.append({"ts": time.time(), "op": "upload", "mode": mode, "size": len(data), "ok": ok, "error": err, "latency_s": time.monotonic() - t0, "integrity_failure": False})

    for _ in range(n_files * 2):
        op = rng.choices(["download", "search"], weights=[0.85, 0.15])[0]
        t0 = time.monotonic()
        ok, err, integrity = True, "", False
        try:
            if op == "download" and ids:
                client.download(rng.choice(ids))
            else:
                client.search("cloud")
        except Exception as exc:  # noqa: BLE001
            ok, err = False, type(exc).__name__
            integrity = "integrity_failure" in str(exc)
        events.append({"ts": time.time(), "op": op, "mode": mode, "size": 0, "ok": ok, "error": err, "latency_s": time.monotonic() - t0, "integrity_failure": integrity})

    (out / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    lat = [e["latency_s"] for e in events if e["ok"]]
    summary = {"config": config, "latency": latency_summary(lat), "median_ci95": bootstrap_ci(lat), "availability": availability(events), "sha256_events": hashlib.sha256((out / "events.jsonl").read_bytes()).hexdigest()}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--coordinator", default="http://localhost:8000")
    ap.add_argument("--mode", choices=["replication", "erasure"], default="replication")
    ap.add_argument("--scenario", default="S0")
    ap.add_argument("--files", type=int, default=50)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="results/raw")
    args = ap.parse_args()
    print(run(args.coordinator, args.mode, args.scenario, args.files, args.seed, args.out))
