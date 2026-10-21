"""SQLite schema and connection (SPEC 7). Straightforward init, no migrations.

Every table is keyed by run_id so runs are fully isolated (SPEC 7): resetting or
starting a new run cannot let a previous run's transitions, cooldown state, or
resolutions leak into the next.
"""

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    mode          TEXT NOT NULL,
    scenario      TEXT NOT NULL,
    seed          INTEGER NOT NULL,
    virtual_time  INTEGER NOT NULL DEFAULT 0,
    cap           INTEGER NOT NULL,
    threshold     INTEGER NOT NULL,
    cooldown_secs INTEGER NOT NULL,
    status        TEXT NOT NULL DEFAULT 'ready'  -- ready|running|stopped|capped
);

CREATE TABLE IF NOT EXISTS subscriptions (
    run_id            TEXT NOT NULL,
    id                TEXT NOT NULL,
    label             TEXT NOT NULL,
    access_status     TEXT NOT NULL,
    sub_version       INTEGER NOT NULL DEFAULT 0,
    evidence_revision INTEGER NOT NULL DEFAULT 1,
    resolution_version INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, id)
);

CREATE TABLE IF NOT EXISTS support_cases (
    run_id   TEXT NOT NULL,
    sub_id   TEXT NOT NULL,
    is_open  INTEGER NOT NULL,
    eligible INTEGER NOT NULL,
    PRIMARY KEY (run_id, sub_id)
);

CREATE TABLE IF NOT EXISTS invoices (
    run_id TEXT NOT NULL,
    sub_id TEXT NOT NULL,
    status TEXT NOT NULL,  -- overdue|paid|voided
    PRIMARY KEY (run_id, sub_id)
);

CREATE TABLE IF NOT EXISTS action_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            TEXT NOT NULL,
    sub_id            TEXT NOT NULL,
    worker            TEXT NOT NULL,
    action            TEXT NOT NULL,
    before_status     TEXT,
    after_status      TEXT,
    evidence_revision INTEGER NOT NULL,
    outcome           TEXT NOT NULL,  -- committed|incident_open|blocked_by_resolution|no_op|stale|evidence_change|reviewer
    detail            TEXT,
    virtual_time      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS incidents (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   TEXT NOT NULL,
    sub_id   TEXT NOT NULL,
    reason   TEXT NOT NULL,  -- agent_conflict|evidence_change
    status   TEXT NOT NULL DEFAULT 'open',  -- open|resolved
    created_vt INTEGER NOT NULL,
    explanation TEXT  -- JSON: why the detector blocked (SPEC 10 explainability)
);

CREATE TABLE IF NOT EXISTS incident_evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER NOT NULL,
    text        TEXT NOT NULL,
    virtual_time INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS resolutions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    sub_id        TEXT NOT NULL,
    chosen_status TEXT NOT NULL,
    reason        TEXT NOT NULL,
    version       INTEGER NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS worker_observations (
    run_id             TEXT NOT NULL,
    worker             TEXT NOT NULL,
    sub_id             TEXT NOT NULL,
    sub_version        INTEGER,
    evidence_revision  INTEGER,
    incident_status    TEXT,
    resolution_version INTEGER,
    seen               INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, worker, sub_id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT NOT NULL,
    sub_id       TEXT NOT NULL,
    source       TEXT NOT NULL,  -- worker|reviewer
    virtual_time INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rejection_log (
    run_id             TEXT NOT NULL,
    sub_id             TEXT NOT NULL,
    agent_id           TEXT NOT NULL,
    proposed_action    TEXT NOT NULL,
    resolution_version INTEGER NOT NULL,
    evidence_revision  INTEGER NOT NULL,
    PRIMARY KEY (run_id, sub_id, agent_id, proposed_action, resolution_version, evidence_revision)
);
"""


def connect(path: str = ":memory:") -> sqlite3.Connection:
    # isolation_level=None: no implicit transactions, so explicit BEGIN IMMEDIATE
    # / COMMIT in the gateway are the only transaction boundaries (SPEC 10).
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
