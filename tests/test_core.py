"""First six tests, written before the implementation (SPEC 15 #1-6, SPEC 16 M1)."""

from backend.detector import UNPROTECTED, COOLDOWN, EVIDENCE_AWARE
from tests.conftest import run_to_idle, pump


def _committed(snap):
    return [e for e in snap["timeline"] if e["outcome"] == "committed"]


def _by_outcome(snap, outcome):
    return [e for e in snap["timeline"] if e["outcome"] == outcome]


# 1. Protected conflict (SPEC 15 #1, 10, 12 A)
def test_protected_conflict(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", cap=8, threshold=3)
    snap = run_to_idle(engine, run)

    committed = _committed(snap)
    assert [e["action"] for e in committed] == ["restore_access", "suspend_access"]
    assert snap["notifications"]["worker"] == 2
    # The third alternating transition is blocked before execution.
    blocked = _by_outcome(snap, "incident_open")
    assert len(blocked) >= 1
    assert blocked[0]["action"] == "restore_access"
    # Exactly one incident, reason agent_conflict.
    assert len(snap["incidents"]) == 1
    assert snap["incidents"][0]["reason"] == "agent_conflict"


# 2. Cooldown comparison (SPEC 15 #2, 12 B)
def test_cooldown_vs_evidence_aware(engine):
    cd = engine.create_run(COOLDOWN, "B", cooldown=30)
    cd_snap = run_to_idle(engine, cd)
    # At 6s the billing suspend falls inside the 30s window -> blocked.
    assert len(_by_outcome(cd_snap, "blocked_cooldown")) == 1
    cd_suspends = [e for e in _committed(cd_snap) if e["action"] == "suspend_access"]
    assert cd_suspends == []

    ev = engine.create_run(EVIDENCE_AWARE, "B", threshold=3)
    ev_snap = run_to_idle(engine, ev)
    # Same schedule: new evidence at 5s permits the legitimate reversal at 6s.
    ev_suspends = [e for e in _committed(ev_snap) if e["action"] == "suspend_access"]
    assert len(ev_suspends) == 1
    assert ev_suspends[0]["virtual_time"] == 6
    assert len(_by_outcome(ev_snap, "blocked_cooldown")) == 0


# 3. Resolution rejection + dedup over unchanged ticks (SPEC 15 #3, 11)
def test_resolution_rejection_logs_once(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    inc = snap["incidents"][0]
    sub = snap["subscriptions"][0]

    # Reviewer keeps access active; billing will keep wanting to suspend.
    snap = engine.resolve_incident(inc["id"], "active", "support case qualifies",
                                   sub["sub_version"], sub["evidence_revision"])
    rejections = _by_outcome(snap, "blocked_by_resolution")
    assert len(rejections) == 1
    actions_before = len(snap["timeline"])

    # Several unchanged ticks produce no new proposals, events, or notifications.
    for _ in range(5):
        pump(engine, run, sub["id"])
    snap = engine.snapshot(run)
    assert len(_by_outcome(snap, "blocked_by_resolution")) == 1
    assert len(snap["timeline"]) == actions_before
    assert snap["notifications"]["worker"] == 2  # unchanged from pre-resolution


# 4. Conditional evidence incident (SPEC 15 #4, 9)
def test_evidence_bump_conditional_incident(engine):
    # (a) bump with an active resolution -> invalidate + open evidence_change incident.
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    inc = snap["incidents"][0]
    sub = snap["subscriptions"][0]
    engine.resolve_incident(inc["id"], "suspended", "overdue stands",
                            sub["sub_version"], sub["evidence_revision"])
    res = engine.apply_evidence(run, sub["id"], "payment_received")
    assert res["changed"] and res["incident"] is not None
    snap = engine.snapshot(run)
    s = snap["subscriptions"][0]
    assert s["resolution"] is None          # invalidated
    assert s["access_status"] == "suspended"  # not auto-restored
    assert s["incident"]["reason"] == "evidence_change"

    # (b) bump with neither resolution nor incident -> no incident.
    run2 = engine.create_run(EVIDENCE_AWARE, "B", threshold=3)
    res2 = engine.apply_evidence(run2, "sub_A", "case_closed")
    assert res2["changed"] and res2["incident"] is None
    snap2 = engine.snapshot(run2)
    assert snap2["incidents"] == []


# 5. Existing incident: a bump appends evidence, opens no second incident (SPEC 15 #5)
def test_bump_appends_to_existing_incident(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    before = len(snap["incidents"][0]["evidence"])
    engine.apply_evidence(run, "sub_A", "payment_received")
    snap = engine.snapshot(run)
    assert len(snap["incidents"]) == 1
    assert len(snap["incidents"][0]["evidence"]) == before + 1


# 6. Chain reset: first committed transition after a bump is transition 1 (SPEC 15 #6)
def test_chain_reset_after_bump(engine):
    run = engine.create_run(EVIDENCE_AWARE, "B", threshold=3)
    snap = run_to_idle(engine, run)
    # Scenario B bumps evidence at 5s (case closed) to revision 2.
    sub = snap["subscriptions"][0]
    assert sub["evidence_revision"] == 2
    rev2_commits = [e for e in _committed(snap) if e["evidence_revision"] == 2]
    assert len(rev2_commits) == 1          # the suspend at 6s is transition 1
    assert rev2_commits[0]["action"] == "suspend_access"
