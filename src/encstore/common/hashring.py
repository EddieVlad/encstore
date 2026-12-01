from __future__ import annotations

import bisect
import hashlib
from dataclasses import dataclass


def hash_int(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


@dataclass(frozen=True)
class NodeInfo:
    node_id: str
    zone: str
    url: str = ""
    status: str = "up"
    vnodes: int = 128


class HashRing:
    """Consistent hash ring with virtual nodes and zone-aware selection."""

    def __init__(self, nodes: list[NodeInfo]):
        self.nodes = {n.node_id: n for n in nodes if n.status == "up"}
        points: list[tuple[int, str]] = []
        for node in self.nodes.values():
            for i in range(node.vnodes):
                points.append((hash_int(f"{node.node_id}#{i}"), node.node_id))
        points.sort()
        self._points = points
        self._positions = [p for p, _ in points]

    def walk(self, key: str):
        if not self._points:
            return
        start = bisect.bisect_left(self._positions, hash_int(key)) % len(self._points)
        seen: set[str] = set()
        for offset in range(len(self._points)):
            _, node_id = self._points[(start + offset) % len(self._points)]
            if node_id not in seen:
                seen.add(node_id)
                yield self.nodes[node_id]
                if len(seen) == len(self.nodes):
                    return

    def select(self, key: str, count: int) -> list[NodeInfo]:
        """First pass: distinct zones. Second pass: fill with any unused node."""
        ordered = list(self.walk(key))
        chosen: list[NodeInfo] = []
        zones: set[str] = set()
        for node in ordered:
            if node.zone not in zones:
                chosen.append(node)
                zones.add(node.zone)
                if len(chosen) == count:
                    return chosen
        for node in ordered:
            if node not in chosen:
                chosen.append(node)
                if len(chosen) == count:
                    break
        return chosen

    def summary(self) -> dict:
        return {
            "nodes": [
                {"node_id": n.node_id, "zone": n.zone, "url": n.url, "status": n.status}
                for n in self.nodes.values()
            ],
            "vnodes_total": len(self._points),
        }
