from __future__ import annotations

import httpx

from encstore.common.checksums import sha256_hex
from encstore.common.hashring import NodeInfo


class HttpNodePool:
    def __init__(self, timeout_s: float = 2.0):
        self.timeout_s = timeout_s

    async def put(self, node: NodeInfo, key: str, data: bytes) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                r = await client.put(f"{node.url}/blobs/{key}", content=data, headers={"x-checksum": sha256_hex(data)})
                return r.status_code == 200
        except Exception:
            return False

    async def get(self, node: NodeInfo, key: str) -> bytes | None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                r = await client.get(f"{node.url}/blobs/{key}")
                return r.content if r.status_code == 200 else None
        except Exception:
            return None

    async def delete(self, node: NodeInfo, key: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                r = await client.delete(f"{node.url}/blobs/{key}")
                return r.status_code == 200
        except Exception:
            return False

    async def health(self, node: NodeInfo) -> dict | None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                r = await client.get(f"{node.url}/health")
                return r.json() if r.status_code == 200 else None
        except Exception:
            return None


class FakeNodePool:
    """In-memory pool for unit/integration tests. Set down={node_id} to inject failures."""

    def __init__(self):
        self.data: dict[tuple[str, str], bytes] = {}
        self.down: set[str] = set()

    async def put(self, node: NodeInfo, key: str, data: bytes) -> bool:
        if node.node_id in self.down:
            return False
        self.data[(node.node_id, key)] = data
        return True

    async def get(self, node: NodeInfo, key: str) -> bytes | None:
        if node.node_id in self.down:
            return None
        return self.data.get((node.node_id, key))

    async def delete(self, node: NodeInfo, key: str) -> bool:
        return self.data.pop((node.node_id, key), None) is not None

    async def health(self, node: NodeInfo) -> dict | None:
        if node.node_id in self.down:
            return None
        used = sum(len(data) for (node_id, _key), data in self.data.items() if node_id == node.node_id)
        return {"status": "up", "zone": node.zone, "used_bytes": used, "node_id": node.node_id}
