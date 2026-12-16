import os
import time

from gadren.collector import Sampler


def test_live_inventory_without_details():
    sampler = Sampler()
    a = sampler.sample()
    time.sleep(0.03)
    b = sampler.sample()
    assert os.getpid() in b.rows and b.rows[os.getpid()].rss > 0
    assert a.rows[os.getpid()].birth == b.rows[os.getpid()].birth > 0
    assert b.rows[os.getpid()].cpu is not None
    assert not any(p.sealed for p in b.rows.values())


def test_changed_rows_reconstruct_the_full_inventory():
    from gadren.model import difference, reduce_batch

    sampler = Sampler()
    previous = None
    for _ in range(5):
        snapshot = sampler.sample()
        reduced = reduce_batch(
            previous, difference(previous, snapshot, sampler.touched)
        )
        assert reduced == snapshot
        previous = snapshot
        time.sleep(0.025)
