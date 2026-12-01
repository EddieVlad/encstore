import pytest

from encstore.common.checksums import sha256_hex
from encstore.common.hashring import HashRing, NodeInfo
from encstore.coordinator.pool import FakeNodePool
from encstore.coordinator.strategies.erasure import ErasureStrategy
from encstore.coordinator.strategies.replication import ReplicationStrategy

NODES = [NodeInfo("n1", "z1"), NodeInfo("n2", "z1"), NodeInfo("n3", "z2"), NodeInfo("n4", "z2"), NodeInfo("n5", "z3")]
BY_ID = {n.node_id: n for n in NODES}
BLOB = b"ciphertext-bytes" * 50


async def test_replication_quorum_and_read_after_two_losses():
    pool = FakeNodePool()
    strategy = ReplicationStrategy()
    targets = HashRing(NODES).select("f1", 3)
    result = await strategy.write("f1", BLOB, targets, pool)
    assert result.state == "complete"
    pool.down = {targets[0].node_id, targets[1].node_id}
    assert await strategy.read("f1", result.placements, BY_ID, pool, sha256_hex(BLOB)) == BLOB


async def test_replication_write_fails_below_quorum():
    pool = FakeNodePool()
    targets = HashRing(NODES).select("f1", 3)
    pool.down = {targets[0].node_id, targets[1].node_id}
    with pytest.raises(RuntimeError):
        await ReplicationStrategy().write("f1", BLOB, targets, pool)


async def test_erasure_read_after_two_losses_and_repair():
    pool = FakeNodePool()
    strategy = ErasureStrategy()
    targets = HashRing(NODES).select("f1", 5)
    result = await strategy.write("f1", BLOB, targets, pool)
    pool.down = {targets[0].node_id, targets[3].node_id}
    assert await strategy.read("f1", result.placements, BY_ID, pool, sha256_hex(BLOB)) == BLOB
    # Repair onto a replacement node: add n6 and drop the down nodes from the ring view.
    alive = [n for n in NODES if n.node_id not in pool.down] + [NodeInfo("n6", "z1")]
    alive_by_id = {n.node_id: n for n in alive}
    placements = [
        p if p.node_id in alive_by_id else type(p)(p.file_id, p.unit_idx, p.node_id, "missing", p.checksum)
        for p in result.placements
    ]
    repair = await strategy.repair("f1", placements, alive_by_id, pool, sha256_hex(BLOB), HashRing(alive))
    assert repair.units_repaired >= 1
    assert repair.bytes_read > 0 and repair.bytes_written > 0
    assert await strategy.read("f1", repair.placements, alive_by_id, pool, sha256_hex(BLOB)) == BLOB
