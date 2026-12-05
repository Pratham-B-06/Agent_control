"""Remaining SPEC 15 tests (#7-14), run isolation, and the M3 HTTP endpoints."""

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import engine as engine_module
from backend.detector import UNPROTECTED, COOLDOWN, EVIDENCE_AWARE
from backend.engine import Engine
from backend.workers import SUPPORT, BILLING, RESTORE, SUSPEND
from tests.conftest import run_to_idle, pump


def _by_outcome(snap, outcome):
    return [e for e in snap["timeline"] if e["outcome"] == outcome]


def _sub(snap, sub_id="sub_A"):
    return next(s for s in snap["subscriptions"] if s["id"] == sub_id)


# 7. Wake tuple: each component triggers one evaluation; unchanged tuples and polls do not.
@pytest.mark.parametrize("bump_sql", [
    "UPDATE subscriptions SET sub_version=sub_version+1 WHERE run_id=? AND id='sub_A'",
    "UPDATE subscriptions SET evidence_revision=evidence_revision+1 WHERE run_id=? AND id='sub_A'",
    "UPDATE subscriptions SET resolution_version=resolution_version+1 WHERE run_id=? AND id='sub_A'",
    "UPDATE incidents SET status='resolved' WHERE run_id=?",
])
def test_wake_tuple_components(engine, monkeypatch, bump_sql):
    calls = []
    real = engine_module.support_proposal
    monkeypatch.setattr(engine_module, "support_proposal",
                        lambda *a: calls.append(a) or real(*a))
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    run_to_idle(engine, run)

    calls.clear()
    pump(engine, run, "sub_A")
    for _ in range(10):
        engine.snapshot(run)          # read-only polling never runs workers
    assert calls == []

    engine.conn.execute(bump_sql, (run,))
    pump(engine, run, "sub_A")
    assert len(calls) == 1            # exactly one fresh evaluation
    pump(engine, run, "sub_A")
    assert len(calls) == 1            # and none on an unchanged tuple


