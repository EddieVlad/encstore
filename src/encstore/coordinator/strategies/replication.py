from __future__ import annotations

import asyncio
import random
import time

from encstore.common.checksums import sha256_hex
from encstore.common.hashring import NodeInfo
from .base import NodePool, Placement, RepairResult, WriteResult


class ReplicationStrategy:
    def __init__(self, r: int = 3, w: int = 2):
        self.r, self.w = r, w

    def overhead(self) -> float:
        return float(self.r)

    def min_units_for_read(self) -> int:
        return 1

    def write_quorum(self) -> int:
        return self.w

    async def write(self, file_id: str, blob: bytes, nodes: list[NodeInfo], pool: NodePool, progress=None) -> WriteResult:
        checksum = sha256_hex(blob)
        targets = nodes[: self.r]

        async def put_one(i: int, node: NodeInfo) -> Placement:
            try:
                result = await pool.put(node, f"{file_id}.r{i}", blob)
                good = result is True
            except Exception:
                good = False
            placement = Placement(file_id, i, node.node_id, "ok" if good else "missing", checksum)
            if progress is not None:
                progress(placement)
            return placement

        placements = await asyncio.gather(*[put_one(i, n) for i, n in enumerate(targets)])
        acks = sum(1 for p in placements if p.status == "ok")
        if acks < self.w:
            raise RuntimeError(f"write quorum not met: {acks}/{self.w} acks")
        return WriteResult(placements, acks, "complete" if acks == self.r else "degraded")

    async def read(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str) -> bytes:
        candidates = [p for p in placements if p.status == "ok" and p.node_id in nodes]
        random.shuffle(candidates)
        for p in candidates:
            data = await pool.get(nodes[p.node_id], f"{file_id}.r{p.unit_idx}")
            if data is not None and sha256_hex(data) == expected_checksum:
                return data
        raise RuntimeError("no healthy replica available")

    async def repair(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str, ring) -> RepairResult:
        start = time.monotonic()
        result = RepairResult(placements=list(placements))
        missing = [p for p in placements if p.status != "ok" or p.node_id not in nodes]
        if not missing:
            return result
        blob = await self.read(file_id, placements, nodes, pool, expected_checksum)
        holders = {p.node_id for p in placements if p.status == "ok"}
        for p in missing:
            target = None
            for candidate in ring.walk(file_id):
                if candidate.node_id in holders:
                    continue
                if await pool.put(candidate, f"{file_id}.r{p.unit_idx}", blob):
                    target = candidate
                    break
            if target is not None:
                result.bytes_read += len(blob)
                result.bytes_written += len(blob)
                result.units_repaired += 1
                holders.add(target.node_id)
                result.placements = [
                    Placement(x.file_id, x.unit_idx, target.node_id, "ok", x.checksum) if x.unit_idx == p.unit_idx else x
                    for x in result.placements
                ]
        result.duration_s = time.monotonic() - start
        return result
