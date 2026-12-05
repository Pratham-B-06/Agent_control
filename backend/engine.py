"""The simulation engine: runs, event queue, gateway, evidence, incidents (SPEC 5-12).

Sequential, in-process. One SQLite connection guarded by a lock. Workers only
propose; every write goes through `_gateway_submit`. Dashboard reads never run
workers (SPEC 5).
"""

import json
import threading
import uuid
from collections import deque

from . import db, scenarios
from .clock import VirtualClock
from .workers import (
    SUPPORT, BILLING, RESTORE, SUSPEND, INVERSE, TARGET_STATUS,
    support_proposal, billing_proposal,
)
from .detector import (
    UNPROTECTED, COOLDOWN, EVIDENCE_AWARE, DEFAULT_THRESHOLD,
    DEFAULT_COOLDOWN_SECONDS, detector_decision, cooldown_decision,
    alternating_suffix_len,
)

# Supported trusted fact changes -> (table update, evidence text) (SPEC 8).
FACT_LABELS = {
    "payment_received": "Payment received",
    "invoice_overdue": "Invoice became overdue",
    "invoice_voided": "Invoice voided",
    "case_closed": "Support case closed",
    "case_reopened": "Support case reopened",
    "eligibility_on": "Temporary-access eligibility enabled",
    "eligibility_off": "Temporary-access eligibility disabled",
}


