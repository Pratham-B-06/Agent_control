# NOTES — assumptions and ambiguity resolutions

Where SPEC.md is ambiguous, the simplest option was chosen and logged here (per
CLAUDE.md).

## Milestone 1 — core

- **Virtual time units.** Seconds as integers. Scenario B uses 0s / 5s / 6s and a
  30s cooldown, all integers; the clock only moves forward.
- **Scenario schedules.** Each scenario is seeded facts plus a timed list of
  `("eval", worker, sub)` / `("evidence", sub, fact)` items. No restore/suspend list
  is ever hard-coded (SPEC §6); workers derive actions from facts.
- **`auto_cascade` flag.** Scenario A/C/D: after a committed access change, fresh
  evaluations for both workers are enqueued immediately, which produces the loop.
  Scenario B turns this off so delivery is driven purely by the script (support@0,
  evidence@5, billing@6), isolating the legitimate-reversal test exactly as SPEC §12
  Scenario B prescribes ("coalesce pending evaluations and read current facts on
  delivery").
- **Wake tuple timing.** A worker evaluates when its stored tuple differs from the
  current one; after evaluating it stores the *post-evaluation* tuple. This means a
  freshly opened incident is recorded in the acting worker's observation, so it does
  not immediately re-evaluate and emit a duplicate `incident_open` event. Each worker
  still gets exactly one evaluation when an incident first appears.
- **Universal transition cap.** The cap (default 8) is enforced in the gateway for
  every mode as a safety stop against infinite loops, not only unprotected mode. In
  protected mode the detector intervenes first, so the cap is never reached.
- **Notifications.** One `notifications` row per committed worker transition (source
  `worker`) and one per reviewer resolution (source `reviewer`), counted separately so
  resolution never changes the advertised pre-intervention count (SPEC §13).
- **Timeline noise.** No event rows for polls, no-ops, or unchanged ticks. No-ops and
  duplicate (unchanged-fact) evidence deliveries record nothing. Stale, blocked, and
  committed proposals are distinct outcomes.
- **SQLite autocommit.** The connection uses `isolation_level=None` so the gateway's
  explicit `BEGIN IMMEDIATE` … `COMMIT` are the only transaction boundaries (SPEC §10).
- **`resolution_version`.** A monotonic counter on the subscription, advanced on
  resolution create / replace / invalidate; retained when no resolution is active.
- **Resolution/evidence engine methods** exist (needed by tests #3–#6) but their HTTP
  endpoints (`/resolve`, `/evidence`) are deferred to Milestone 3 per the build order.

## Milestone 2 — dashboard

- **Run isolation.** Every table is keyed by `run_id`; `New run` creates a fresh run
  and `Reset` wipes a run's rows and re-seeds, so no state leaks between runs (SPEC §7).
- **"Start" button.** Calls `POST /step` repeatedly until the run reports `idle` or
  halts. Stepping is read/compute-and-commit through the gateway; it is the only thing
  that advances workers. The 1s dashboard poll is `GET` only and never steps.
- **Headline comparison.** The page remembers the last unprotected and last
  evidence-aware worker-notification totals (in `localStorage`) to show the 8-vs-2
  headline from actual recorded runs, alongside the current run's live counts.
- **Current run tracking.** The app remembers the most recently created run id so
  `GET /api/dashboard` with no id returns it; the frontend still passes the id
  explicitly.

## Demo presentation layers (added on request)

These add no new business rules — they sit over the existing engine and the real,
recorded run data. They are not SPEC §19 extensions (no live agents, causal links,
or new operation pairs).

- **"Why this was blocked" explainability.** When the evidence-aware detector blocks,
  the gateway builds a plain-language, auditable explanation (the committed
  alternating chain, the candidate, the field, evidence revision, threshold, and the
  reasons the pattern qualifies) and stores it as JSON on the incident
  (`incidents.explanation`, a new nullable column). The snapshot exposes it under
  `incident.explanation`; the dashboard renders the chain and the reasons. Covered by
  `tests/test_features.py::test_block_carries_explanation`.
- **A/B comparison ("Run the race").** A frontend-only control that creates two real
  runs of the selected scenario on the same seed — one unprotected, one
  evidence-aware — drains both through the normal endpoints, then plays their actual
  recorded timelines back side by side so the notification counters climb in lockstep
  (unprotected to the cap, evidence-aware contained at 2). No backend change; run
  isolation is the existing per-`run_id` separation (SPEC §7), asserted by
  `test_features.py::test_same_seed_both_modes_isolated`. The playback uses real
  recorded results, never hard-coded counts (SPEC §12/§13).

## Milestone 3 — reviewer and edge flows

- **Per-run virtual clock.** Each run owns its `VirtualClock` (in its runtime entry);
  every entry point binds it before acting. Previously one shared clock meant creating
  a run (or the A/B race, which drains two runs in parallel) reset time under another
  run, so its next step raised "clock cannot go backward" (SPEC 7 run isolation).
- **Direct evidence drains workers.** `POST /evidence` (and any non-scheduled
  `apply_evidence`) processes the woken workers immediately, mirroring how
  `resolve_incident` already drains, so the dashboard shows the effect at once.
- **Scenario C schedule.** Subscription B's workers are evaluated at virtual 1s, after
  A's incident opens at 0s; billing suspends B (overdue invoice) while A stays blocked.
- **Scenario D.** Same seed as A; the reviewer and the payment event are driven from
  the dashboard (resolve keep-suspended, then apply "Payment received").
- **Resolve validation.** `chosen_status` must be `active`/`suspended` and a non-blank
  reason is required; stale versions, a closed incident, or bad input return 409 so
  the reviewer reloads and decides again. Unknown run/subscription returns 404,
  unsupported fact 400.
- **Wake-tuple test (#7)** bumps each tuple component with a direct SQL update to
  isolate it; this is test-only and not a supported runtime path.
- **Incident panel redraws only when incidents or versions change**, so the 1s poll
  never wipes a reason being typed. The resolve request sends the versions shown when
  the panel was drawn.

## Milestone 4 — verification

Browser checklist (SPEC §17) run headless in Chromium from a clean DB, 27/27 checks,
three consecutive runs. Regressions found and fixed:

- **Stop never worked.** `stop()` SQL had `NOT IN ('capped',)` (trailing comma → SQLite
  syntax error, HTTP 500). Now `status != 'capped'`; covered by `test_stop_halts_run`.
- **Refresh lost the run.** The page now loads the server's current run on startup.
- **Silent backend errors.** Toolbar actions show "Backend error: …"; a failing poll
  shows "Backend unreachable — retrying…" and clears on recovery.
- **Stale poll paint.** A poll that started before a button action is discarded, so an
  in-flight response cannot briefly overwrite newer state.
- **Headline metric polluted.** Only Scenario A runs that finished on their own (idle
  or capped) update the unprotected/protected tiles; stopped runs and B/C/D are ignored.
- **Mobile timeline clipped.** At ≤820px timeline rows stack and wrap.
- **Limitations panel** added at the bottom of the page (SPEC §18 step 8, §19), so the
  demo's limitations are on screen rather than in a separate slide.

## Audit fixes

- **Input validation at the API.** `mode` and `scenario` are fixed choices; `cap ≥ 1`,
  `threshold ≥ 2` (1 would block every first change), `cooldown ≥ 0`. A typo such as
  `evidence-aware` used to fall through to "allow" and run unprotected; it now returns 422.
- **create_run and reset are single transactions.** The connection is in autocommit mode,
  so these now use `BEGIN IMMEDIATE … COMMIT` like the gateway; a bad scenario leaves no run.
  No-op `commit()` calls outside a transaction were removed.
- **Reset deletes incident evidence before incidents** (it is found through them).
- **In-memory database.** Run queues and clocks were already in memory, so a file DB only
  kept runs that could no longer step after a restart (SPEC §6: reset on restart).
  The server now uses `:memory:`; a restart is a clean demo and nothing grows on disk.
- **Pinned dependencies** in `requirements.txt` (verified in a fresh venv).
