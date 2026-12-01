from __future__ import annotations

import re
from pathlib import Path

from encstore.common.checksums import sha256_hex

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


class BlobStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if not _SAFE.match(key):
            raise ValueError("invalid blob key")
        return self.root / key

    def put(self, key: str, data: bytes, checksum: str | None = None) -> str:
        actual = sha256_hex(data)
        if checksum and checksum != actual:
            raise ValueError("checksum mismatch")
        self._path(key).write_bytes(data)
        return actual

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.exists() else None

    def head(self, key: str) -> dict | None:
        data = self.get(key)
        return None if data is None else {"key": key, "size": len(data), "checksum": sha256_hex(data)}

    def delete(self, key: str) -> bool:
        path = self._path(key)
        if path.exists():
            path.unlink()
            return True
        return False

    def list(self) -> list[dict]:
        return [self.head(p.name) for p in sorted(self.root.iterdir()) if p.is_file()]  # type: ignore[misc]

    def used_bytes(self) -> int:
        return sum(p.stat().st_size for p in self.root.iterdir() if p.is_file())
