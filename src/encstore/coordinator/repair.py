from __future__ import annotations

from encstore.common.checksums import sha256_hex
from encstore.common.hashring import HashRing, NodeInfo
from .strategies.erasure import ErasureStrategy
from .strategies.replication import ReplicationStrategy


def strategy_for(mode: str, params: dict):
    if mode == "erasure":
        return ErasureStrategy(k=params.get("k", 3), m=params.get("m", 2))
    return ReplicationStrategy(r=params.get("r", 3), w=params.get("w", 2))


def nodes_by_id(db) -> dict[str, NodeInfo]:
    return {
        n["node_id"]: NodeInfo(n["node_id"], n["zone"], n["url"], n["status"], n["vnodes"])
        for n in db.list_nodes()
        if n["status"] == "up"
    }


async def repair_all(db, pool, trigger: str = "manual") -> dict:
    """On-demand health check + repair.

    Probes every recorded unit: a unit is missing if its node is not up, the
    node does not return it, or its checksum does not match. Files with no
    missing units are left complete. This is the simplified health checker
    for this project (see docs/DECISIONS.md); a production system would poll
    in the background and probe with HEAD instead of GET.
    """
    nodes = nodes_by_id(db)
    ring = HashRing(list(nodes.values()))
    totals = {"files_checked": 0, "units_repaired": 0, "bytes_read": 0, "bytes_written": 0}
    for f in db.all_files():
        totals["files_checked"] += 1
        placements = db.get_placements(f["file_id"])
        suffix = "s" if f["mode"] == "erasure" else "r"
        for p in placements:
            node = nodes.get(p.node_id)
            if node is None:
                p.status = "missing"
                continue
            data = await pool.get(node, f"{f['file_id']}.{suffix}{p.unit_idx}")
            if data is None or sha256_hex(data) != p.checksum:
                p.status = "missing"
        if all(p.status == "ok" for p in placements):
            db.set_file_state(f["file_id"], "complete")
            continue
        db.set_file_state(f["file_id"], "degraded")
        strategy = strategy_for(f["mode"], f["params"])
        try:
            result = await strategy.repair(f["file_id"], placements, nodes, pool, f["checksum_cipher"], ring)
        except Exception:
            db.set_file_state(f["file_id"], "lost")
            continue
        if result.units_repaired:
            db.save_placements(result.placements)
            totals["units_repaired"] += result.units_repaired
            totals["bytes_read"] += result.bytes_read
            totals["bytes_written"] += result.bytes_written
            db.log_repair(trigger, result.units_repaired, result.bytes_read, result.bytes_written, f["mode"])
        complete = all(p.status == "ok" for p in result.placements)
        db.set_file_state(f["file_id"], "complete" if complete else "degraded")
    return totals
