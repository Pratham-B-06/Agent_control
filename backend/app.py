"""FastAPI app: dashboard snapshot, run controls, and the single HTML page (SPEC 14).

Endpoints: dashboard, runs, step, stop, reset, evidence, resolve. The gateway stays
an internal service, not a public endpoint.
"""

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .engine import Engine

app = FastAPI(title="Conflicting-Agent Control")
# In-memory: run queues and clocks live in memory too, so a restart starts a clean demo (SPEC 6).
engine = Engine(":memory:")

FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

# Remember the most recently created run so the snapshot endpoint needs no id.
STATE = {"current_run": None}


class CreateRun(BaseModel):
    mode: Literal["unprotected", "cooldown", "evidence_aware"]
    scenario: Literal["A", "B", "C", "D"]
    seed: int = 0
    cap: int = Field(8, ge=1)
    threshold: int = Field(3, ge=2)
    cooldown: int = Field(30, ge=0)


class Evidence(BaseModel):
    sub_id: str
    fact: str


class Resolve(BaseModel):
    chosen_status: str
    reason: str
    sub_version: int
    evidence_revision: int


@app.get("/")
def index():
    return FileResponse(FRONTEND)


@app.post("/api/runs")
def create_run(body: CreateRun):
    run_id = engine.create_run(body.mode, body.scenario, seed=body.seed, cap=body.cap,
                               threshold=body.threshold, cooldown=body.cooldown)
    STATE["current_run"] = run_id
    return engine.snapshot(run_id)


@app.get("/api/dashboard")
def dashboard(run_id: str | None = None):
    rid = run_id or STATE["current_run"]
    if not rid:
        return {"run": None, "subscriptions": [], "timeline": [], "incidents": [],
                "notifications": {"worker": 0, "reviewer": 0, "committed_transitions": 0}}
    try:
        return engine.snapshot(rid)
    except KeyError:
        raise HTTPException(404, "no such run")


@app.post("/api/runs/{run_id}/step")
def step(run_id: str):
    try:
        return engine.step(run_id)
    except KeyError:
        raise HTTPException(404, "no such run")


@app.post("/api/runs/{run_id}/stop")
def stop(run_id: str):
    try:
        engine.stop(run_id)
        return engine.snapshot(run_id)
    except KeyError:
        raise HTTPException(404, "no such run")


@app.post("/api/runs/{run_id}/reset")
def reset(run_id: str):
    try:
        engine.reset(run_id)
        return engine.snapshot(run_id)
    except KeyError:
        raise HTTPException(404, "no such run")


@app.post("/api/runs/{run_id}/evidence")
def evidence(run_id: str, body: Evidence):
    """Trusted mock business-fact change (SPEC 8) — a scenario control, not a worker tool."""
    try:
        res = engine.apply_evidence(run_id, body.sub_id, body.fact)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"result": res, **engine.snapshot(run_id)}


@app.post("/api/incidents/{incident_id}/resolve")
def resolve(incident_id: int, body: Resolve):
    """One resolution path for agent_conflict and evidence_change incidents (SPEC 11)."""
    try:
        return engine.resolve_incident(incident_id, body.chosen_status, body.reason,
                                       body.sub_version, body.evidence_revision)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        # Stale versions or a closed incident: the reviewer must reload and decide again.
        raise HTTPException(409, str(e))