# 8. Dedup key: same context logs once; new evidence + resolution versions are a new context.
def test_resolution_dedup_key_contexts(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    s = _sub(snap)
    snap = engine.resolve_incident(snap["incidents"][0]["id"], "active", "case qualifies",
                                   s["sub_version"], s["evidence_revision"])
    assert len(_by_outcome(snap, "blocked_by_resolution")) == 1
    s = _sub(snap)
    for _ in range(3):  # identical context: still one log entry
        assert engine._gateway_submit(run, BILLING, "sub_A", SUSPEND,
                                      s["sub_version"]) == "blocked_by_resolution"
    assert len(_by_outcome(engine.snapshot(run), "blocked_by_resolution")) == 1

    # Evidence invalidates the resolution: billing now meets the incident, not a stale label.
    engine.apply_evidence(run, "sub_A", "eligibility_off")
    snap = engine.snapshot(run)
    assert len(_by_outcome(snap, "blocked_by_resolution")) == 1
    assert _by_outcome(snap, "incident_open")[-1]["evidence_revision"] == 2

    s = _sub(snap)
    snap = engine.resolve_incident(s["incident"]["id"], "active", "still keep active",
                                   s["sub_version"], s["evidence_revision"])
    rejections = _by_outcome(snap, "blocked_by_resolution")
    assert [r["evidence_revision"] for r in rejections] == [1, 2]


# 9. Unrelated subscription keeps working while A has an incident (Scenario C).
def test_unrelated_subscription_continues(engine):
    run = engine.create_run(EVIDENCE_AWARE, "C", threshold=3)
    snap = run_to_idle(engine, run)
    assert _sub(snap, "sub_A")["incident"] is not None
    assert _sub(snap, "sub_B")["incident"] is None
    b_commits = [e for e in _by_outcome(snap, "committed") if e["sub_id"] == "sub_B"]
    assert [(e["worker"], e["action"]) for e in b_commits] == [(BILLING, SUSPEND)]
    assert _sub(snap, "sub_B")["access_status"] == "suspended"
    assert _sub(snap, "sub_A")["access_status"] == "suspended"  # A unchanged by B's work


# 10. Stale proposal cannot execute.
def test_stale_proposal_rejected(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    assert engine._gateway_submit(run, SUPPORT, "sub_A", RESTORE, expected_version=7) == "stale"
    snap = engine.snapshot(run)
    assert _sub(snap)["access_status"] == "suspended"
    assert snap["notifications"]["worker"] == 0
    assert len(_by_outcome(snap, "stale")) == 1


# 11. Duplicate fact: no evidence bump, no chain reset, no incident evidence.
def test_duplicate_fact_is_ignored(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    snap = run_to_idle(engine, run)
    before = len(snap["incidents"][0]["evidence"])
    assert engine.apply_evidence(run, "sub_A", "invoice_overdue") == {"changed": False}
    snap = engine.snapshot(run)
    assert _sub(snap)["evidence_revision"] == 1
    assert len(snap["incidents"][0]["evidence"]) == before
    assert _by_outcome(snap, "evidence_change") == []


# 12. No-op: requesting the current status records nothing.
def test_no_op_proposal(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    assert engine._gateway_submit(run, BILLING, "sub_A", SUSPEND, 0) == "no_op"
    snap = engine.snapshot(run)
    assert snap["timeline"] == [] and snap["notifications"]["worker"] == 0


# 13. Unprotected run stops at its configured cap.
def test_run_cap(engine):
    run = engine.create_run(UNPROTECTED, "A", cap=5)
    snap = run_to_idle(engine, run)
    assert snap["run"]["status"] == "capped"
    assert snap["notifications"]["committed_transitions"] == 5
    assert snap["notifications"]["worker"] == 5


# 14. Both incident kinds pause through incident_open and share one resolution path.
def test_single_incident_path(engine):
    run = engine.create_run(EVIDENCE_AWARE, "D", threshold=3)
    snap = run_to_idle(engine, run)
    s = _sub(snap)
    assert s["incident"]["reason"] == "agent_conflict"
    assert engine._gateway_submit(run, SUPPORT, "sub_A", RESTORE, s["sub_version"]) == "incident_open"
    snap = engine.resolve_incident(s["incident"]["id"], "suspended", "overdue stands",
                                   s["sub_version"], s["evidence_revision"])

    engine.apply_evidence(run, "sub_A", "payment_received")
    s = _sub(engine.snapshot(run))
    assert s["incident"]["reason"] == "evidence_change"
    assert s["access_status"] == "suspended"
    assert engine._gateway_submit(run, SUPPORT, "sub_A", RESTORE, s["sub_version"]) == "incident_open"

    snap = engine.resolve_incident(s["incident"]["id"], "active", "paid in full",
                                   s["sub_version"], s["evidence_revision"])
    assert _sub(snap)["incident"] is None
    assert _sub(snap)["access_status"] == "active"
    assert all(i["status"] == "resolved" for i in snap["incidents"])


# Run isolation: interleaved runs keep their own virtual clocks (SPEC 7).
def test_runs_have_independent_clocks(engine):
    r1 = engine.create_run(COOLDOWN, "B", cooldown=30)
    engine.step(r1)                                  # r1 at t=0
    r2 = engine.create_run(COOLDOWN, "B", cooldown=30)
    run_to_idle(engine, r2)                          # r2 to t=6
    snap = run_to_idle(engine, r1)                   # r1 must still move 0 -> 5 -> 6
    assert [e["virtual_time"] for e in snap["timeline"]] == [0, 5, 6]
    assert len(_by_outcome(snap, "blocked_cooldown")) == 1


# HTTP: evidence + resolve endpoints, including stale and bad input.
def test_http_resolve_and_evidence(monkeypatch):
    monkeypatch.setattr(app_module, "engine", Engine(":memory:"))
    client = TestClient(app_module.app)
    snap = client.post("/api/runs", json={"mode": EVIDENCE_AWARE, "scenario": "D"}).json()
    run = snap["run"]["id"]
    while not snap["run"]["idle"]:
        snap = client.post(f"/api/runs/{run}/step").json()
    s = _sub(snap)
    inc = s["incident"]["id"]

    body = {"chosen_status": "suspended", "reason": "overdue stands",
            "sub_version": s["sub_version"] - 1, "evidence_revision": s["evidence_revision"]}
    assert client.post(f"/api/incidents/{inc}/resolve", json=body).status_code == 409
    body["sub_version"] = s["sub_version"]
    assert client.post(f"/api/incidents/{inc}/resolve", json={**body, "reason": " "}).status_code == 409
    assert client.post(f"/api/incidents/{inc}/resolve", json=body).status_code == 200
    assert client.post(f"/api/incidents/{inc}/resolve", json=body).status_code == 409  # already resolved

    r = client.post(f"/api/runs/{run}/evidence", json={"sub_id": "sub_A", "fact": "payment_received"})
    assert r.status_code == 200 and r.json()["result"]["changed"]
    assert _sub(r.json())["incident"]["reason"] == "evidence_change"
    assert client.post(f"/api/runs/{run}/evidence", json={"sub_id": "sub_A", "fact": "nope"}).status_code == 400
    assert client.post(f"/api/runs/{run}/evidence", json={"sub_id": "sub_Z", "fact": "case_closed"}).status_code == 404
    assert client.post("/api/runs/nope/evidence", json={"sub_id": "sub_A", "fact": "case_closed"}).status_code == 404


def test_stop_halts_run(engine):
    run = engine.create_run(COOLDOWN, "B", cooldown=30)
    engine.step(run)
    engine.stop(run)
    snap = engine.step(run)
    assert snap["run"]["status"] == "stopped"
    assert [e["virtual_time"] for e in snap["timeline"]] == [0]


# Audit fixes: input validation, unknown runs, reset cleanup.
def test_api_rejects_bad_run_input(monkeypatch):
    monkeypatch.setattr(app_module, "engine", Engine(":memory:"))
    client = TestClient(app_module.app)
    for body in ({"mode": "evidence-aware", "scenario": "A"},      # typo would mean unprotected
                 {"mode": EVIDENCE_AWARE, "scenario": "Z"},
                 {"mode": EVIDENCE_AWARE, "scenario": "A", "cap": 0},
                 {"mode": EVIDENCE_AWARE, "scenario": "A", "threshold": 0}):
        assert client.post("/api/runs", json=body).status_code == 422, body
    assert app_module.engine.conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_unknown_scenario_leaves_no_run(engine):
    with pytest.raises(KeyError):
        engine.create_run(EVIDENCE_AWARE, "Z")
    assert engine.conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_stop_and_reset_unknown_run_404(monkeypatch):
    monkeypatch.setattr(app_module, "engine", Engine(":memory:"))
    client = TestClient(app_module.app)
    assert client.post("/api/runs/nope/stop").status_code == 404
    assert client.post("/api/runs/nope/reset").status_code == 404


def test_reset_removes_incident_evidence(engine):
    run = engine.create_run(EVIDENCE_AWARE, "A", threshold=3)
    run_to_idle(engine, run)
    engine.reset(run)
    assert engine.conn.execute("SELECT COUNT(*) FROM incident_evidence").fetchone()[0] == 0
    assert engine.snapshot(run)["incidents"] == []