class Engine:
    def __init__(self, db_path: str = ":memory:"):
        self.conn = db.connect(db_path)
        self.lock = threading.RLock()
        # Rebound to the active run's own clock by _use(); runs never share time (SPEC 7).
        self.clock = VirtualClock()
        # Per-run in-memory runtime: schedule, pending eval queue, clock, config.
        self.runtime: dict[str, dict] = {}

    # ---- run lifecycle -------------------------------------------------

    def create_run(self, mode, scenario, seed=0, cap=8,
                   threshold=DEFAULT_THRESHOLD, cooldown=DEFAULT_COOLDOWN_SECONDS):
        scenarios.get(scenario)  # raises KeyError before anything is written
        with self.lock:
            run_id = uuid.uuid4().hex[:12]
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT INTO runs (id, mode, scenario, seed, virtual_time, cap, "
                    "threshold, cooldown_secs, status) VALUES (?,?,?,?,0,?,?,?,'ready')",
                    (run_id, mode, scenario, seed, cap, threshold, cooldown),
                )
                self._seed(run_id, scenario)
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
            return run_id

    def _seed(self, run_id, scenario):
        spec = scenarios.get(scenario)
        self.clock = VirtualClock()
        for s in spec["subscriptions"]:
            self.conn.execute(
                "INSERT INTO subscriptions (run_id, id, label, access_status, "
                "sub_version, evidence_revision, resolution_version) "
                "VALUES (?,?,?,?,0,1,0)",
                (run_id, s["id"], s["label"], s["access_status"]),
            )
            self.conn.execute(
                "INSERT INTO support_cases (run_id, sub_id, is_open, eligible) VALUES (?,?,?,?)",
                (run_id, s["id"], int(s["case"]["is_open"]), int(s["case"]["eligible"])),
            )
            self.conn.execute(
                "INSERT INTO invoices (run_id, sub_id, status) VALUES (?,?,?)",
                (run_id, s["id"], s["invoice"]["status"]),
            )
            for worker in (SUPPORT, BILLING):
                self.conn.execute(
                    "INSERT INTO worker_observations (run_id, worker, sub_id, seen) "
                    "VALUES (?,?,?,0)",
                    (run_id, worker, s["id"]),
                )
        self.runtime[run_id] = {
            "auto_cascade": spec["auto_cascade"],
            "schedule": deque(sorted(spec["schedule"], key=lambda x: x[0])),
            "queue": deque(),
            "clock": self.clock,
        }

    def _use(self, run_id):
        """Bind this run's clock; every entry point that touches a run calls this."""
        self.clock = self.runtime[run_id]["clock"]

    def reset(self, run_id):
        """Wipe all mock data for a run and re-seed (SPEC 7, 14)."""
        with self.lock:
            run = self._run(run_id)
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                # Evidence first: it is found through this run's incidents.
                self.conn.execute("DELETE FROM incident_evidence WHERE incident_id IN "
                                  "(SELECT id FROM incidents WHERE run_id=?)", (run_id,))
                for table in ("subscriptions", "support_cases", "invoices",
                              "action_events", "incidents", "resolutions",
                              "worker_observations", "notifications", "rejection_log"):
                    self.conn.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
                self.conn.execute(
                    "UPDATE runs SET status='ready', virtual_time=0 WHERE id=?", (run_id,))
                self._seed(run_id, run["scenario"])
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def stop(self, run_id):
        with self.lock:
            self._run(run_id)
            self.conn.execute(
                "UPDATE runs SET status='stopped' WHERE id=? AND status != 'capped'",
                (run_id,))

    # ---- stepping ------------------------------------------------------

    def step(self, run_id):
        """Advance one scenario time point and drain the resulting evaluations.

        Delivers any already-pending evaluations, then the next scheduled batch,
        then drains cascades. Read-only; never called by the dashboard snapshot.
        """
        with self.lock:
            run = self._run(run_id)
            if run["status"] in ("stopped", "capped"):
                return self.snapshot(run_id)
            rt = self.runtime[run_id]
            self._use(run_id)
            self.conn.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
            if not rt["queue"] and rt["schedule"]:
                self._deliver_schedule_batch(run_id)
            self._drain_queue(run_id)
            self.conn.execute(
                "UPDATE runs SET virtual_time=? WHERE id=?", (self.clock.now, run_id))
            return self.snapshot(run_id)

    def _deliver_schedule_batch(self, run_id):
        rt = self.runtime[run_id]
        if not rt["schedule"]:
            return
        t = rt["schedule"][0][0]
        self.clock.set(t)
        while rt["schedule"] and rt["schedule"][0][0] == t:
            _, item = rt["schedule"].popleft()
            kind = item[0]
            if kind == "eval":
                rt["queue"].append((item[1], item[2]))
            elif kind == "evidence":
                self.apply_evidence(run_id, item[1], item[2], _locked=True)

    def _drain_queue(self, run_id):
        rt = self.runtime[run_id]
        self._use(run_id)
        while rt["queue"]:
            if self._run(run_id)["status"] in ("stopped", "capped"):
                break
            worker, sub_id = rt["queue"].popleft()
            self._evaluate_worker(run_id, worker, sub_id)

    # ---- worker evaluation (SPEC 6 wake tuples) ------------------------

    def _wake_tuple(self, run_id, sub_id):
        sub = self._sub(run_id, sub_id)
        inc = self._open_incident(run_id, sub_id)
        return (sub["sub_version"], sub["evidence_revision"],
                "open" if inc else "none", sub["resolution_version"])

    def _evaluate_worker(self, run_id, worker, sub_id):
        obs = self.conn.execute(
            "SELECT * FROM worker_observations WHERE run_id=? AND worker=? AND sub_id=?",
            (run_id, worker, sub_id)).fetchone()
        tuple_now = self._wake_tuple(run_id, sub_id)
        if obs["seen"] and (
            obs["sub_version"], obs["evidence_revision"],
            obs["incident_status"], obs["resolution_version"]) == tuple_now:
            return  # unchanged wake tuple: do not evaluate (SPEC 6)

        sub = self._sub(run_id, sub_id)
        case = self.conn.execute(
            "SELECT * FROM support_cases WHERE run_id=? AND sub_id=?",
            (run_id, sub_id)).fetchone()
        inv = self.conn.execute(
            "SELECT * FROM invoices WHERE run_id=? AND sub_id=?",
            (run_id, sub_id)).fetchone()

        if worker == SUPPORT:
            action = support_proposal(sub["access_status"], bool(case["is_open"]),
                                      bool(case["eligible"]))
        else:
            action = billing_proposal(sub["access_status"], inv["status"] == "overdue")

        if action is not None:
            self._gateway_submit(run_id, worker, sub_id, action, sub["sub_version"])

        # Store the post-evaluation wake tuple so a committed change or a freshly
        # opened incident does not trigger a duplicate evaluation (SPEC 6, 9).
        t = self._wake_tuple(run_id, sub_id)
        self.conn.execute(
            "UPDATE worker_observations SET sub_version=?, evidence_revision=?, "
            "incident_status=?, resolution_version=?, seen=1 "
            "WHERE run_id=? AND worker=? AND sub_id=?",
            (t[0], t[1], t[2], t[3], run_id, worker, sub_id))

    # ---- action gateway (SPEC 10 transaction) --------------------------

    def _gateway_submit(self, run_id, worker, sub_id, action, expected_version):
        run = self._run(run_id)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            sub = self._sub(run_id, sub_id)
            target = TARGET_STATUS[action]

            # Stale proposal: expected version no longer matches (SPEC 10, 11).
            if sub["sub_version"] != expected_version:
                self._event(run_id, sub_id, worker, action, sub["access_status"],
                            None, sub["evidence_revision"], "stale",
                            "stale version")
                self.conn.commit()
                return "stale"

            # Open incident is the pause (SPEC 9): block access-changing proposals.
            inc = self._open_incident(run_id, sub_id)
            if inc:
                self._event(run_id, sub_id, worker, action, sub["access_status"],
                            None, sub["evidence_revision"], "incident_open",
                            f"incident #{inc['id']} open")
                self.conn.commit()
                return "incident_open"

            # Active resolution contradicting the proposal (SPEC 11).
            res = self._active_resolution(run_id, sub_id)
            if res and target != res["chosen_status"]:
                key = (run_id, sub_id, worker, action,
                       sub["resolution_version"], sub["evidence_revision"])
                exists = self.conn.execute(
                    "SELECT 1 FROM rejection_log WHERE run_id=? AND sub_id=? AND "
                    "agent_id=? AND proposed_action=? AND resolution_version=? AND "
                    "evidence_revision=?", key).fetchone()
                if not exists:
                    self.conn.execute(
                        "INSERT INTO rejection_log VALUES (?,?,?,?,?,?)", key)
                    self._event(run_id, sub_id, worker, action, sub["access_status"],
                                None, sub["evidence_revision"], "blocked_by_resolution",
                                f"resolution keep-{res['chosen_status']}")
                self.conn.commit()
                return "blocked_by_resolution"

            # No-op: target already matches (SPEC 10). No event, no notification.
            if sub["access_status"] == target:
                self.conn.commit()
                return "no_op"

            # Universal safety cap on committed transitions (SPEC 12).
            committed = self.conn.execute(
                "SELECT COUNT(*) c FROM action_events WHERE run_id=? AND outcome='committed'",
                (run_id,)).fetchone()["c"]
            if committed >= run["cap"]:
                self.conn.execute("UPDATE runs SET status='capped' WHERE id=?", (run_id,))
                self.conn.commit()
                return "capped"

            # One read of the chain feeds both the decision and its explanation.
            chain = self._current_chain(run, sub)
            decision = self._protection_decision(run, sub, worker, action, chain)

            if decision == "allow":
                self.conn.execute(
                    "UPDATE subscriptions SET access_status=?, sub_version=sub_version+1 "
                    "WHERE run_id=? AND id=?", (target, run_id, sub_id))
                self._event(run_id, sub_id, worker, action, sub["access_status"],
                            target, sub["evidence_revision"], "committed", None)
                self._notify(run_id, sub_id, "worker")
                # Stop exactly at the cap after recording this transition.
                committed += 1
                if run["mode"] == UNPROTECTED and committed >= run["cap"]:
                    self.conn.execute(
                        "UPDATE runs SET status='capped' WHERE id=?", (run_id,))
                self.conn.commit()
                if self.runtime[run_id]["auto_cascade"]:
                    self._enqueue_both(run_id, sub_id)
                return "committed"

            # Blocked.
            if run["mode"] == EVIDENCE_AWARE:
                explanation = self._conflict_explanation(run, sub, worker, action, chain)
                incident_id = self._open_or_reuse_incident(
                    run_id, sub_id, "agent_conflict",
                    f"Blocked alternating {action} ({worker}) — {explanation['headline']}",
                    explanation=explanation)
                self._event(run_id, sub_id, worker, action, sub["access_status"],
                            None, sub["evidence_revision"], "incident_open",
                            f"agent_conflict incident #{incident_id}")
                outcome = "incident_open"
            else:  # cooldown baseline: block, no incident
                self._event(run_id, sub_id, worker, action, sub["access_status"],
                            None, sub["evidence_revision"], "blocked_cooldown",
                            "within cooldown window")
                outcome = "blocked_cooldown"
            self.conn.commit()
            return outcome
        except Exception:
            self.conn.rollback()
            raise

    def _current_chain(self, run, sub):
        """Committed (worker, action) pairs for the current evidence revision (SPEC 10)."""
        rows = self.conn.execute(
            "SELECT worker, action FROM action_events WHERE run_id=? AND sub_id=? "
            "AND outcome='committed' AND evidence_revision=? ORDER BY id",
            (run["id"], sub["id"], sub["evidence_revision"])).fetchall()
        return [(r["worker"], r["action"]) for r in rows]

    def _conflict_explanation(self, run, sub, worker, action, transitions):
        """Plain-language, auditable reason for a detector block (SPEC 10)."""
        suffix = alternating_suffix_len(transitions)
        chain = [{"worker": w, "action": a} for (w, a) in transitions[len(transitions) - suffix:]]
        reached = suffix + 1
        pair = "support↔billing"
        headline = (f"transition {reached} of an alternating {pair} loop on "
                    f"access_status (threshold {run['threshold']})")
        return {
            "headline": headline,
            "rule": "same-field alternation",
            "field": "access_status",
            "threshold": run["threshold"],
            "reached": reached,
            "evidence_revision": sub["evidence_revision"],
            "committed_chain": chain,
            "candidate": {"worker": worker, "action": action},
            "reasons": [
                f"Candidate is the inverse of the last committed write "
                f"({chain[-1]['action']} by {chain[-1]['worker']})." if chain else
                "Candidate extends the access_status chain.",
                f"Workers strictly alternate ({pair}) — not one agent retrying.",
                f"All {reached} writes share evidence revision {sub['evidence_revision']} "
                f"(no new business fact justifies the reversal).",
                f"Reaching {reached} meets the configured threshold of {run['threshold']}, "
                f"so the write is contained before execution.",
            ],
        }

    def _protection_decision(self, run, sub, worker, action, transitions):
        mode = run["mode"]
        if mode == UNPROTECTED:
            return "allow"
        if mode == COOLDOWN:
            last = self.conn.execute(
                "SELECT MAX(virtual_time) t FROM action_events WHERE run_id=? AND "
                "sub_id=? AND outcome='committed'", (run["id"], sub["id"])).fetchone()["t"]
            return cooldown_decision(self.clock.now, last, run["cooldown_secs"])
        if mode == EVIDENCE_AWARE:
            return detector_decision(transitions, worker, action, run["threshold"])
        return "allow"

    # ---- trusted evidence (SPEC 8, 9) ----------------------------------

    def apply_evidence(self, run_id, sub_id, fact, _locked=False):
        if fact not in FACT_LABELS:
            raise ValueError(f"unsupported fact: {fact}")
        if not _locked:
            self.lock.acquire()
        try:
            self._sub_or_raise(run_id, sub_id)
            self._use(run_id)
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                changed = self._apply_fact_value(run_id, sub_id, fact)
                if not changed:
                    # Duplicate delivery of an already-applied fact (SPEC 8).
                    self.conn.commit()
                    return {"changed": False}

                sub = self._sub(run_id, sub_id)
                res = self._active_resolution(run_id, sub_id)
                inc = self._open_incident(run_id, sub_id)
                self.conn.execute(
                    "UPDATE subscriptions SET evidence_revision=evidence_revision+1 "
                    "WHERE run_id=? AND id=?", (run_id, sub_id))
                label = FACT_LABELS[fact]

                if inc:  # keep the open incident, append evidence (SPEC 9)
                    self._add_evidence(inc["id"], label)
                    result_incident = inc["id"]
                elif res:  # invalidate resolution, open evidence_change incident
                    self.conn.execute(
                        "UPDATE resolutions SET active=0 WHERE id=?", (res["id"],))
                    self.conn.execute(
                        "UPDATE subscriptions SET resolution_version=resolution_version+1 "
                        "WHERE run_id=? AND id=?", (run_id, sub_id))
                    result_incident = self._open_or_reuse_incident(
                        run_id, sub_id, "evidence_change", label)
                else:  # neither: reset chain, no incident (SPEC 9)
                    result_incident = None

                self._event(run_id, sub_id, "evidence", fact, None, None,
                            sub["evidence_revision"] + 1, "evidence_change", label)
                self.conn.commit()
                # Notify workers only when the scenario cascades (SPEC 6/12 B).
                if self.runtime[run_id]["auto_cascade"]:
                    self._enqueue_both(run_id, sub_id)
                if not _locked:  # direct trusted-fact call: process the woken workers now
                    self._drain_queue(run_id)
                return {"changed": True, "incident": result_incident}
            except Exception:
                self.conn.rollback()
                raise
        finally:
            if not _locked:
                self.lock.release()

    def _apply_fact_value(self, run_id, sub_id, fact):
        """Apply the fact only if the underlying value actually changes (SPEC 8)."""
        inv = self.conn.execute(
            "SELECT * FROM invoices WHERE run_id=? AND sub_id=?",
            (run_id, sub_id)).fetchone()
        case = self.conn.execute(
            "SELECT * FROM support_cases WHERE run_id=? AND sub_id=?",
            (run_id, sub_id)).fetchone()

        def set_inv(status):
            if inv["status"] == status:
                return False
            self.conn.execute("UPDATE invoices SET status=? WHERE run_id=? AND sub_id=?",
                              (status, run_id, sub_id))
            return True

        def set_case(**kw):
            col, val = next(iter(kw.items()))
            if int(case[col]) == int(val):
                return False
            self.conn.execute(f"UPDATE support_cases SET {col}=? WHERE run_id=? AND sub_id=?",
                              (int(val), run_id, sub_id))
            return True

        if fact == "payment_received":
            return set_inv("paid")
        if fact == "invoice_overdue":
            return set_inv("overdue")
        if fact == "invoice_voided":
            return set_inv("voided")
        if fact == "case_closed":
            return set_case(is_open=0)
        if fact == "case_reopened":
            return set_case(is_open=1)
        if fact == "eligibility_on":
            return set_case(eligible=1)
        if fact == "eligibility_off":
            return set_case(eligible=0)
        return False

    # ---- human resolution (SPEC 11) ------------------------------------

    def resolve_incident(self, incident_id, chosen_status, reason,
                         expected_sub_version, expected_evidence_revision):
        with self.lock:
            inc = self.conn.execute(
                "SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
            if inc is None or inc["status"] != "open":
                raise ValueError("no open incident")
            run_id, sub_id = inc["run_id"], inc["sub_id"]
            if chosen_status not in ("active", "suspended"):
                raise ValueError("chosen_status must be active or suspended")
            if not (reason or "").strip():
                raise ValueError("a short reason is required")
            self._use(run_id)
            sub = self._sub(run_id, sub_id)
            if (sub["sub_version"] != expected_sub_version or
                    sub["evidence_revision"] != expected_evidence_revision):
                raise ValueError("stale resolution: version/evidence mismatch")

            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "UPDATE resolutions SET active=0 WHERE run_id=? AND sub_id=? AND active=1",
                    (run_id, sub_id))
                new_ver = sub["resolution_version"] + 1
                self.conn.execute(
                    "UPDATE subscriptions SET resolution_version=? WHERE run_id=? AND id=?",
                    (new_ver, run_id, sub_id))
                self.conn.execute(
                    "INSERT INTO resolutions (run_id, sub_id, chosen_status, reason, "
                    "version, active) VALUES (?,?,?,?,?,1)",
                    (run_id, sub_id, chosen_status, reason, new_ver))
                if sub["access_status"] != chosen_status:
                    self.conn.execute(
                        "UPDATE subscriptions SET access_status=?, sub_version=sub_version+1 "
                        "WHERE run_id=? AND id=?", (chosen_status, run_id, sub_id))
                self.conn.execute(
                    "UPDATE incidents SET status='resolved' WHERE id=?", (incident_id,))
                self._event(run_id, sub_id, "reviewer", f"keep_{chosen_status}",
                            sub["access_status"], chosen_status,
                            sub["evidence_revision"], "reviewer", reason)
                self._notify(run_id, sub_id, "reviewer")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
            # Wake workers so a contradicting proposal is rejected once (SPEC 11).
            self._enqueue_both(run_id, sub_id)
            self._drain_queue(run_id)
            return self.snapshot(run_id)

    # ---- small helpers -------------------------------------------------

    def _run(self, run_id):
        r = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if r is None:
            raise KeyError(f"no run {run_id}")
        return r

    def _sub(self, run_id, sub_id):
        return self.conn.execute(
            "SELECT * FROM subscriptions WHERE run_id=? AND id=?",
            (run_id, sub_id)).fetchone()

    def _sub_or_raise(self, run_id, sub_id):
        self._run(run_id)
        if run_id not in self.runtime:
            raise KeyError(f"run {run_id} not loaded (server restarted?)")
        if self._sub(run_id, sub_id) is None:
            raise KeyError(f"no subscription {sub_id}")

    def _open_incident(self, run_id, sub_id):
        return self.conn.execute(
            "SELECT * FROM incidents WHERE run_id=? AND sub_id=? AND status='open' "
            "ORDER BY id LIMIT 1", (run_id, sub_id)).fetchone()

    def _active_resolution(self, run_id, sub_id):
        return self.conn.execute(
            "SELECT * FROM resolutions WHERE run_id=? AND sub_id=? AND active=1 "
            "ORDER BY version DESC LIMIT 1", (run_id, sub_id)).fetchone()

    def _open_or_reuse_incident(self, run_id, sub_id, reason, evidence_text, explanation=None):
        inc = self._open_incident(run_id, sub_id)
        if inc:
            self._add_evidence(inc["id"], evidence_text)
            return inc["id"]
        cur = self.conn.execute(
            "INSERT INTO incidents (run_id, sub_id, reason, status, created_vt, explanation) "
            "VALUES (?,?,?, 'open', ?, ?)",
            (run_id, sub_id, reason, self.clock.now,
             json.dumps(explanation) if explanation else None))
        incident_id = cur.lastrowid
        self._add_evidence(incident_id, evidence_text)
        return incident_id

    def _add_evidence(self, incident_id, text):
        self.conn.execute(
            "INSERT INTO incident_evidence (incident_id, text, virtual_time) VALUES (?,?,?)",
            (incident_id, text, self.clock.now))

    def _event(self, run_id, sub_id, worker, action, before, after, rev, outcome, detail):
        self.conn.execute(
            "INSERT INTO action_events (run_id, sub_id, worker, action, before_status, "
            "after_status, evidence_revision, outcome, detail, virtual_time) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (run_id, sub_id, worker, action, before, after, rev, outcome, detail,
             self.clock.now))

    def _notify(self, run_id, sub_id, source):
        self.conn.execute(
            "INSERT INTO notifications (run_id, sub_id, source, virtual_time) VALUES (?,?,?,?)",
            (run_id, sub_id, source, self.clock.now))

    def _enqueue_both(self, run_id, sub_id):
        q = self.runtime[run_id]["queue"]
        q.append((SUPPORT, sub_id))
        q.append((BILLING, sub_id))

    # ---- snapshot (SPEC 13, 14) ----------------------------------------

    def snapshot(self, run_id):
        with self.lock:
            run = self._run(run_id)
            rt = self.runtime.get(run_id, {"queue": deque(), "schedule": deque()})
            subs = []
            for s in self.conn.execute(
                    "SELECT * FROM subscriptions WHERE run_id=? ORDER BY id", (run_id,)):
                case = self.conn.execute(
                    "SELECT * FROM support_cases WHERE run_id=? AND sub_id=?",
                    (run_id, s["id"])).fetchone()
                inv = self.conn.execute(
                    "SELECT * FROM invoices WHERE run_id=? AND sub_id=?",
                    (run_id, s["id"])).fetchone()
                inc = self._open_incident(run_id, s["id"])
                res = self._active_resolution(run_id, s["id"])
                subs.append({
                    "id": s["id"], "label": s["label"],
                    "access_status": s["access_status"],
                    "sub_version": s["sub_version"],
                    "evidence_revision": s["evidence_revision"],
                    "resolution_version": s["resolution_version"],
                    "case_open": bool(case["is_open"]),
                    "case_eligible": bool(case["eligible"]),
                    "invoice_status": inv["status"],
                    "incident": self._incident_dict(inc) if inc else None,
                    "resolution": ({"chosen_status": res["chosen_status"],
                                    "reason": res["reason"], "version": res["version"]}
                                   if res else None),
                })
            timeline = [dict(r) for r in self.conn.execute(
                "SELECT * FROM action_events WHERE run_id=? ORDER BY id", (run_id,))]
            worker_notifs = self.conn.execute(
                "SELECT COUNT(*) c FROM notifications WHERE run_id=? AND source='worker'",
                (run_id,)).fetchone()["c"]
            reviewer_notifs = self.conn.execute(
                "SELECT COUNT(*) c FROM notifications WHERE run_id=? AND source='reviewer'",
                (run_id,)).fetchone()["c"]
            committed = self.conn.execute(
                "SELECT COUNT(*) c FROM action_events WHERE run_id=? AND outcome='committed'",
                (run_id,)).fetchone()["c"]
            incidents = [self._incident_dict(r) for r in self.conn.execute(
                "SELECT * FROM incidents WHERE run_id=? ORDER BY id", (run_id,))]
            idle = (run["status"] not in ("stopped", "capped")
                    and not rt["queue"] and not rt["schedule"])
            return {
                "run": {
                    "id": run["id"], "mode": run["mode"], "scenario": run["scenario"],
                    "status": run["status"], "cap": run["cap"],
                    "threshold": run["threshold"], "cooldown_secs": run["cooldown_secs"],
                    "virtual_time": rt["clock"].now if "clock" in rt else run["virtual_time"],
                    "idle": idle,
                    "label": "Scripted simulation — event-driven rule-based workers",
                },
                "subscriptions": subs,
                "timeline": timeline,
                "incidents": incidents,
                "notifications": {
                    "worker": worker_notifs,
                    "reviewer": reviewer_notifs,
                    "committed_transitions": committed,
                },
            }

    def _incident_dict(self, inc):
        ev = self.conn.execute(
            "SELECT text, virtual_time FROM incident_evidence WHERE incident_id=? ORDER BY id",
            (inc["id"],)).fetchall()
        return {
            "id": inc["id"], "sub_id": inc["sub_id"], "reason": inc["reason"],
            "status": inc["status"],
            "explanation": json.loads(inc["explanation"]) if inc["explanation"] else None,
            "evidence": [{"text": e["text"], "virtual_time": e["virtual_time"]} for e in ev],
        }
