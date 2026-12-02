from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from encstore.common.hashring import NodeInfo


@dataclass
class Placement:
    file_id: str
    unit_idx: int
    node_id: str
    status: str = "ok"  # ok | missing | suspect
    checksum: str = ""


@dataclass
class WriteResult:
    placements: list[Placement]
    acks: int
    state: str  # complete | degraded


@dataclass
class RepairResult:
    bytes_read: int = 0
    bytes_written: int = 0
    units_repaired: int = 0
    duration_s: float = 0.0
    placements: list[Placement] = field(default_factory=list)


class NodePool(Protocol):
    async def put(self, node: NodeInfo, key: str, data: bytes) -> bool: ...
    async def get(self, node: NodeInfo, key: str) -> bytes | None: ...
    async def delete(self, node: NodeInfo, key: str) -> bool: ...


class RedundancyStrategy(Protocol):
    async def write(self, file_id: str, blob: bytes, nodes: list[NodeInfo], pool: NodePool, progress=None) -> WriteResult: ...
    async def read(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str) -> bytes: ...
    async def repair(self, file_id: str, placements: list[Placement], nodes: dict[str, NodeInfo], pool: NodePool, expected_checksum: str, ring) -> RepairResult: ...
    def overhead(self) -> float: ...
    def min_units_for_read(self) -> int: ...
    def write_quorum(self) -> int: ...
