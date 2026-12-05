"""Deterministic scenario seeds and event schedules (SPEC 12).

A scenario seeds trusted facts and a timed schedule of items. It NEVER contains a
hard-coded restore/suspend list; it seeds facts and enqueues worker evaluations,
and the interaction produces the loop (SPEC 6).

Schedule item kinds:
  ("eval",     worker,  sub_id)         enqueue a worker evaluation
  ("evidence", sub_id,  fact)           apply a trusted fact change
"""

from .workers import SUPPORT, BILLING

# auto_cascade: after a committed access change, enqueue fresh evals immediately
# (SPEC 6, Scenario A loop). Scenario B turns this off and drives delivery purely
# from the script, isolating the legitimate-reversal test (SPEC 12 Scenario B).

SCENARIOS = {
    "A": {
        "title": "Scenario A — Emergent conflict",
        "auto_cascade": True,
        "subscriptions": [
            {
                "id": "sub_A", "label": "Subscription A", "access_status": "suspended",
                "case": {"is_open": True, "eligible": True},
                "invoice": {"status": "overdue"},
            },
        ],
        "schedule": [
            (0, ("eval", SUPPORT, "sub_A")),
            (0, ("eval", BILLING, "sub_A")),
        ],
    },
    "B": {
        "title": "Scenario B — Legitimate reversal vs fixed cooldown",
        "auto_cascade": False,
        "subscriptions": [
            {
                "id": "sub_A", "label": "Subscription A", "access_status": "suspended",
                "case": {"is_open": True, "eligible": True},
                "invoice": {"status": "overdue"},
            },
        ],
        "schedule": [
            (0, ("eval", SUPPORT, "sub_A")),           # restores access, transition 1
            (5, ("evidence", "sub_A", "case_closed")),  # trusted fact: resets chain
            (6, ("eval", BILLING, "sub_A")),            # proposes suspend
        ],
    },
    "C": {
        "title": "Scenario C — Unrelated work continues",
        "auto_cascade": True,
        "subscriptions": [
            {
                "id": "sub_A", "label": "Subscription A", "access_status": "suspended",
                "case": {"is_open": True, "eligible": True},
                "invoice": {"status": "overdue"},
            },
            {
                "id": "sub_B", "label": "Subscription B", "access_status": "active",
                "case": {"is_open": False, "eligible": False},
                "invoice": {"status": "overdue"},
            },
        ],
        "schedule": [
            (0, ("eval", SUPPORT, "sub_A")),
            (0, ("eval", BILLING, "sub_A")),
            # After A's incident opens, B's workers run: billing suspends B (overdue).
            (1, ("eval", SUPPORT, "sub_B")),
            (1, ("eval", BILLING, "sub_B")),
        ],
    },
    "D": {
        "title": "Scenario D — Resolution invalidated by new evidence",
        "auto_cascade": True,
        "subscriptions": [
            {
                "id": "sub_A", "label": "Subscription A", "access_status": "suspended",
                "case": {"is_open": True, "eligible": True},
                "invoice": {"status": "overdue"},
            },
        ],
        "schedule": [
            (0, ("eval", SUPPORT, "sub_A")),
            (0, ("eval", BILLING, "sub_A")),
        ],
    },
}


def get(name: str):
    if name not in SCENARIOS:
        raise KeyError(f"unknown scenario: {name}")
    return SCENARIOS[name]
