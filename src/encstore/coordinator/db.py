from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, MetaData, String, Table, Text, create_engine, delete, insert, select, update

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("user_id", String, primary_key=True),
    Column("kdf_salt", LargeBinary, nullable=False),
    Column("kdf_iters", Integer, nullable=False),
    Column("auth_hash", String, nullable=False),
    Column("server_salt", LargeBinary, nullable=False),
    Column("created_at", DateTime(timezone=True)),
)
files = Table(
    "files", metadata,
    Column("file_id", String, primary_key=True),
    Column("owner_id", String, ForeignKey("users.user_id"), nullable=False),
    Column("enc_name", LargeBinary, nullable=False),
    Column("enc_meta", LargeBinary, nullable=False),
    Column("size_cipher", Integer, nullable=False),
    Column("checksum_cipher", String, nullable=False),
    Column("mode", String, nullable=False),
    Column("params", Text, nullable=False),
    Column("state", String, nullable=False),
    Column("created_at", DateTime(timezone=True)),
)
index_entries = Table(
    "index_entries", metadata,
    Column("owner_id", String, primary_key=True),
    Column("token", String, primary_key=True),
    Column("file_id", String, ForeignKey("files.file_id"), primary_key=True),
)
placements_t = Table(
    "placements", metadata,
    Column("file_id", String, ForeignKey("files.file_id"), primary_key=True),
    Column("unit_idx", Integer, primary_key=True),
    Column("node_id", String, nullable=False),
    Column("status", String, nullable=False),
    Column("checksum", String, nullable=False),
)
nodes_t = Table(
    "nodes", metadata,
    Column("node_id", String, primary_key=True),
    Column("url", String, nullable=False),
    Column("zone", String, nullable=False),
    Column("status", String, nullable=False),
    Column("last_seen", DateTime(timezone=True)),
    Column("vnodes", Integer, nullable=False, default=128),
)
repair_events = Table(
    "repair_events", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("trigger", String),
    Column("units_repaired", Integer),
    Column("bytes_read", Integer),
    Column("bytes_written", Integer),
    Column("mode", String),
)


def _now():
    return datetime.now(timezone.utc)


class DB:
    def __init__(self, url: str):
        self.engine = create_engine(url, future=True)
        metadata.create_all(self.engine)

    # users
    def create_user(self, user_id, kdf_salt: bytes, kdf_iters: int, auth_hash: str, server_salt: bytes):
        with self.engine.begin() as c:
            c.execute(insert(users).values(user_id=user_id, kdf_salt=kdf_salt, kdf_iters=kdf_iters, auth_hash=auth_hash, server_salt=server_salt, created_at=_now()))

    def get_user(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.user_id == user_id)).mappings().first()
            return dict(row) if row else None

    # files / index / placements
    def create_file(self, **kw):
        kw["params"] = json.dumps(kw["params"])
        kw.setdefault("created_at", _now())
        with self.engine.begin() as c:
            c.execute(insert(files).values(**kw))

    def get_file(self, file_id):
        with self.engine.connect() as c:
            row = c.execute(select(files).where(files.c.file_id == file_id)).mappings().first()
            if not row:
                return None
            d = dict(row)
            d["params"] = json.loads(d["params"])
            return d

    def list_files(self, owner_id):
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(files).where(files.c.owner_id == owner_id)).mappings()]

    def set_file_state(self, file_id, state):
        with self.engine.begin() as c:
            c.execute(update(files).where(files.c.file_id == file_id).values(state=state))

    def degraded_files(self):
        with self.engine.connect() as c:
            rows = c.execute(select(files).where(files.c.state != "complete")).mappings()
            out = []
            for r in rows:
                d = dict(r)
                d["params"] = json.loads(d["params"])
                out.append(d)
            return out

    def all_files(self):
        with self.engine.connect() as c:
            rows = c.execute(select(files)).mappings()
            out = []
            for r in rows:
                d = dict(r)
                d["params"] = json.loads(d["params"])
                out.append(d)
            return out

    def add_index(self, owner_id, tokens: list[str], file_id):
        if not tokens:
            return
        with self.engine.begin() as c:
            c.execute(insert(index_entries), [{"owner_id": owner_id, "token": t, "file_id": file_id} for t in tokens])

    def search(self, owner_id, token):
        with self.engine.connect() as c:
            rows = c.execute(
                select(files).join(index_entries, files.c.file_id == index_entries.c.file_id)
                .where(index_entries.c.owner_id == owner_id, index_entries.c.token == token)
            ).mappings()
            return [dict(r) for r in rows]

    def tokens_for_file(self, file_id):
        with self.engine.connect() as c:
            rows = c.execute(select(index_entries.c.token).where(index_entries.c.file_id == file_id)).scalars()
            return list(rows)

    def save_placements(self, placements):
        with self.engine.begin() as c:
            for p in placements:
                c.execute(delete(placements_t).where(placements_t.c.file_id == p.file_id, placements_t.c.unit_idx == p.unit_idx))
                c.execute(insert(placements_t).values(file_id=p.file_id, unit_idx=p.unit_idx, node_id=p.node_id, status=p.status, checksum=p.checksum))

    def get_placements(self, file_id):
        from .strategies.base import Placement

        with self.engine.connect() as c:
            rows = c.execute(select(placements_t).where(placements_t.c.file_id == file_id)).mappings()
            return [Placement(r["file_id"], r["unit_idx"], r["node_id"], r["status"], r["checksum"]) for r in rows]

    def delete_file(self, file_id):
        with self.engine.begin() as c:
            c.execute(delete(index_entries).where(index_entries.c.file_id == file_id))
            c.execute(delete(placements_t).where(placements_t.c.file_id == file_id))
            c.execute(delete(files).where(files.c.file_id == file_id))

    # nodes / repair
    def upsert_node(self, node_id, url, zone, status="up", vnodes=128):
        with self.engine.begin() as c:
            c.execute(delete(nodes_t).where(nodes_t.c.node_id == node_id))
            c.execute(insert(nodes_t).values(node_id=node_id, url=url, zone=zone, status=status, last_seen=_now(), vnodes=vnodes))

    def set_node_status(self, node_id, status):
        with self.engine.begin() as c:
            c.execute(update(nodes_t).where(nodes_t.c.node_id == node_id).values(status=status, last_seen=_now()))

    def list_nodes(self):
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(nodes_t)).mappings()]

    def log_repair(self, trigger, units, bytes_read, bytes_written, mode):
        with self.engine.begin() as c:
            c.execute(insert(repair_events).values(started_at=_now(), finished_at=_now(), trigger=trigger, units_repaired=units, bytes_read=bytes_read, bytes_written=bytes_written, mode=mode))
