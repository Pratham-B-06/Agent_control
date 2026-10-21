import pytest

from backend.engine import Engine
from backend.workers import SUPPORT, BILLING


@pytest.fixture
def engine():
    return Engine(":memory:")


def run_to_idle(engine, run_id, max_steps=100):
    """Step until the scenario schedule and queue are exhausted or the run halts."""
    for _ in range(max_steps):
        snap = engine.step(run_id)
        r = snap["run"]
        if r["status"] in ("stopped", "capped") or r["idle"]:
            return snap
    raise AssertionError("run did not settle")


def pump(engine, run_id, sub_id):
    """Simulate re-delivery of worker evaluations (an 'unchanged tick')."""
    engine.runtime[run_id]["queue"].append((SUPPORT, sub_id))
    engine.runtime[run_id]["queue"].append((BILLING, sub_id))
    engine._drain_queue(run_id)
    engine.conn.commit()
