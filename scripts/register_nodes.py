#!/usr/bin/env python3
"""Register the 5 local storage nodes with the coordinator.

This replaces the bash/curl loop in the guide with one command that works
the same on Windows, macOS, and Linux:

    python scripts/register_nodes.py

What it does, in plain words:
  1. Waits until the coordinator (the manager) answers, so you do not have
     to guess how long Docker needs to start.
  2. Tells the coordinator where the 5 storage nodes (the shelves) are and
     which zone each one belongs to: n1, n2 in z1; n3, n4 in z2; n5 in z3.
  3. Prints the coordinator's health report so you can see all 5 nodes.

Uses only the Python standard library, so it runs even before
`pip install -e .` has finished.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

# Node id, URL as seen from inside the Docker network, and zone.
# These match deploy/docker-compose.yml (services node1..node5).
NODES = [
    ("n1", "http://node1:8001", "z1"),
    ("n2", "http://node2:8001", "z1"),
    ("n3", "http://node3:8001", "z2"),
    ("n4", "http://node4:8001", "z2"),
    ("n5", "http://node5:8001", "z3"),
]


def _request(method: str, url: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode() or "{}")


def wait_for_coordinator(base_url: str, timeout_s: float) -> dict:
    """Poll /admin/health until the coordinator answers or time runs out."""
    deadline = time.monotonic() + timeout_s
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return _request("GET", f"{base_url}/admin/health")
        except (urllib.error.URLError, OSError) as exc:  # not up yet
            last_error = exc
            time.sleep(2)
    raise SystemExit(
        f"Could not reach the coordinator at {base_url} after {timeout_s:.0f}s.\n"
        "Check that Docker Desktop is running and that this finished without errors:\n"
        "  docker compose -f deploy/docker-compose.yml up -d --build\n"
        "  docker compose -f deploy/docker-compose.yml ps\n"
        f"(last error: {last_error})"
    )


def register_all(base_url: str) -> dict:
    for node_id, url, zone in NODES:
        result = _request(
            "POST", f"{base_url}/admin/nodes",
            {"node_id": node_id, "url": url, "zone": zone},
        )
        print(f"registered {result.get('added', node_id)}  ({url}, zone {zone})")
    return _request("GET", f"{base_url}/admin/health")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000",
                        help="coordinator address (default: http://localhost:8000)")
    parser.add_argument("--timeout", type=float, default=90,
                        help="seconds to wait for the coordinator (default: 90)")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")

    print(f"Waiting for the coordinator at {base_url} ...")
    wait_for_coordinator(base_url, args.timeout)
    print("Coordinator is up. Registering the 5 storage nodes ...")
    try:
        health = register_all(base_url)
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"The coordinator answered with an error (HTTP {exc.code}) while "
            "registering nodes.\nCheck its logs with:\n"
            "  docker compose -f deploy/docker-compose.yml logs coordinator\n"
            "Then run this script again — registering twice is safe."
        ) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(
            f"Lost contact with the coordinator at {base_url} ({exc}).\n"
            "Check that Docker is still running, then run this script again."
        ) from exc

    nodes = health.get("nodes", [])
    print(f"\nDone. The coordinator now knows {len(nodes)} node(s):")
    for node in nodes:
        print(f"  {node.get('node_id')}  zone={node.get('zone')}  "
              f"status={node.get('status')}  url={node.get('url')}")
    if len(nodes) < len(NODES):
        print("\nWarning: fewer than 5 nodes are registered. "
              "Check `docker compose -f deploy/docker-compose.yml ps`.")
        return 1
    print("\nNext step in the guide: create a user and upload a file (Step 6.5).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
