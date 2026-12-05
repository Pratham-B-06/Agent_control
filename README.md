# Conflicting-Agent Control

Event-driven simulation of two individually authorized rule-based agents (support
and billing) that repeatedly undo each other's access changes. A deterministic
detector blocks the next conflicting action and opens an incident, while unrelated
work keeps running. See `SPEC.md` for the full design.

**Scripted simulation — event-driven rule-based workers.** Not live AI agents.

## Install

Requires Python 3.12+.

```bash
python -m venv .venv
# Windows
.venv\Scripts\python -m pip install -r requirements.txt
# macOS / Linux
.venv/bin/python -m pip install -r requirements.txt
```

## Run the tests

```bash
.venv\Scripts\python -m pytest -q        # Windows
.venv/bin/python -m pytest -q            # macOS / Linux
```

## Run the app

```bash
.venv\Scripts\python -m uvicorn backend.app:app --reload --port 8000  #Windows
.venv/bin/python -m uvicorn backend.app:app --reload --port 8000   #macOS/Linux
```

Open http://127.0.0.1:8000 .

### Try it

1. Scenario **A**, mode **Unprotected**, click **New run** then **Start** — the loop
   runs to the cap: 8 committed transitions, 8 notifications, no incident.
2. Scenario **A**, mode **Evidence-aware**, **New run** then **Start** — 2 committed
   transitions, 2 notifications, the third `restore_access` is blocked and one
   `agent_conflict` incident opens.
3. Scenario **B** in **Fixed cooldown** vs **Evidence-aware** — the cooldown blocks the
   legitimate reversal at virtual 6s; the evidence-aware detector allows it.
4. Scenario **C**, **Evidence-aware** — A's conflict is blocked while billing still
   suspends unrelated subscription B.
5. Scenario **D**, **Evidence-aware** — after the block, give a reason and click **Keep
   suspended**, then apply **Payment received**: the resolution is invalidated and an
   `evidence_change` incident asks for a new decision; access stays suspended.
6. Repeatedly poll/refresh — the timeline never grows from reading the dashboard.

## Layout

```
backend/   clock, db schema, workers, detector, engine, FastAPI app, scenarios
frontend/  index.html (one vanilla page, polls the snapshot)
tests/     pytest core tests (written before implementation)
```

Milestones 1–4 are complete (SPEC §16) and the SPEC §20 Definition of Done is met.
The SPEC §17 browser checklist was run in Chromium at desktop (1280px) and mobile
(390px) widths, from a clean database, with a throwaway script kept outside the repo.
