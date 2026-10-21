"""Tests for the demo presentation layers (block explainability, A/B comparison).

These sit over the existing engine; they add no new business rules.
"""

from backend.detector import EVIDENCE_AWARE, UNPROTECTED
from tests.conftest import run_to_idle


def test_block_carries_explanation(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    inc = snap["incidents"][0]
    ex = inc["explanation"]
    assert ex is not None
    assert ex["field"] == "access_status"
    assert ex["threshold"] == 3
    assert ex["reached"] == 3
    assert ex["evidence_revision"] == 1
    # The committed alternating chain that led here: restore then suspend.
    assert [c["action"] for c in ex["committed_chain"]] == ["restore_access", "suspend_access"]
    assert ex["candidate"]["action"] == "restore_access"
    assert len(ex["reasons"]) >= 3


def test_same_seed_both_modes_isolated(engine):
    """The A/B comparison runs the same seed in two modes; runs stay isolated (SPEC 7)."""
    unprot = engine.create_run(UNPROTECTED, "A", cap=8)
    prot = engine.create_run(EVIDENCE_AWARE, "A", cap=8, threshold=3)
    u = run_to_idle(engine, unprot)
    p = run_to_idle(engine, prot)
    assert u["notifications"]["worker"] == 8 and len(u["incidents"]) == 0
    assert p["notifications"]["worker"] == 2 and len(p["incidents"]) == 1
