from __future__ import annotations

import asyncio
import json
import struct
import time

from encstore.common.checksums import sha256_hex
from encstore.common.hashring import NodeInfo
from . import erasure_codec
from .base import NodePool, Placement, RepairResult, WriteResult


def pack_shard(file_id: str, idx: int, k: int, m: int, orig_len: int, shard: bytes) -> bytes:
    header = json.dumps(
        {"file_id": file_id, "idx": idx, "k": k, "m": m, "orig_len": orig_len, "checksum": sha256_hex(shard)}
    ).encode()
    return struct.pack(">I", len(header)) + header + shard


def unpack_shard(payload: bytes) -> tuple[dict, bytes]:
    (hlen,) = struct.unpack(">I", payload[:4])
    header = json.loads(payload[4 : 4 + hlen])
    shard = payload[4 + hlen :]
    if sha256_hex(shard) != header["checksum"]:
        raise ValueError("shard checksum mismatch")
    return header, shard


class ErasureStrategy:
    def __init__(self, k: int = 3, m: int = 2, read_fanout: int | None = None):
        self.k, self.m = k, m
        self.read_fanout = read_fanout

    def overhead(self) -> float:
        return (self.k + self.m) / self.k

    def min_units_for_read(self) -> int:
        return self.k

    def write_quorum(self) -> int:
        return self.k + 1

    async def write(self, file_id: str, blob: bytes, nodes: list[NodeInfo], pool: NodePool, progress=None) -> WriteResult:
        shards = erasure_codec.encode(blob, self.k, self.m)
        targets = nodes[: self.k + self.m]
        payloads = [pack_shard(file_id, i, self.k, self.m, len(blob), s) for i, s in enumerate(shards)]

        async def put_one(i: int, node: NodeInfo, payload: bytes) -> Placement:
            try:
                result = await pool.put(node, f"{file_id}.s{i}", payload)
                good = result is True
            except Exception:
                good = False
            placement = Placement(file_id, i, node.node_id, "ok" if good else "missing", sha256_hex(payload))
            if progress is not None:
                progress(placement)
            return placement

        placements = await asyncio.gather(*[put_one(i, n, p) for i, (n, p) in enumerate(zip(targets, payloads))])
        acks = sum(1 for p in placements if p.status == "ok")
        if acks < self.write_quorum():
            raise RuntimeError(f"write quorum not met: {acks}/{self.write_quorum()} acks")
        return WriteResult(placements, acks, "complete" if acks == len(targets) else "degraded")

    async def _fetch_shards(self, file_id, placements, nodes, pool) -> tuple[dict[int, bytes], int, int]:
        candidates = [p for p in placements if p.node_id in nodes]
        if self.read_fanout:
            candidates = candidates[: self.read_fanout]
        payloads = await asyncio.gather(
            *[pool.get(nodes[p.node_id], f"{file_id}.s{p.unit_idx}") for p in candidates],
            return_exceptions=True,
        )
        shards, orig_len, bytes_read = {}, 0, 0
        for p, payload in zip(candidates, payloads):
            if not isinstance(payload, (bytes, bytearray)):
                continue
            try:
                header, shard = unpack_shard(bytes(payload))
            except Exception:
                continue
            shards[p.unit_idx] = shard
            orig_len = header["orig_len"]
            bytes_read += len(payload)
        return shards, orig_len, bytes_read

    async def read(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str) -> bytes:
        shards, orig_len, _ = await self._fetch_shards(file_id, placements, nodes, pool)
        blob = erasure_codec.decode(shards, self.k, self.m, orig_len)
        if sha256_hex(blob) != expected_checksum:
            raise RuntimeError("reconstructed blob checksum mismatch")
        return blob

    async def repair(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str, ring) -> RepairResult:
        start = time.monotonic()
        result = RepairResult(placements=list(placements))
        missing = [p for p in placements if p.status != "ok" or p.node_id not in nodes]
        if not missing:
            return result
        shards, orig_len, bytes_read = await self._fetch_shards(file_id, placements, nodes, pool)
        blob = erasure_codec.decode(shards, self.k, self.m, orig_len)
        if sha256_hex(blob) != expected_checksum:
            raise RuntimeError("reconstructed blob checksum mismatch")
        encoded = erasure_codec.encode(blob, self.k, self.m)
        holders = {p.node_id for p in placements if p.status == "ok"}
        for p in missing:
            payload = pack_shard(file_id, p.unit_idx, self.k, self.m, len(blob), encoded[p.unit_idx])
            target = None
            for candidate in ring.walk(file_id):
                if candidate.node_id in holders:
                    continue
                if await pool.put(candidate, f"{file_id}.s{p.unit_idx}", payload):
                    target = candidate
                    break
            if target is not None:
                result.bytes_read += bytes_read
                result.bytes_written += len(payload)
                result.units_repaired += 1
                holders.add(target.node_id)
                result.placements = [
                    Placement(x.file_id, x.unit_idx, target.node_id, "ok", sha256_hex(payload)) if x.unit_idx == p.unit_idx else x
                    for x in result.placements
                ]
        result.duration_s = time.monotonic() - start
        return result
