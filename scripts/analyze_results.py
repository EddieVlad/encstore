#!/usr/bin/env python3
"""Turn EncStore raw benchmark results into report-ready tables.

Reads every run under results/raw/ plus the automation manifest
(results/automated_manifest.jsonl, when present) and writes:

  results/analysis/run_summary.csv          one row per benchmark run
  results/analysis/aggregate_summary.csv    one row per scenario + mode
  results/analysis/comparisons.csv          replication vs erasure tests
  results/analysis/report.md                readable summary for the report
  results/analysis/*.png                    charts (if matplotlib is installed)

Usage:
    python scripts/analyze_results.py

Install chart/statistics extras with:
    pip install -e ".[analysis]"
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100) * (len(ordered) - 1)))))
    return ordered[idx]


def median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def load_manifest(path: Path) -> dict[str, dict]:
    records: dict[str, dict] = {}
    if not path.exists():
        return records
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        result_dir = record.get("result_dir")
        if result_dir:
            records[Path(result_dir).name] = record
    return records


def repair_stats(record: dict | None) -> dict:
    if not record:
        return {}
    repair = record.get("repair") or record.get("repair_after_return") or {}
    return {
        "repair_files_checked": repair.get("files_checked", ""),
        "repair_units": repair.get("units_repaired", ""),
        "repair_bytes_read": repair.get("bytes_read", ""),
        "repair_bytes_written": repair.get("bytes_written", ""),
        "repair_seconds": repair.get("seconds", ""),
        "fault_nodes": ",".join(record.get("fault_nodes", [])),
    }


def summarise_run(run_dir: Path, manifest: dict[str, dict]) -> dict | None:
    summary_path = run_dir / "summary.json"
    events_path = run_dir / "events.jsonl"
    if not summary_path.exists() or not events_path.exists():
        return None
    summary = json.loads(summary_path.read_text())
    config = summary.get("config", {})
    events = [json.loads(line) for line in events_path.read_text().splitlines() if line.strip()]
    if not events:
        return None

    row: dict = {
        "run_id": run_dir.name,
        "scenario": config.get("scenario", ""),
        "mode": config.get("mode", ""),
        "seed": config.get("seed", ""),
        "n_files": config.get("n_files", ""),
        "total_ops": len(events),
        "successful_ops": sum(1 for e in events if e["ok"]),
        "integrity_failures": sum(1 for e in events if e.get("integrity_failure")),
    }
    row["success_rate"] = row["successful_ops"] / row["total_ops"]

    for op in ["upload", "download", "search"]:
        op_events = [e for e in events if e["op"] == op]
        ok_events = [e for e in op_events if e["ok"]]
        row[f"{op}_total"] = len(op_events)
        row[f"{op}_success_rate"] = (len(ok_events) / len(op_events)) if op_events else ""
        latencies = [float(e["latency_s"]) for e in ok_events]
        row[f"{op}_median_ms"] = median(latencies) * 1000 if latencies else ""
        row[f"{op}_p95_ms"] = percentile(latencies, 95) * 1000 if latencies else ""

    latencies = [float(e["latency_s"]) for e in events if e["ok"]]
    row["median_ms"] = median(latencies) * 1000
    row["p95_ms"] = percentile(latencies, 95) * 1000
    row["p99_ms"] = percentile(latencies, 99) * 1000
    row.update(repair_stats(manifest.get(run_dir.name)))
    return row


def mann_whitney_p(a: list[float], b: list[float]) -> float | None:
    """Two-sided Mann-Whitney U p-value, normal approximation with tie correction."""
    if len(a) < 2 or len(b) < 2:
        return None
    combined = sorted([(value, 0) for value in a] + [(value, 1) for value in b])
    ranks: list[float] = []
    tie_sizes: list[int] = []
    i = 0
    while i < len(combined):
        j = i
        while j + 1 < len(combined) and combined[j + 1][0] == combined[i][0]:
            j += 1
        average_rank = (i + j) / 2 + 1
        ranks.extend([average_rank] * (j - i + 1))
        if j > i:
            tie_sizes.append(j - i + 1)
        i = j + 1
    rank_sum_a = sum(rank for rank, (_, group) in zip(ranks, combined) if group == 0)
    n_a, n_b = len(a), len(b)
    u_a = rank_sum_a - n_a * (n_a + 1) / 2
    u = min(u_a, n_a * n_b - u_a)
    mean_u = n_a * n_b / 2
    n = n_a + n_b
    tie_term = sum(t ** 3 - t for t in tie_sizes)
    variance = (n_a * n_b / 12) * ((n + 1) - tie_term / (n * (n - 1)))
    if variance <= 0:
        return None
    z = (u - mean_u) / math.sqrt(variance)
    return math.erfc(abs(z) / math.sqrt(2))


def aggregate(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    groups: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for row in rows:
        groups[(row["scenario"], row["mode"])].append(row)

    aggregates: list[dict] = []
    for (scenario, mode), group in sorted(groups.items()):
        def values(key: str) -> list[float]:
            return [float(r[key]) for r in group if r.get(key) not in ("", None)]

        aggregates.append({
            "scenario": scenario,
            "mode": mode,
            "runs": len(group),
            "median_success_rate": median(values("success_rate")),
            "median_upload_success_rate": median(values("upload_success_rate")),
            "median_download_success_rate": median(values("download_success_rate")),
            "median_latency_ms": median(values("median_ms")),
            "median_p95_ms": median(values("p95_ms")),
            "median_download_ms": median(values("download_median_ms")),
            "median_repair_bytes_read": median(values("repair_bytes_read")),
            "median_repair_seconds": median(values("repair_seconds")),
            "total_integrity_failures": sum(int(r["integrity_failures"]) for r in group),
        })

    comparisons: list[dict] = []
    scenarios = sorted({row["scenario"] for row in rows})
    for scenario in scenarios:
        rep = [r for r in rows if r["scenario"] == scenario and r["mode"] == "replication"]
        era = [r for r in rows if r["scenario"] == scenario and r["mode"] == "erasure"]
        if not rep or not era:
            continue
        comparisons.append({
            "scenario": scenario,
            "replication_runs": len(rep),
            "erasure_runs": len(era),
            "median_latency_replication_ms": median([float(r["median_ms"]) for r in rep]),
            "median_latency_erasure_ms": median([float(r["median_ms"]) for r in era]),
            "latency_mann_whitney_p": mann_whitney_p(
                [float(r["median_ms"]) for r in rep],
                [float(r["median_ms"]) for r in era],
            ),
            "success_rate_replication": median([float(r["success_rate"]) for r in rep]),
            "success_rate_erasure": median([float(r["success_rate"]) for r in era]),
            "success_mann_whitney_p": mann_whitney_p(
                [float(r["success_rate"]) for r in rep],
                [float(r["success_rate"]) for r in era],
            ),
        })
    return aggregates, comparisons


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("")
        return
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def fmt(value: object, digits: int = 3) -> str:
    if value in ("", None):
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_report(path: Path, aggregates: list[dict], comparisons: list[dict],
                 charts: list[str]) -> None:
    lines = [
        "# EncStore results summary",
        "",
        "Generated from raw benchmark runs. Latency values are milliseconds.",
        "",
        "## Aggregate results by scenario and mode",
        "",
        "| Scenario | Mode | Runs | Success rate | Upload success | Download success | Median latency | Median p95 | Repair bytes read | Integrity failures |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in aggregates:
        lines.append(
            f"| {row['scenario']} | {row['mode']} | {row['runs']} | "
            f"{fmt(row['median_success_rate'])} | {fmt(row['median_upload_success_rate'])} | "
            f"{fmt(row['median_download_success_rate'])} | {fmt(row['median_latency_ms'], 1)} | "
            f"{fmt(row['median_p95_ms'], 1)} | {fmt(row['median_repair_bytes_read'], 0)} | "
            f"{row['total_integrity_failures']} |"
        )
    lines += [
        "",
        "## Replication vs erasure comparisons",
        "",
        "| Scenario | Replication median ms | Erasure median ms | Latency p-value | Replication success | Erasure success | Success p-value |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in comparisons:
        lines.append(
            f"| {row['scenario']} | {fmt(row['median_latency_replication_ms'], 1)} | "
            f"{fmt(row['median_latency_erasure_ms'], 1)} | {fmt(row['latency_mann_whitney_p'], 4)} | "
            f"{fmt(row['success_rate_replication'])} | {fmt(row['success_rate_erasure'])} | "
            f"{fmt(row['success_mann_whitney_p'], 4)} |"
        )
    lines += [
        "",
        "P-values need at least 2 runs per mode and are most meaningful with the planned repetitions.",
        "",
        "## Charts",
        "",
    ]
    if charts:
        lines += [f"- `{chart}`" for chart in charts]
    else:
        lines.append("No charts generated. Install analysis extras with `pip install -e \".[analysis]\"`, then rerun this script.")
    path.write_text("\n".join(lines) + "\n")


def make_charts(out_dir: Path, aggregates: list[dict]) -> list[str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return []

    scenarios = sorted({row["scenario"] for row in aggregates})
    charts: list[str] = []
    metrics = [
        ("median_success_rate", "Median success rate", "success_rate.png"),
        ("median_latency_ms", "Median latency (ms)", "median_latency.png"),
        ("median_p95_ms", "Median p95 latency (ms)", "p95_latency.png"),
        ("median_repair_bytes_read", "Median repair bytes read", "repair_bytes.png"),
    ]
    for key, title, filename in metrics:
        fig, ax = plt.subplots(figsize=(8, 4.5))
        width = 0.38
        x = list(range(len(scenarios)))
        for offset, mode in [(-width / 2, "replication"), (width / 2, "erasure")]:
            values = []
            for scenario in scenarios:
                match = [r for r in aggregates if r["scenario"] == scenario and r["mode"] == mode]
                values.append(float(match[0][key]) if match and match[0][key] != "" else 0)
            ax.bar([i + offset for i in x], values, width=width, label=mode)
        ax.set_xticks(x, scenarios)
        ax.set_title(title)
        ax.legend()
        fig.tight_layout()
        fig.savefig(out_dir / filename, dpi=160)
        plt.close(fig)
        charts.append(filename)
    return charts


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyse EncStore benchmark results")
    parser.add_argument("--raw", default="results/raw")
    parser.add_argument("--manifest", default="results/automated_manifest.jsonl")
    parser.add_argument("--out", default="results/analysis")
    args = parser.parse_args()

    raw_dir = (ROOT / args.raw) if not Path(args.raw).is_absolute() else Path(args.raw)
    manifest_path = (ROOT / args.manifest) if not Path(args.manifest).is_absolute() else Path(args.manifest)
    out_dir = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(manifest_path)
    rows = []
    for run_dir in sorted(raw_dir.iterdir()) if raw_dir.exists() else []:
        if run_dir.is_dir():
            row = summarise_run(run_dir, manifest)
            if row:
                rows.append(row)
    if not rows:
        raise SystemExit(f"No completed benchmark runs found under {raw_dir}")

    aggregates, comparisons = aggregate(rows)
    write_csv(out_dir / "run_summary.csv", rows)
    write_csv(out_dir / "aggregate_summary.csv", aggregates)
    write_csv(out_dir / "comparisons.csv", comparisons)
    charts = make_charts(out_dir, aggregates)
    write_report(out_dir / "report.md", aggregates, comparisons, charts)
    print(f"Analysed {len(rows)} run(s). Outputs written to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
