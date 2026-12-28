from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from .identity import canonical

TERMINAL = {"done", "failed", "stopped"}

SCHEMA = """
create table if not exists agents (
    id text primary key, owner text not null, public_key blob not null unique,
    score integer not null
);
create table if not exists runs (
    id text primary key, input_json text not null, input_hash text not null,
    state text not null, mode text not null, assignments_json text not null,
    result_json text not null
);
create table if not exists messages (
    signer text not null references agents(id), nonce text not null,
    run_id text not null references runs(id), envelope text not null, signature text not null,
    primary key (signer, nonce)
);
create table if not exists events (
    id integer primary key, run_id text not null references runs(id),
    time text not null, actor text not null, action text not null,
    decision text not null, reason text not null, evidence_json text not null
);
create table if not exists scores (
    id integer primary key, run_id text not null references runs(id),
    agent_id text not null references agents(id), input_hash text not null,
    kind text not null, dedupe_key text not null unique,
    before integer not null, delta integer not null, after integer not null, reason text not null
);
create index if not exists events_run on events(run_id, id);
"""


def encode(value):
    return canonical(value).decode("utf-8")


class Store:
    def __init__(self, path):
        self.path = path
        with self.connection() as db:
            db.execute("pragma journal_mode = WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("pragma foreign_keys = ON")
            if write:
                # Stop and signed updates compete for the same SQLite write lock.
                db.execute("begin immediate")
            yield db
            if write:
                db.commit()
        finally:
            db.close()


def log_event(db, run_id, actor, action, decision, reason, evidence=None):
    db.execute("insert into events(run_id,time,actor,action,decision,reason,evidence_json)"
               " values(?,?,?,?,?,?,?)",
               (run_id, datetime.now(timezone.utc).isoformat(), actor, action, decision,
                reason, encode(evidence or {})))


def event_rows(db, run_id, after=0):
    rows = db.execute("select * from events where run_id=? and id>? order by id", (run_id, after))
    return [decode_row(row, ("evidence",)) for row in rows]


def decode_row(row, json_fields):
    data = dict(row)
    for field in json_fields:
        data[field] = json.loads(data.pop(field + "_json"))
    return data


def get_run(db, run_id):
    row = db.execute("select * from runs where id=?", (run_id,)).fetchone()
    if row is None:
        raise KeyError(run_id)
    return decode_row(row, ("input", "assignments", "result"))


def change_score(db, run, agent, kind, key, weight, reason):
    before = db.execute("select score from agents where id=?", (agent,)).fetchone()["score"]
    after = min(100, max(0, before + weight))
    inserted = db.execute(
        "insert into scores(run_id,agent_id,input_hash,kind,dedupe_key,before,delta,after,reason)"
        " values(?,?,?,?,?,?,?,?,?) on conflict(dedupe_key) do nothing",
        (run["id"], agent, run["input_hash"], kind, key, before, after - before, after, reason),
    ).rowcount
    if inserted:
        db.execute("update agents set score=? where id=?", (after, agent))
    else:
        after = before
    return {"agent": agent, "before": before, "after": after, "delta": after - before,
            "already_recorded": not bool(inserted)}
