# Conflicting-Agent Control
## Final Hackathon Idea and Implementation Plan

**Problem statement:** PS 2.1 — AI Agent Safety and Control  
**Status:** Finalized specification. Milestones 1–3 are implemented and tested; Milestone 4 (verification) is in progress — see README.md.  
**Scope:** A small, event-driven simulation with two rule-based agents and one dashboard.  
**Relationship to earlier documents:** This document supersedes the earlier implementation plan and incorporates the settled design decisions.  
**Delivery assumptions:** A 12–48-hour hackathon is the planning context, not a delivery guarantee; team size and experience remain unknown.

---

## 1. Final Idea

### Pitch

> Detect when two individually authorized AI agents repeatedly undo each other’s business changes, stop the next conflicting action, and let a reviewer resolve the conflict without stopping unrelated work.

### The problem

A support agent restores a customer's subscription because an open support case qualifies for temporary access. A billing agent suspends the same subscription because an invoice is overdue.

Both have permission. Both follow their own rules. Each reacts to the other’s change, creating repeated access disruption and customer notifications.

```text
Support restores access
        ↓
Billing suspends access
        ↓
Support proposes restoring access again
        ↓
The control system blocks this third transition and opens an incident
```

The project addresses harm caused by interacting objectives, not necessarily malicious prompts or unauthorized tool use.

### What the prototype demonstrates

1. Individually permitted actions can create a harmful repeated interaction.
2. A deterministic detector can block the next conflicting action before execution.
3. An incident restricts only the affected subscription’s access-status writes.
4. A reviewer can resolve the incident without stale proposals restarting the loop.
5. Legitimate changes and unrelated work can continue.

### Fit with PS 2.1

| Required outcome | Prototype feature |
|---|---|
| Monitor agent actions across business systems | Shared timeline for support and billing actions |
| Detect or block harmful behavior | Pre-execution alternation detector and targeted incidents |
| Show alerts and interventions | One dashboard with an incident panel and reviewer controls |

## 2. Differentiation and Claims

The project focuses on **cross-agent changes to business state, evidence-aware detection, and targeted intervention**. It is more specific than permissions alone or counting repeated tool names.

It is not claimed to be a world-first or proven rare project. Loop detection, policy enforcement, and multi-agent coordination are established techniques.

Relevant work previously reviewed:

