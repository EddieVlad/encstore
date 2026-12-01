import itertools
import os

import pytest

from encstore.coordinator.strategies import erasure_codec


def test_reconstruct_from_any_k_shards():
    data = os.urandom(1000)
    shards = erasure_codec.encode(data, k=3, m=2)
    assert len(shards) == 5
    for combo in itertools.combinations(range(5), 3):
        subset = {i: shards[i] for i in combo}
        assert erasure_codec.decode(subset, 3, 2, len(data)) == data


def test_fails_with_fewer_than_k():
    shards = erasure_codec.encode(b"hello world hello", k=3, m=2)
    with pytest.raises(ValueError):
        erasure_codec.decode({0: shards[0], 1: shards[1]}, 3, 2, 17)


def test_overhead():
    data = b"x" * 300
    shards = erasure_codec.encode(data, k=3, m=2)
    assert sum(len(s) for s in shards) == 500  # 1.667x
