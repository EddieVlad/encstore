from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
import time
from contextlib import asynccontextmanager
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


def create_app(
    database_url: str | None = None,
    pool=None,
    auto_repair_enabled: bool | None = None,
    auto_repair_interval_s: float | None = None,
) -> FastAPI:
    settings = Settings()
    db = DB(database_url or settings.database_url)
    node_pool = pool or HttpNodePool(settings.node_timeout_s)
    sessions: dict[str, str] = {}
    upload_progress: dict[str, dict] = {}
    repair_lock = asyncio.Lock()
    auto_repair_state = {
        "enabled": settings.auto_repair_enabled if auto_repair_enabled is None else auto_repair_enabled,
        "interval_s": settings.repair_interval_s if auto_repair_interval_s is None else auto_repair_interval_s,
        "runs": 0,
        "last_result": None,
        "last_error": None,
        "last_run_at": None,
    }

    async def run_repair_once(trigger: str = "manual") -> dict:
        async with repair_lock:
            result = await repair_all(db, node_pool, trigger=trigger)
            auto_repair_state["runs"] += 1
            auto_repair_state["last_result"] = result
            auto_repair_state["last_error"] = None
            auto_repair_state["last_run_at"] = time.time()
            return result

    async def auto_repair_loop() -> None:
        while True:
            await asyncio.sleep(auto_repair_state["interval_s"])
            try:
                await run_repair_once(trigger="auto")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep the demo coordinator alive if one repair pass fails
                auto_repair_state["last_error"] = str(exc)
                auto_repair_state["last_run_at"] = time.time()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(auto_repair_loop()) if auto_repair_state["enabled"] else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="encstore-coordinator", lifespan=lifespan)
    app.state.db, app.state.pool = db, node_pool
    app.state.auto_repair = auto_repair_state
    app.state.run_repair_once = run_repair_once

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

    def unit_label(mode: str, unit_idx: int) -> str:
        return f"Piece {unit_idx + 1}" if mode == "erasure" else f"Copy {unit_idx + 1}"

    def placement_payload(placement, mode: str, nodes: dict[str, NodeInfo]) -> dict:
        node = nodes.get(placement.node_id)
        return {
            "unit_idx": placement.unit_idx,
            "unit_label": unit_label(mode, placement.unit_idx),
            "node_id": placement.node_id,
            "zone": node.zone if node else "unknown",
            "node_status": node.status if node else "unknown",
            "status": placement.status,
            "stored": placement.status == "ok",
        }

    def final_progress_payload(file_id: str, owner_id: str) -> dict:
        f = db.get_file(file_id)
        if not f or f["owner_id"] != owner_id:
            raise HTTPException(404, "file not found")
        nodes = nodes_by_id(db)
        placements = [placement_payload(p, f["mode"], nodes) for p in db.get_placements(file_id)]
        placements.sort(key=lambda p: p["unit_idx"])
        strategy = strategy_for(f["mode"], f["params"])
        return {
            "owner_id": owner_id,
            "file_id": file_id,
            "mode": f["mode"],
            "state": f["state"],
            "acks": sum(1 for p in placements if p["stored"]),
            "required_units": len(placements),
            "write_quorum": strategy.write_quorum(),
            "targets": placements,
            "placements": placements,
        }

    def b64_preview(data: bytes, chars: int = 72) -> str:
        return base64.b64encode(data).decode()[:chars]

    def admin_file_payload(f: dict, nodes: dict[str, NodeInfo]) -> dict:
        placements = [placement_payload(p, f["mode"], nodes) for p in db.get_placements(f["file_id"])]
        placements.sort(key=lambda p: p["unit_idx"])
        tokens = db.tokens_for_file(f["file_id"])
        created_at = f.get("created_at")
        return {
            "file_id": f["file_id"],
            "owner_id": f["owner_id"],
            "mode": f["mode"],
            "state": f["state"],
            "size_cipher": f["size_cipher"],
            "checksum_prefix": f["checksum_cipher"][:16],
            "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
            "token_count": len(tokens),
            "token_prefixes": [t[:12] for t in tokens[:6]],
            "enc_name_preview": b64_preview(f["enc_name"]),
            "enc_meta_preview": b64_preview(f["enc_meta"]),
            "stored_units": sum(1 for p in placements if p["stored"]),
            "required_units": len(placements),
            "placements": placements,
        }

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
        upload_progress[body.file_id] = {
            "owner_id": user_id,
            "file_id": body.file_id,
            "mode": mode,
            "state": "uploading",
            "acks": 0,
            "required_units": len(targets),
            "write_quorum": strategy.write_quorum(),
            "targets": [
                {
                    "unit_idx": i,
                    "unit_label": unit_label(mode, i),
                    "node_id": node.node_id,
                    "zone": node.zone,
                    "node_status": node.status,
                    "status": "uploading",
                    "stored": False,
                }
                for i, node in enumerate(targets)
            ],
            "placements": [],
        }

        def record_progress(placement) -> None:
            entry = upload_progress.get(body.file_id)
            if not entry:
                return
            payload = placement_payload(placement, mode, nodes)
            entry["placements"] = [p for p in entry["placements"] if p["unit_idx"] != placement.unit_idx] + [payload]
            entry["placements"].sort(key=lambda p: p["unit_idx"])
            entry["acks"] = sum(1 for p in entry["placements"] if p["stored"])
            for target in entry["targets"]:
                if target["unit_idx"] == placement.unit_idx:
                    target["status"] = placement.status
                    target["stored"] = placement.status == "ok"

        if len(targets) < strategy.write_quorum():
            upload_progress[body.file_id]["state"] = "failed"
            upload_progress[body.file_id]["error"] = "not enough up nodes"
            raise HTTPException(503, "not enough up nodes")
        try:
            result = await strategy.write(body.file_id, blob, targets, node_pool, progress=record_progress)
        except RuntimeError as exc:
            upload_progress[body.file_id]["state"] = "failed"
            upload_progress[body.file_id]["error"] = str(exc)
            raise HTTPException(503, str(exc)) from exc
        db.create_file(
            file_id=body.file_id, owner_id=user_id,
            enc_name=base64.b64decode(body.enc_name_b64), enc_meta=base64.b64decode(body.enc_meta_b64),
            size_cipher=len(blob), checksum_cipher=sha256_hex(blob), mode=mode, params=params, state=result.state,
        )
        db.save_placements(result.placements)
        db.add_index(user_id, body.tokens, body.file_id)
        final = final_progress_payload(body.file_id, user_id)
        upload_progress[body.file_id] = final
        return final

    @app.get("/v1/uploads/{file_id}/progress")
    async def get_upload_progress(file_id: str, user_id: str = Depends(current_user)):
        entry = upload_progress.get(file_id)
        if entry and entry.get("owner_id") == user_id:
            return entry
        return final_progress_payload(file_id, user_id)

    @app.get("/v1/files/{file_id}/placements")
    async def get_file_placements(file_id: str, user_id: str = Depends(current_user)):
        return final_progress_payload(file_id, user_id)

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

    @app.get("/admin/ui")
    async def admin_ui():
        return RedirectResponse("/ui/admin.html")

    @app.get("/admin/dashboard")
    async def admin_dashboard():
        nodes = nodes_by_id(db)
        files = [admin_file_payload(f, nodes) for f in db.all_files()]
        files.sort(key=lambda f: f["created_at"], reverse=True)
        units_by_node: dict[str, int] = {}
        for f in files:
            for p in f["placements"]:
                if p["stored"]:
                    units_by_node[p["node_id"]] = units_by_node.get(p["node_id"], 0) + 1
        node_rows = []
        for row in sorted(db.list_nodes(), key=lambda n: n["node_id"]):
            node = nodes.get(row["node_id"])
            health = await node_pool.health(node) if node is not None and hasattr(node_pool, "health") else None
            node_rows.append({
                "node_id": row["node_id"],
                "zone": row["zone"],
                "registered_status": row["status"],
                "live_status": "up" if health else "unreachable",
                "used_bytes": health.get("used_bytes") if health else None,
                "stored_units": units_by_node.get(row["node_id"], 0),
            })
        return {
            "summary": {
                "nodes_registered": len(node_rows),
                "nodes_live": sum(1 for n in node_rows if n["live_status"] == "up"),
                "files": len(files),
                "complete_files": sum(1 for f in files if f["state"] == "complete"),
                "degraded_files": sum(1 for f in files if f["state"] != "complete"),
                "ciphertext_bytes": sum(f["size_cipher"] for f in files),
            },
            "nodes": node_rows,
            "files": files,
            "auto_repair": {
                "enabled": auto_repair_state["enabled"],
                "interval_s": auto_repair_state["interval_s"],
                "runs": auto_repair_state["runs"],
                "last_result": auto_repair_state["last_result"],
                "last_error": auto_repair_state["last_error"],
            },
            "note": "Coordinator view shows ciphertext metadata, keyword tokens, checksums, and placements. It has no decryption keys and does not decrypt files.",
        }

    @app.get("/admin/files/{file_id}/ciphertext-preview")
    async def admin_ciphertext_preview(file_id: str):
        f = db.get_file(file_id)
        if not f:
            raise HTTPException(404, "file not found")
        nodes = nodes_by_id(db)
        placements = sorted(db.get_placements(file_id), key=lambda p: p.unit_idx)
        chosen = None
        data = None
        unit_key = ""
        for p in placements:
            node = nodes.get(p.node_id)
            if p.status != "ok" or node is None:
                continue
            suffix = "s" if f["mode"] == "erasure" else "r"
            unit_key = f"{file_id}.{suffix}{p.unit_idx}"
            data = await node_pool.get(node, unit_key)
            if data is not None:
                chosen = p
                break
        if chosen is None or data is None:
            raise HTTPException(503, "no stored ciphertext unit is reachable")
        tokens = db.tokens_for_file(file_id)
        return {
            "file_id": file_id,
            "owner_id": f["owner_id"],
            "mode": f["mode"],
            "state": f["state"],
            "size_cipher": f["size_cipher"],
            "checksum_prefix": f["checksum_cipher"][:16],
            "enc_name_preview": b64_preview(f["enc_name"]),
            "enc_meta_preview": b64_preview(f["enc_meta"]),
            "token_count": len(tokens),
            "token_prefixes": [t[:12] for t in tokens[:6]],
            "unit": placement_payload(chosen, f["mode"], nodes),
            "unit_key": unit_key,
            "unit_size": len(data),
            "unit_checksum": sha256_hex(data),
            "hex_preview": data[:64].hex(),
            "base64_preview": base64.b64encode(data[:96]).decode(),
            "placements": [placement_payload(p, f["mode"], nodes) for p in placements],
            "note": "Preview is from a stored ciphertext unit. The coordinator does not have the user decryption key.",
        }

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
        return await run_repair_once(trigger="manual")

    @app.get("/admin/health")
    async def health():
        return {"status": "up", "nodes": db.list_nodes()}

    return app


app = create_app()
