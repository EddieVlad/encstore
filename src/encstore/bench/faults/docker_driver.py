"""Docker fault driver. Requires Docker; latency/partition need NET_ADMIN on node containers.

Every action should be timestamp-logged by the caller into events.jsonl so plots
can overlay fault markers. AWS equivalents live in docs/AWS_DEPLOYMENT.md and
must only run with explicit human approval and an --i-understand-costs flag.
"""
from __future__ import annotations

import subprocess
import time


def _run(cmd: list[str]) -> dict:
    result = subprocess.run(cmd, capture_output=True, text=True)
    return {"ts": time.time(), "cmd": cmd, "returncode": result.returncode, "stderr": result.stderr[-500:]}


def crash(container: str) -> dict:
    return _run(["docker", "stop", container])


def restore(container: str) -> dict:
    return _run(["docker", "start", container])


def add_latency(container: str, ms: int) -> dict:
    return _run(["docker", "exec", container, "tc", "qdisc", "add", "dev", "eth0", "root", "netem", "delay", f"{ms}ms"])


def clear_latency(container: str) -> dict:
    return _run(["docker", "exec", container, "tc", "qdisc", "del", "dev", "eth0", "root"])


def wipe(container: str, volume_path: str = "/data") -> dict:
    return _run(["docker", "exec", container, "sh", "-c", f"rm -rf {volume_path}/*"])
