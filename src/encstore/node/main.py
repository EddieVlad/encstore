from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException, Request, Response

from .store import BlobStore


def create_app(store_dir: str | None = None, node_id: str | None = None, zone: str | None = None) -> FastAPI:
    store = BlobStore(store_dir or os.getenv("NODE_DATA_DIR", "./node-data"))
    nid = node_id or os.getenv("NODE_ID", "n1")
    zn = zone or os.getenv("NODE_ZONE", "z1")
    app = FastAPI(title=f"encstore-node-{nid}")

    @app.get("/health")
    async def health():
        return {"status": "up", "zone": zn, "used_bytes": store.used_bytes(), "node_id": nid}

    @app.put("/blobs/{key}")
    async def put_blob(key: str, request: Request):
        data = await request.body()
        try:
            checksum = store.put(key, data, request.headers.get("x-checksum"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"key": key, "size": len(data), "checksum": checksum}

    @app.get("/blobs/{key}")
    async def get_blob(key: str):
        data = store.get(key)
        if data is None:
            raise HTTPException(404, "not found")
        return Response(data, media_type="application/octet-stream")

    @app.head("/blobs/{key}")
    async def head_blob(key: str):
        info = store.head(key)
        if info is None:
            raise HTTPException(404, "not found")
        return Response(headers={"x-checksum": info["checksum"], "content-length": str(info["size"])})

    @app.delete("/blobs/{key}")
    async def delete_blob(key: str):
        return {"deleted": store.delete(key)}

    @app.get("/blobs")
    async def list_blobs():
        return store.list()

    return app


app = create_app()