- [loopguard](https://github.com/ruslanlap/loopguard): Its README describes transcript-level repeated-call and oscillation detection. This project instead evaluates committed business-state changes and blocks a candidate write.
- [Harmukh](https://github.com/sirraya-labs/harmukh): Its README describes agent authorization, isolation, and auditing. Those features alone are not this project's differentiator.

The comparison is based on repository documentation, not independently tested implementations or an exhaustive market or research review.

### Answer to “Why not a cooldown?”

> A fixed cooldown can prevent rapid changes, but it can also block a legitimate reversal after the business facts change. We demonstrate that difference using a controllable clock and a specific fixed-cooldown baseline.

This is not a claim to outperform every possible rate limiter. A policy-aware rate limiter could also incorporate business evidence.

## 3. Fixed Hackathon Scope

### Build

- Two event-driven, rule-based workers: support and billing.
- Mock support cases, invoices, and subscription access.
- One backend process and a SQLite database.
- One action gateway for all worker writes.
- Same-field alternation detection with a trusted evidence revision.
- One incident mechanism for every review pause.
- Reviewer choice: keep access active or keep it suspended.
- One browser page with polling, a timeline, and an incident panel.
- Three comparison modes: unprotected, fixed cooldown, and evidence-aware detection.
- A virtual clock and repeatable scenario seeds.
- Small automated backend tests plus manual browser verification.

### Leave out

- PostgreSQL, migration frameworks, distributed workers, or concurrency demonstrations.
- Server-Sent Events and reconnect replay infrastructure.
- Causal-chain inference or arbitrary semantic conflict detection.
- Resolution expiry and automatic recovery policies.
- A multi-page dashboard or automated browser-test suite.
- Real payments, production systems, customer messages, or live business integrations.
- Live language-model agents as a prerequisite for the demo.

**Visible label:** `Scripted simulation — event-driven rule-based workers`.

The simulation demonstrates the control mechanism. It does not demonstrate live language-model autonomy. Live agents are optional only after the core prototype is complete and verified.

## 4. Minimal Technology Stack

| Component | Choice |
|---|---|
| Backend | Python and FastAPI |
| Database | SQLite using straightforward schema initialization |
| Frontend | One HTML page with vanilla JavaScript and CSS, served by the backend |
| UI updates | Poll a dashboard snapshot endpoint |
| Workers | Sequential in-process event queue |
| Tests | pytest and a controllable clock |

Use standard browser controls and a simple layout. A frontend framework is unnecessary for this version.

## 5. Architecture and Trust Boundaries

```text
Scenario controls seed or change trusted business facts
                         ↓
                 Backend event queue
                         ↓
           Support worker / Billing worker
                         ↓
                   Action gateway
                         ↓
            Validate identity and versions
                         ↓
          Check incident and active resolution
                         ↓
         Evaluate configured protection mode
                         ↓
      Commit change OR record blocked proposal
                         ↓
        SQLite state, timeline, and next events
                         ↓
             One polling dashboard page
```

Rules:

- Workers propose access changes; they cannot write database records directly.
- Worker identity comes from backend execution context, not request text.
- Only backend handlers for trusted business facts can advance evidence revision.
- An access change never advances evidence revision.
- Scenario controls simulate trusted business-system events; they are visibly distinct from worker actions.
- The reviewer endpoint is not a worker tool.
- All state-changing mock operations and their audit records commit together.
- Dashboard polling reads state; it never runs workers or triggers proposals.

## 6. Event-Driven Workers

### Support worker

If a qualifying support case is open and access is suspended, propose `restore_access`.

Otherwise, make no access-change proposal.

### Billing worker

If an invoice is overdue and access is active, propose `suspend_access`.

Otherwise, make no access-change proposal.

### How the loop emerges

1. Seed a suspended subscription with an overdue invoice and a qualifying open case.
2. Enqueue one initial evaluation for each worker in a stable order.
3. Process workers sequentially.
4. A committed access change queues fresh evaluations.
5. Each worker reads current state and applies its own rule.

The scenario never contains a hard-coded restore/suspend action list. It seeds facts; the interaction produces the loop.

No-op evaluations do not create access-change events or notifications. Stale queued evaluations read fresh state rather than executing a stored proposal.

### Wake conditions

Each worker stores the last observed tuple for each subscription:

```text
(subscription_version,
 evidence_revision,
 incident_status,
 resolution_version)
```

- Evaluate once at initialization.
- Afterward, evaluate only if at least one tuple component differs.
- Timer ticks, dashboard polls, and duplicate queue notifications do not trigger evaluation by themselves.
- `incident_status` is `none` or `open` for the current incident.
- `resolution_version` is a monotonic counter retained even when there is no active resolution; advance it when a resolution is created, replaced, or invalidated.
- Persist worker observations in SQLite if supporting process restart; otherwise explicitly reset the demo run on restart. Do not imply restart recovery without implementing it.

## 7. Core Data

| Record | Minimum useful fields |
|---|---|
| Subscription | ID, access status, subscription version, evidence revision, resolution version |
| Support case | Subscription ID, open/closed, temporary-access eligibility |
| Invoice | Subscription ID, overdue/paid/voided status |
| Action event | Run ID, subscription ID, worker, action, before/after status, evidence revision, outcome, virtual time |
| Incident | ID, subscription ID, reason, open/resolved status, evidence list |
| Resolution | ID, subscription ID, chosen status, reviewer reason, version, active/inactive |
| Worker observation | Worker, subscription ID, last observed wake tuple |
| Run | ID, protection mode, seed, virtual time, transition cap, status |

Keep at most one open incident per subscription. An incident may contain multiple evidence entries.

Run comparison data must be isolated so that a previous run’s transitions, cooldown state, or resolutions cannot affect the next run.

## 8. Trusted Evidence Revision

`evidence_revision` is a backend-owned integer for relevant business facts on one subscription.

### Events that increment it

| Trusted event | Required meaningful change |
|---|---|
| Payment received | Payment/invoice state changes to reflect receipt |
| Invoice becomes overdue | Invoice changes into overdue status |
| Invoice voided | Invoice changes into voided status |
| Case closed | Open case changes to closed |
| Case reopened | Closed case changes to open |
| Temporary-access eligibility changed | Eligibility value changes |

Duplicate delivery of the same already-applied fact does not increment the counter. The fact handler checks whether the underlying value actually changes.

### Events that never increment it

- Worker restore or suspend actions.
- Internal notes.
- Blocked requests or retries.
- Dashboard polling.
- A reviewer choosing an access status without changing the underlying business facts.

### On every evidence bump

- Update the business fact and increment the revision.
- Restart the alternation chain.
- Preserve older events for audit, but exclude them from the new chain.
- The next committed access transition is transition 1 of the new chain.
- Notify workers that their observed state has changed.

Review behavior is conditional, as defined next.

## 9. One Incident Mechanism for All Review Pauses

There is no separate review-pause boolean or second pause mechanism. **An open incident is the pause.**

### Evidence-change behavior

Perform the following in the same transaction as the evidence update:

| State before bump | Result |
|---|---|
| Neither active resolution nor open incident | Reset the chain and continue normal evaluation; create no incident |
| Active resolution | Invalidate it, advance resolution version, and open an incident with reason `evidence_change` |
| Open incident | Keep it open and append the new evidence to its evidence list |

If both records are encountered due to an inconsistent prior state, invalidate the resolution and append to the existing incident rather than creating a second incident.

### Gateway behavior

While an incident is open:

- Return `incident_open` for access-changing worker proposals.
- Do not execute the write.
- Have the worker wait for a change in its wake tuple.
- Do not create repeated incidents or duplicate timeline noise.
- Permit reads, allowed internal notes, and unrelated subscription work.

### Dashboard wording

Display:

> **Needs reviewer decision**

List the new evidence, current access status, and any invalidated resolution. State that access remains unchanged pending review.

A payment received during a keep-suspended resolution therefore invalidates that resolution and opens an incident. It does not automatically restore access; that is an explicit prototype trade-off.

## 10. Alternation Detector

### Supported pattern

The first version covers exactly two workers making opposing changes to the same `access_status` field on the same subscription.

Inverse operations:

```text
restore_access ↔ suspend_access
```

Configure the transition threshold, using **3** for the main demo.

### Detection rule

Before executing a proposed state-changing action:

1. Consider only the current evidence revision.
2. Find the consecutive alternating suffix of committed access changes.
3. Extend it with the candidate action for evaluation only.
4. Require opposite state changes and alternating support/billing identities.
5. If the candidate reaches the threshold, block it and open an incident with reason `agent_conflict`.

A nonmatching transition to this subscription’s access-status field breaks the suffix. Changes to other subscriptions or fields are excluded, not treated as chain resets. A no-op is not a state transition and does not extend the count. Blocked proposals are never counted as committed transitions.

### Main example

```text
Initial access: suspended
Evidence revision: 1

Support restore: committed, chain length 1, notification 1
Billing suspend: committed, chain length 2, notification 2
Support restore: candidate would reach 3, blocked, incident opened
```

This stops repeated disruption after two executed transitions. It does not prevent all initial damage and does not prove causation.

### SQLite transaction

For a proposal:

```text
Validate worker identity and request shape.
BEGIN IMMEDIATE.
Read current subscription and expected-version match.
Reject a stale proposal without applying it.
Return incident_open if an incident prevents the write.
Check active resolution.
Return a no-op if the target status already matches.
Apply the selected mode's protection rule.
If permitted:
    Update access and subscription version.
    Record committed event and one mock notification.
If blocked by detector:
    Record blocked event and open incident.
COMMIT.
Enqueue evaluations after committed state changes.
```

Every outcome closes the transaction before returning: commit any recorded result, or roll back on failure. Never leave an early-return path holding a transaction open. Keep external model calls, if added later, outside the transaction.

`BEGIN IMMEDIATE` and expected-version checks are correctness safeguards. The sequential prototype does not demonstrate concurrent-write or distributed-system safety; exclude those claims from the pitch.

## 11. Human Resolution and Blocked Workers

The reviewer chooses one of:

- Keep active.
- Keep suspended.

Require a short reason. Check the submitted subscription version and evidence revision before accepting the decision.

In one transaction:

1. Record the chosen resolution and advance `resolution_version`.
2. Apply the chosen access status if different and advance subscription version.
3. Mark the incident resolved.
4. Record the reviewer action.

The resolution has no expiry in this version. It remains active until replaced, invalidated by evidence change, or the demo run is reset.

### Contradictory worker proposals

- Return `blocked_by_resolution`.
- Do not execute the write.
- Do not open another incident.
- Log the rejection once per deduplication key.
- Have the worker wait until its wake tuple changes.

Deduplication key:

```text
(run_id,
 subscription_id,
 agent_id,
 proposed_action,
 resolution_version,
 evidence_revision)
```

`proposed_action` includes the field and target value, not a unique request identifier. The run ID only isolates independent demo runs.

After evidence changes, a proposal has a new context; it may now receive `incident_open` because the old resolution was invalidated. Do not label it as blocked by an inactive resolution.

### Prevent stale work

Queued work represents a request to re-evaluate, not permission to replay an old write. Any cached proposal must still pass current version, incident, and resolution checks at the gateway.

## 12. Deterministic Comparison Scenarios

### Scenario A — Emergent conflict

Seed:

- Access suspended.
- Invoice overdue.
- Support case open and eligible for temporary access.

Run the same seed in:

1. **Unprotected mode:** Permission checks remain, but conflict protection is off. Stop after a configured cap, such as 8 committed access transitions.
2. **Evidence-aware mode:** Block the third alternating transition. Expect exactly 2 committed access changes and 2 mock notifications before intervention.

The cap prevents an endless demo loop. Show actual recorded counts, not hard-coded dashboard results.

### Scenario B — Legitimate reversal versus fixed cooldown

Use an injected virtual clock and a 30-second fixed cooldown. This scenario begins with no incident or resolution.

| Virtual time | Scenario event | Fixed cooldown | Evidence-aware detector |
|---|---|---|---|
| 0s | Initial support evaluation restores access | Allow | Allow; transition 1 |
| 5s | Trusted case-close event | Update facts | Bump evidence; reset chain; no incident |
| 6s | Billing evaluates and proposes suspension | Block within 30s window | Allow; transition 1 of new chain |

**Use the same evaluation schedule in both baseline runs:** support at 0s, evidence update at 5s, billing first evaluated at 6s. Queue the billing notification from the restore event for delivery at 6s; coalesce pending evaluations and read current facts on delivery. This intentional delivery schedule isolates the legitimate-reversal test from the immediate-reaction conflict scenario. Workers still derive actions from facts; the scenario controls event-delivery timing rather than prescribing tool calls.

No sleeps, wall-clock timing, or model latency determine the result. Reset the clock and all protection state between runs.

### Scenario C — Unrelated work

Open an incident on subscription A. Change valid facts on subscription B and process its workers. Show B's successful action while A's conflicting access writes remain blocked.

### Scenario D — Resolution invalidated by new evidence

Resolve an incident with keep suspended. Deliver a payment event. Confirm:

- Evidence revision increases.
- Alternation resets.
- Resolution becomes inactive.
- An `evidence_change` incident opens.
- Access stays suspended pending reviewer decision.
- The dashboard explains the new evidence and required decision.

## 13. One-Page Dashboard

### Header

- Visible simulation label.
- Selected protection mode.
- Scenario selector.
- Start, step, stop, and reset controls.
- Virtual time.

### Headline metric

**Mock notifications sent: unprotected versus protected.**

Use actual recorded results for identical seeds. For an 8-transition unprotected cap, the expected comparison is 8 versus 2 before intervention. These are test expectations until executed.

Count reviewer-induced notifications separately so resolution does not change the advertised pre-intervention result.

### Main panels

1. Current subscription status and trusted business facts.
2. Timeline of committed actions, blocked proposals, evidence changes, and reviewer decisions.
3. Incident evidence and resolution controls.
4. A small unrelated-subscription status panel.

Do not create timeline records for every poll, unchanged tick, or no-op evaluation. Show executed and blocked actions distinctly.

## 14. Minimal API

| Endpoint | Purpose |
|---|---|
| `GET /api/dashboard` | Return one authoritative dashboard snapshot |
| `POST /api/runs` | Seed an isolated run and select a protection mode |
| `POST /api/runs/{id}/step` | Advance the deterministic scenario and process scheduled work |
| `POST /api/runs/{id}/stop` | Stop run processing |
| `POST /api/runs/{id}/reset` | Reset mock run data and worker observations |
| `POST /api/runs/{id}/evidence` | Apply a supported trusted mock fact change |
| `POST /api/incidents/{id}/resolve` | Resolve either kind of incident through one path |

The gateway can remain an internal Python service rather than an additional public endpoint. All control routes are for a local demo, not a production authorization model.

## 15. Tests to Write First

1. **Protected conflict:** Restore and suspend execute; third restore is blocked; exactly 2 notifications; one incident.
2. **Cooldown comparison:** With the fixed event schedule, cooldown blocks at 6s and evidence-aware detection allows.
3. **Resolution rejection:** First contradictory proposal returns `blocked_by_resolution` and logs once. Across N unchanged ticks, there are no additional proposals, action events, or notifications.
4. **Conditional evidence incident:** A bump with an active resolution invalidates it and opens an `evidence_change` incident. A bump with neither resolution nor incident creates no incident.
5. **Existing incident:** A bump appends evidence to the existing incident without opening another one.
6. **Chain reset:** The next committed access change after a bump is transition 1.
7. **Wake tuple:** Each tuple component can trigger one fresh evaluation; unchanged tuples cannot. Read-only dashboard polling never triggers workers.
8. **Resolution dedup key:** Repeated identical context logs once; different evidence or resolution versions are distinct contexts, subject to current incident/resolution validity.
9. **Unrelated subscription:** A's open incident does not block B's permitted change.
10. **Stale proposal:** A proposal with an old subscription version cannot execute.
11. **Duplicate fact:** Reapplying an unchanged business fact does not bump evidence or reset the chain.
12. **No-op:** Requesting the current status produces no access transition or notification.
13. **Run cap:** Unprotected mode stops at its configured cap.
14. **Single incident path:** Both `agent_conflict` and `evidence_change` incidents return `incident_open` and use the same resolution handler.

## 16. Build Order

### Milestone 1 — Tests and deterministic core

- Define records, virtual clock, and scenario seeds.
- Write the first six tests before implementation.
- Implement workers, wake tuples, gateway, evidence handling, and incident logic.
- Keep the code split into small business-rule functions rather than a framework.

**Exit condition:** Core tests reproduce the protected count and legitimate-reversal comparison.

### Milestone 2 — Get a visible demo immediately

- Add one dashboard snapshot API.
- Build one page with run controls, current facts, timeline, and notification counts.
- Poll the snapshot; do not build streaming infrastructure.

**Exit condition:** Unprotected and protected scenarios can be demonstrated through the browser.

### Milestone 3 — Complete reviewer and edge flows

- Add the incident panel and one resolution endpoint.
- Implement resolution rejection deduplication and worker waiting.
- Add evidence-change incidents and the unrelated-subscription scenario.
- Complete the remaining backend tests.

**Exit condition:** The reviewer can resolve a conflict and see new evidence invalidate that resolution without duplicate pauses or repeated retries.

### Milestone 4 — Verify and rehearse

- Exercise every control and scenario through the browser.
- Confirm dashboard state after refresh and repeated polling.
- Check that controls remain usable at desktop and mobile sizes.
- Fix observed regressions.
- Prepare the limitations slide and repeat the demo from a clean reset.

**Exit condition:** A complete demo works without direct database edits or manual API calls.

If time is short, cut styling and optional live-agent integration. Keep the comparison scenarios and core correctness tests.

## 17. Browser Verification Checklist

This is manual verification, not a requirement to build a Playwright suite.

- Start and stop the unprotected scenario; verify the cap and actual notification count.
- Reset, run protected mode, and inspect the blocked third proposal.
- Resolve with keep active; confirm billing's contradictory request logs once and then stays quiet.
- Resolve a fresh run with keep suspended; inject payment and inspect the `evidence_change` incident.
- Run the fixed-clock legitimate-reversal comparison.
- Verify subscription B remains operable while A has an incident.
- Poll and refresh repeatedly; confirm no new worker actions occur merely from reading the dashboard.
- Confirm empty run, stale resolution, stopped run, and backend-error states are understandable.
- Check desktop and mobile layouts, including reviewer controls.

## 18. Judge Demonstration

1. **Explain the conflict:** Support and billing have legitimate but incompatible rules.
2. **Show unprotected behavior:** Independent event-driven workers repeatedly change access until the visible cap.
3. **Enable detection:** The same facts produce two notifications; the next conflicting write is intercepted.
4. **Show the metric:** Actual unprotected versus protected notification counts.
5. **Show containment:** Unrelated subscription work continues.
6. **Resolve:** The judge chooses active or suspended; a contradicting worker is blocked once and waits.
7. **Show the cooldown comparison:** At virtual 6s, new evidence permits a legitimate reversal that the fixed cooldown rejects.
8. **State limitations:** Two workers, one field, simulated tools, sequential execution, and bounded pattern detection.

Do not describe simulated notification counts as real customer outcomes. Do not claim a detector intervention when an agent never proposed the action.

## 19. Limitations and Optional Extensions

### Explicit limitations

- Exactly two workers and one declared inverse operation pair.
- Same-field alternation with unchanged trusted evidence, not proof of causation.
- Two executed transitions before the configured intervention in the main demo.
- No guarantee against slow, cross-field, or multi-agent conflicts outside the pattern.
- Evidence is trustworthy only because the backend controls the mock fact handlers.
- New evidence during an active resolution requires a reviewer; automatic restoration is outside scope.
- Sequential SQLite execution is not a concurrency or distributed-systems demonstration.
- Scripted simulation is not live AI-agent execution.
- Uniqueness and production security are not established.

### Only after the demo works

- Replace rule-based proposals with live model tool calls through the same gateway.
- Add trusted causal links to improve explanations.
- Add another pair of opposing business operations.

## 20. Definition of Done

The project is ready to present when:

- [ ] Workers react to facts and events rather than a prescribed action sequence.
- [ ] Protected mode records exactly 2 notifications in the seeded conflict test.
- [ ] The third candidate transition is blocked before execution.
- [ ] The cooldown comparison is deterministic under the virtual clock.
- [ ] Evidence revisions reset the chain and create incidents only under the specified conditions.
- [ ] Incidents are the sole pause mechanism.
- [ ] Contradictory resolution proposals log once and workers wait.
- [ ] Reviewer resolution and evidence changes use the existing incident path.
- [ ] Unrelated work continues during an incident.
- [ ] Backend tests and manual browser flows pass.
- [ ] The interface labels simulation mode and displays measured results honestly.

**Final scope principle:** Build a small, convincing demonstration of interacting agent policies and evidence-aware intervention—not a general-purpose agent-security platform.
