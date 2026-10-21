"""Protection-mode decision logic (SPEC 10). Pure functions.

Each returns one of: "allow", "block".
The gateway owns the transaction; these only decide.
"""

from .workers import INVERSE

UNPROTECTED = "unprotected"
COOLDOWN = "cooldown"
EVIDENCE_AWARE = "evidence_aware"

DEFAULT_THRESHOLD = 3
DEFAULT_COOLDOWN_SECONDS = 30


def alternating_suffix_len(transitions):
    """Length of the consecutive alternating suffix of committed transitions.

    `transitions` is an ordered list of (worker, action) for the CURRENT
    evidence revision only. Alternating = each adjacent pair has opposite
    actions and different workers (SPEC 10).
    """
    if not transitions:
        return 0
    length = 1
    for i in range(len(transitions) - 1, 0, -1):
        cur_worker, cur_action = transitions[i]
        prev_worker, prev_action = transitions[i - 1]
        if prev_action == INVERSE.get(cur_action) and prev_worker != cur_worker:
            length += 1
        else:
            break
    return length


def detector_decision(transitions, candidate_worker, candidate_action, threshold):
    """Evidence-aware alternation detector (SPEC 10).

    Extend the alternating suffix with the candidate for evaluation only.
    Block if the candidate would reach the threshold.
    """
    suffix = alternating_suffix_len(transitions)
    if suffix == 0:
        candidate_chain = 1
    else:
        last_worker, last_action = transitions[-1]
        opposes = last_action == INVERSE.get(candidate_action)
        different = last_worker != candidate_worker
        candidate_chain = suffix + 1 if (opposes and different) else 1
    return "block" if candidate_chain >= threshold else "allow"


def cooldown_decision(now, last_commit_time, cooldown_seconds):
    """Fixed cooldown baseline (SPEC 12 Scenario B): block within the window."""
    if last_commit_time is None:
        return "allow"
    return "block" if (now - last_commit_time) < cooldown_seconds else "allow"
