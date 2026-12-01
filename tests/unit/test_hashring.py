from encstore.bench.ring_sim import movement_fraction
from encstore.common.hashring import HashRing, NodeInfo

NODES = [NodeInfo("n1", "z1"), NodeInfo("n2", "z1"), NodeInfo("n3", "z2"), NodeInfo("n4", "z2"), NodeInfo("n5", "z3")]


def test_zone_aware_three_replicas_distinct_zones():
    ring = HashRing(NODES)
    for i in range(200):
        chosen = ring.select(f"file{i}", 3)
        assert len({n.zone for n in chosen}) == 3


def test_balance_roughly_even():
    ring = HashRing(NODES)
    counts = {n.node_id: 0 for n in NODES}
    for i in range(5000):
        counts[next(ring.walk(f"file{i}")).node_id] += 1
    for count in counts.values():
        assert 700 < count < 1300


def test_adding_node_moves_about_one_over_n_plus_1():
    frac = movement_fraction(5, 6, keys=5000)
    assert abs(frac - 1 / 6) < 0.04
    assert movement_fraction(5, 6, keys=5000, method="modulo") > 0.6
