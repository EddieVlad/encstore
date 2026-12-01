#!/usr/bin/env python3
"""Automated EncStore experiment runner.

This script replaces the manual two-Terminal-tab process. For each run it:

  1. Optionally resets the local Docker environment to a clean state.
  2. Starts the benchmark.
  3. Injects the scenario fault after a fixed delay and records the time.
  4. Waits for the benchmark to finish.
  5. Runs repair and records repair time and traffic.
  6. Restores the nodes.
  7. Appends one JSON record to results/automated_manifest.jsonl.

Examples:
    python scripts/run_experiments.py --dry-run
    python scripts/run_experiments.py --scenarios S0 --modes replication --reps 1 --files 50
    python scripts/run_experiments.py --scenarios S0,S1,S2,S3,S4 --modes replication,erasure --reps 10 --files 200

Warning: the default clean reset runs `docker compose down -v`, which deletes
the local EncStore Docker volumes (test data only). Use --no-reset to keep
the current local data, but then repair statistics include older files and
are less suitable for formal comparisons.

S9 (add a sixth node) is intentionally not automated here because the local
Compose file defines five storage nodes. The ring simulation covers the
elasticity hypothesis separately.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", "deploy/docker-compose.yml"]
COORDINATOR = "http://localhost:8000"
SERVICES = ["node1", "node2", "node3", "node4", "node5"]
ZONES = {"z1": ["node1", "node2"], "z2": ["node3", "node4"], "z3": ["node5"]}
SUPPORTED = {"S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"}


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    if check and result.returncode != 0:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(cmd)}")
    return result


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run_cmd([*COMPOSE, *args], check=check)


def post_repair() -> tuple[dict, float]:
    req = urllib.request.Request(
        f"{COORDINATOR}/admin/repair/run", data=b"", method="POST"
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as resp:
        stats = json.loads(resp.read().decode() or "{}")
    return stats, time.monotonic() - t0


def reset_environment(build: bool) -> None:
    print("\nResetting local EncStore Docker environment (test data only)...")
    compose("down", "-v", check=False)
    up_args = ["up", "-d"]
    if build:
        up_args.append("--build")
    compose(*up_args)
    run_cmd([sys.executable, "scripts/register_nodes.py"])


def choose_nodes(scenario: str, seed: int) -> list[str]:
    rng = random.Random(f"{seed}-{scenario}")
    if scenario == "S0":
        return []
    if scenario in {"S1", "S5", "S7", "S8"}:
        return rng.sample(SERVICES, 1)
    if scenario == "S2":
        return rng.sample(SERVICES, 2)
    if scenario == "S3":
        return rng.sample(SERVICES, 3)
    if scenario == "S4":
        zone = rng.choice(["z1", "z2"])
        return list(ZONES[zone])
    if scenario == "S6":
        return rng.sample(SERVICES, 2)
    return []


def container_id(service: str) -> str:
    result = compose("ps", "-q", service)
    cid = result.stdout.strip().splitlines()[0].strip()
    if not cid:
        raise RuntimeError(f"No container found for service {service}")
    return cid


def container_network(cid: str) -> str:
    result = run_cmd(
        ["docker", "inspect", "-f",
         "{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}", cid]
    )
    return result.stdout.strip()


def container_data_volume(cid: str) -> str:
    result = run_cmd(
        ["docker", "inspect", "-f",
         '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}',
         cid]
    )
    return result.stdout.strip()


def inject_fault(scenario: str, nodes: list[str]) -> list[dict]:
    actions: list[dict] = []
    if scenario == "S0" or not nodes:
        return actions

    if scenario in {"S1", "S2", "S3", "S4", "S7", "S8"}:
        ts = time.time()
        compose("stop", *nodes)
        actions.append({"action": "stop", "nodes": nodes, "ts": ts})
    elif scenario == "S5":
        node = nodes[0]
        ts = time.time()
        compose("exec", "-T", node, "tc", "qdisc", "add", "dev", "eth0",
                "root", "netem", "delay", "100ms")
        actions.append({"action": "latency_100ms", "nodes": [node], "ts": ts})
    elif scenario == "S6":
        node = nodes[0]
        cid = container_id(node)
        network = container_network(cid)
        ts = time.time()
        run_cmd(["docker", "network", "disconnect", network, cid])
        actions.append({"action": "partition", "nodes": [node],
                        "network": network, "ts": ts})
    return actions


def escalate_fault(scenario: str, nodes: list[str], actions: list[dict]) -> None:
    """Second-stage fault for S5/S6, applied 20s after the first stage."""
    if scenario == "S5" and nodes:
        node = nodes[0]
        ts = time.time()
        compose("exec", "-T", node, "tc", "qdisc", "change", "dev", "eth0",
                "root", "netem", "delay", "300ms", check=False)
        actions.append({"action": "latency_300ms", "nodes": [node], "ts": ts})
    elif scenario == "S6" and len(nodes) > 1:
        node = nodes[1]
        cid = container_id(node)
        network = container_network(cid)
        ts = time.time()
        run_cmd(["docker", "network", "disconnect", network, cid], check=False)
        actions.append({"action": "partition", "nodes": [node],
                        "network": network, "ts": ts})


def restore(scenario: str, nodes: list[str], actions: list[dict]) -> list[dict]:
    restored: list[dict] = []
    if scenario in {"S1", "S2", "S3", "S4", "S7"} and nodes:
        compose("start", *nodes, check=False)
        restored.append({"action": "start", "nodes": nodes, "ts": time.time()})
    elif scenario == "S5" and nodes:
        compose("exec", "-T", nodes[0], "tc", "qdisc", "del", "dev", "eth0",
                "root", check=False)
        restored.append({"action": "clear_latency", "nodes": nodes,
                         "ts": time.time()})
    elif scenario == "S6":
        for action in actions:
            if action.get("action") != "partition":
                continue
            for node in action["nodes"]:
                cid = container_id(node)
                run_cmd(["docker", "network", "connect", action["network"], cid],
                        check=False)
                restored.append({"action": "reconnect", "nodes": [node],
                                 "ts": time.time()})
    return restored


def replace_with_empty_node(node: str) -> dict:
    """S8: remove the lost node's container and volume, start an empty one."""
    cid = container_id(node)
    volume = container_data_volume(cid)
    compose("stop", node, check=False)
    compose("rm", "-f", node, check=False)
    if volume:
        run_cmd(["docker", "volume", "rm", volume], check=False)
    compose("up", "-d", node)
    return {"action": "empty_replacement", "nodes": [node],
            "removed_volume": volume, "ts": time.time()}


