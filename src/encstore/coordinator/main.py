from __future__ import annotations

import base64
import hashlib
import os
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from encstore.common.checksums import sha256_hex
from encstore.common.config import Settings
from encstore.common.hashring import HashRing, NodeInfo
from .db import DB
from .pool import HttpNodePool
from .repair import nodes_by_id, repair_all, strategy_for


class RegisterIn(BaseModel):
    user_id: str
    kdf_salt_b64: str
    kdf_iters: int
    auth_key_b64: str


class LoginIn(BaseModel):
    user_id: str
    auth_key_b64: str


class FileIn(BaseModel):
    file_id: str
    enc_name_b64: str
    enc_meta_b64: str
    tokens: list[str] = []
    blob_b64: str


class SearchIn(BaseModel):
    token: str


class NodeIn(BaseModel):
    node_id: str
    url: str
    zone: str


def _auth_hash(server_salt: bytes, auth_key: bytes) -> str:
    return hashlib.sha256(server_salt + auth_key).hexdigest()


def create_app(database_url: str | None = None, pool=None) -> FastAPI:
    settings = Settings()
    db = DB(database_url or settings.database_url)
    node_pool = pool or HttpNodePool(settings.node_timeout_s)
    sessions: dict[str, str] = {}
    app = FastAPI(title="encstore-coordinator")
    app.state.db, app.state.pool = db, node_pool

    @app.get("/")
    async def root():
        return RedirectResponse("/ui/")

    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():
        app.mount("/ui", StaticFiles(directory=static_dir, html=True), name="ui")

    def current_user(authorization: str | None = Header(default=None)) -> str:
        token = (authorization or "").removeprefix("Bearer ").strip()
        user_id = sessions.get(token)
        if not user_id:
            raise HTTPException(401, "invalid session")
        return user_id

    @app.post("/v1/auth/register")
    async def register(body: RegisterIn):
        if db.get_user(body.user_id):
            raise HTTPException(409, "user exists")
        server_salt = os.urandom(16)
        auth_key = base64.b64decode(body.auth_key_b64)
        db.create_user(body.user_id, base64.b64decode(body.kdf_salt_b64), body.kdf_iters, _auth_hash(server_salt, auth_key), server_salt)
        return {"user_id": body.user_id}

    @app.get("/v1/auth/params/{user_id}")
    async def params(user_id: str):
        user = db.get_user(user_id)
        if not user:
            raise HTTPException(404, "user not found")
        return {"kdf_salt_b64": base64.b64encode(user["kdf_salt"]).decode(), "kdf_iters": user["kdf_iters"]}

    @app.post("/v1/auth/login")
    async def login(body: LoginIn):
        user = db.get_user(body.user_id)
        if not user or _auth_hash(user["server_salt"], base64.b64decode(body.auth_key_b64)) != user["auth_hash"]:
            raise HTTPException(401, "bad credentials")
        token = secrets.token_urlsafe(32)
        sessions[token] = body.user_id
        return {"session_token": token}

    @app.post("/v1/files")
    async def upload(body: FileIn, request: Request, user_id: str = Depends(current_user)):
        blob = base64.b64decode(body.blob_b64)
        if len(blob) > settings.max_file_bytes:
            raise HTTPException(413, "file too large")
        mode = request.headers.get("x-storage-mode", settings.default_mode)
        if mode not in ("replication", "erasure"):
            raise HTTPException(400, "invalid storage mode")
        params = {"k": 3, "m": 2} if mode == "erasure" else {"r": 3, "w": 2}
        strategy = strategy_for(mode, params)
        nodes = nodes_by_id(db)
        ring = HashRing(list(nodes.values()))
        count = strategy.min_units_for_read() + (params.get("m", 0) if mode == "erasure" else 0) if mode == "erasure" else params["r"]
        targets = ring.select(body.file_id, count)
        if len(targets) < strategy.write_quorum():
            raise HTTPException(503, "not enough up nodes")
        try:
            result = await strategy.write(body.file_id, blob, targets, node_pool)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        db.create_file(
            file_id=body.file_id, owner_id=user_id,
            enc_name=base64.b64decode(body.enc_name_b64), enc_meta=base64.b64decode(body.enc_meta_b64),
            size_cipher=len(blob), checksum_cipher=sha256_hex(blob), mode=mode, params=params, state=result.state,
        )
        db.save_placements(result.placements)
        db.add_index(user_id, body.tokens, body.file_id)
        return {"file_id": body.file_id, "mode": mode, "acks": result.acks, "state": result.state}

    @app.get("/v1/files/{file_id}")
    async def download(file_id: str, user_id: str = Depends(current_user)):
        f = db.get_file(file_id)
        if not f or f["owner_id"] != user_id:
            raise HTTPException(404, "file not found")
        strategy = strategy_for(f["mode"], f["params"])
        try:
            blob = await strategy.read(file_id, db.get_placements(file_id), nodes_by_id(db), node_pool, f["checksum_cipher"])
        except Exception as exc:
            raise HTTPException(503, str(exc)) from exc
        return {
            "file_id": file_id,
            "enc_name_b64": base64.b64encode(f["enc_name"]).decode(),
            "enc_meta_b64": base64.b64encode(f["enc_meta"]).decode(),
            "blob_b64": base64.b64encode(blob).decode(),
        }

    @app.get("/v1/files")
    async def list_files(user_id: str = Depends(current_user)):
        return [
            {"file_id": f["file_id"], "enc_name_b64": base64.b64encode(f["enc_name"]).decode(), "size_cipher": f["size_cipher"], "mode": f["mode"], "state": f["state"]}
            for f in db.list_files(user_id)
        ]

    @app.delete("/v1/files/{file_id}")
    async def delete_file(file_id: str, user_id: str = Depends(current_user)):
        f = db.get_file(file_id)
        if not f or f["owner_id"] != user_id:
            raise HTTPException(404, "file not found")
        nodes = nodes_by_id(db)
        for p in db.get_placements(file_id):
            node = nodes.get(p.node_id)
            if node:
                suffix = "s" if f["mode"] == "erasure" else "r"
                await node_pool.delete(node, f"{file_id}.{suffix}{p.unit_idx}")
        db.delete_file(file_id)
        return {"deleted": True}

    @app.post("/v1/search")
    async def search(body: SearchIn, user_id: str = Depends(current_user)):
        return [
            {"file_id": f["file_id"], "enc_name_b64": base64.b64encode(f["enc_name"]).decode(), "enc_meta_b64": base64.b64encode(f["enc_meta"]).decode()}
            for f in db.search(user_id, body.token)
        ]

    @app.get("/admin/nodes")
    async def admin_nodes():
        return db.list_nodes()

    @app.post("/admin/nodes")
    async def add_node(body: NodeIn):
        db.upsert_node(body.node_id, body.url, body.zone)
        return {"added": body.node_id}

    @app.delete("/admin/nodes/{node_id}")
    async def remove_node(node_id: str):
        db.set_node_status(node_id, "removed")
        return {"removed": node_id}

    @app.get("/admin/ring")
    async def ring():
        return HashRing(list(nodes_by_id(db).values())).summary()

    @app.post("/admin/repair/run")
    async def run_repair():
        return await repair_all(db, node_pool, trigger="manual")

    @app.get("/admin/health")
    async def health():
        return {"status": "up", "nodes": db.list_nodes()}

    return app


app = create_app()
