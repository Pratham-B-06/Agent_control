"""FastAPI app: dashboard snapshot, run controls, and the single HTML page (SPEC 14).

Milestone 2 endpoints only: dashboard, runs, step, stop, reset. (resolve/evidence
arrive in M3.) The gateway stays an internal service, not a public endpoint.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .engine import Engine

app = FastAPI(title="Conflicting-Agent Control")
engine = Engine("app.db")

FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

# Remember the most recently created run so the snapshot endpoint needs no id.
STATE = {"current_run": None}


class CreateRun(BaseModel):
    mode: str
    scenario: str
    seed: int = 0
    cap: int = 8
    threshold: int = 3
    cooldown: int = 30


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
    engine.stop(run_id)
    return engine.snapshot(run_id)


@app.post("/api/runs/{run_id}/reset")
def reset(run_id: str):
    engine.reset(run_id)
    return engine.snapshot(run_id)