def summarise_result(result_dir: Path) -> dict:
    summary = json.loads((result_dir / "summary.json").read_text())
    events = [json.loads(line) for line in
              (result_dir / "events.jsonl").read_text().splitlines() if line.strip()]
    counts = collections.Counter((e["op"], bool(e["ok"])) for e in events)
    return {
        "latency": summary.get("latency", {}),
        "median_ci95": summary.get("median_ci95"),
        "op_counts": {f"{op}:{'ok' if ok else 'failed'}": n
                      for (op, ok), n in sorted(counts.items())},
        "integrity_failures": sum(1 for e in events if e.get("integrity_failure")),
        "total_ops": len(events),
        "successful_ops": sum(1 for e in events if e["ok"]),
    }


def run_one(scenario: str, mode: str, rep: int, args: argparse.Namespace,
            first_run: bool) -> dict:
    seed = args.seed_base + rep
    nodes = choose_nodes(scenario, seed)
    record: dict = {
        "scenario": scenario,
        "mode": mode,
        "rep": rep,
        "seed": seed,
        "files": args.files,
        "fault_nodes": nodes,
        "fault_delay_s": args.fault_delay,
        "reset": not args.no_reset,
        "started_at": time.time(),
        "fault_actions": [],
    }
    print(f"\n=== {scenario} {mode} rep {rep} seed {seed} fault_nodes={nodes} ===")

    if not args.no_reset:
        reset_environment(build=args.build_first and first_run)

    bench_cmd = [sys.executable, "-m", "encstore.bench.runner",
                 "--mode", mode, "--scenario", scenario,
                 "--files", str(args.files), "--seed", str(seed)]
    print("+", " ".join(bench_cmd), flush=True)
    proc = subprocess.Popen(bench_cmd, cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    if scenario != "S0":
        time.sleep(args.fault_delay)
        if proc.poll() is None:
            record["fault_actions"] = inject_fault(scenario, nodes)
            if scenario in {"S5", "S6"}:
                time.sleep(20)
                if proc.poll() is None:
                    escalate_fault(scenario, nodes, record["fault_actions"])
        else:
            record["fault_actions"] = [{"action": "not_injected_bench_finished"}]
            print("Warning: benchmark finished before the fault delay elapsed.")

    stdout, _ = proc.communicate()
    print(stdout.strip())
    record["bench_returncode"] = proc.returncode
    result_lines = [line.strip() for line in stdout.splitlines()
                    if line.strip().startswith("results/raw/")]
    if proc.returncode != 0 or not result_lines:
        record["error"] = "benchmark_failed"
        record["finished_at"] = time.time()
        restore(scenario, nodes, record["fault_actions"])
        return record

    result_dir = ROOT / result_lines[-1]
    record["result_dir"] = str(result_dir.relative_to(ROOT))
    record.update(summarise_result(result_dir))

    if scenario == "S7":
        stats, seconds = post_repair()
        record["repair_while_down"] = {**stats, "seconds": seconds}
        record["restore_actions"] = restore(scenario, nodes, record["fault_actions"])
        stats, seconds = post_repair()
        record["repair_after_return"] = {**stats, "seconds": seconds}
    elif scenario == "S8":
        record["replacement"] = replace_with_empty_node(nodes[0])
        stats, seconds = post_repair()
        record["repair"] = {**stats, "seconds": seconds}
    else:
        stats, seconds = post_repair()
        record["repair"] = {**stats, "seconds": seconds}
        record["restore_actions"] = restore(scenario, nodes, record["fault_actions"])

    record["finished_at"] = time.time()
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="Automated EncStore experiments")
    parser.add_argument("--scenarios", default="S0,S1,S2,S3,S4")
    parser.add_argument("--modes", default="replication,erasure")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--files", type=int, default=200)
    parser.add_argument("--fault-delay", type=float, default=10)
    parser.add_argument("--seed-base", type=int, default=42)
    parser.add_argument("--no-reset", action="store_true",
                        help="keep current Docker data instead of resetting per run")
    parser.add_argument("--build-first", action="store_true",
                        help="rebuild images on the first reset")
    parser.add_argument("--manifest", default="results/automated_manifest.jsonl")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the run plan without touching Docker")
    args = parser.parse_args()

    scenarios = [s.strip().upper() for s in args.scenarios.split(",") if s.strip()]
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    unsupported = [s for s in scenarios if s not in SUPPORTED]
    if unsupported:
        raise SystemExit(
            f"Unsupported scenario(s): {', '.join(unsupported)}. "
            "This script supports S0-S8. S9 elasticity is covered by the ring simulation."
        )
    for mode in modes:
        if mode not in {"replication", "erasure"}:
            raise SystemExit(f"Unknown mode: {mode}")

    plan = [(s, m, rep) for s in scenarios for m in modes
            for rep in range(1, args.reps + 1)]
    print(f"Planned runs: {len(plan)}")
    for scenario, mode, rep in plan:
        seed = args.seed_base + rep
        print(f"  {scenario} {mode} rep {rep} seed {seed} "
              f"fault_nodes={choose_nodes(scenario, seed)}")
    if args.dry_run:
        print("Dry run only. No Docker commands were executed.")
        return 0

    manifest_path = ROOT / args.manifest
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("a", encoding="utf-8") as manifest:
        for index, (scenario, mode, rep) in enumerate(plan):
            record = run_one(scenario, mode, rep, args, first_run=index == 0)
            manifest.write(json.dumps(record) + "\n")
            manifest.flush()
            print(f"Recorded {scenario} {mode} rep {rep}: "
                  f"{record.get('successful_ops')}/{record.get('total_ops')} ops ok")

    print(f"\nDone. Manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
