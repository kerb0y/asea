"""SQLite storage untuk run ASEA dan label audit.

Standard library saja, tanpa biaya. Menyimpan ringkasan run, attempt,
panggilan LLM, dan label audit patch manual. Report JSON lengkap tetap
disimpan sebagai teks supaya tidak ada informasi yang hilang.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    config TEXT NOT NULL,
    status TEXT NOT NULL,
    issue TEXT,
    duration_s REAL,
    context_tokens_approx INTEGER,
    token_budget INTEGER,
    original_unchanged INTEGER,
    report_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    attempt INTEGER NOT NULL,
    diff TEXT,
    patch_valid INTEGER,
    patch_applied INTEGER,
    failure_class TEXT,
    tests_passed INTEGER,
    tests_total INTEGER,
    PRIMARY KEY (run_id, attempt)
);
CREATE TABLE IF NOT EXISTS llm_calls (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    seq INTEGER NOT NULL,
    provider TEXT, model TEXT, operation TEXT,
    input_tokens_approx INTEGER, output_tokens_approx INTEGER,
    latency_s REAL, cost_usd REAL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS audit_labels (
    instance_id TEXT NOT NULL,
    diff_hash TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    label TEXT NOT NULL CHECK (label IN
        ('correct','plausible_overfitting','incorrect','uncertain')),
    note TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (instance_id, diff_hash, reviewer)
);
"""


def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def run_id_for(report: dict) -> str:
    payload = json.dumps(report, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def store_run(conn: sqlite3.Connection, report: dict) -> str:
    rid = run_id_for(report)
    conn.execute(
        "INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)",
        (rid, datetime.now(timezone.utc).isoformat(), report.get("config"),
         report.get("status"), report.get("issue"), report.get("duration_s"),
         report.get("context_tokens_approx"), report.get("token_budget"),
         int(report.get("original_repo_hash_before")
             == report.get("original_repo_hash_after")),
         json.dumps(report)))
    conn.execute("DELETE FROM attempts WHERE run_id=?", (rid,))
    for att in report.get("attempts", []):
        tests = att.get("tests") or {}
        conn.execute(
            "INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?)",
            (rid, att.get("attempt"), att.get("diff"),
             int(bool(att.get("patch_valid"))), int(bool(att.get("patch_applied"))),
             att.get("failure_class"), tests.get("passed"), tests.get("total")))
    conn.execute("DELETE FROM llm_calls WHERE run_id=?", (rid,))
    for seq, call in enumerate(report.get("llm_calls", [])):
        conn.execute(
            "INSERT INTO llm_calls VALUES (?,?,?,?,?,?,?,?,?)",
            (rid, seq, call.get("provider"), call.get("model"),
             call.get("operation"), call.get("input_tokens_approx"),
             call.get("output_tokens_approx"), call.get("latency_s"),
             call.get("cost_usd")))
    conn.commit()
    return rid


def list_runs(conn: sqlite3.Connection, limit: int = 20) -> list:
    rows = conn.execute(
        "SELECT run_id, created_at, config, status, duration_s FROM runs "
        "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT report_json FROM runs WHERE run_id=?",
                       (run_id,)).fetchone()
    return json.loads(row["report_json"]) if row else None


def summary(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT config, status, COUNT(*) AS n FROM runs "
        "GROUP BY config, status").fetchall()
    labels = conn.execute(
        "SELECT label, COUNT(*) AS n FROM audit_labels GROUP BY label").fetchall()
    return {"runs": [dict(r) for r in rows],
            "audit_labels": [dict(r) for r in labels]}


def store_audit_label(conn: sqlite3.Connection, instance_id: str, diff: str,
                      reviewer: str, label: str, note: str = "") -> str:
    diff_hash = hashlib.sha256((diff or "").encode()).hexdigest()[:16]
    conn.execute(
        "INSERT OR REPLACE INTO audit_labels VALUES (?,?,?,?,?,?)",
        (instance_id, diff_hash, reviewer, label, note,
         datetime.now(timezone.utc).isoformat()))
    conn.commit()
    return diff_hash


def all_runs(conn: sqlite3.Connection, limit: int = 50) -> list:
    rows = conn.execute(
        "SELECT report_json FROM runs ORDER BY created_at DESC LIMIT ?",
        (limit,)).fetchall()
    return [json.loads(r["report_json"]) for r in rows]


def export_audit_csv(conn: sqlite3.Connection, path) -> int:
    import csv
    rows = conn.execute(
        "SELECT instance_id, diff_hash, reviewer, label, note, created_at "
        "FROM audit_labels ORDER BY instance_id, reviewer").fetchall()
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["instance_id", "diff_hash", "reviewer", "label",
                         "note", "created_at"])
        for row in rows:
            writer.writerow([row[k] for k in row.keys()])
    return len(rows)


def import_audit_csv(conn: sqlite3.Connection, path) -> int:
    import csv
    count = 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            conn.execute(
                "INSERT OR REPLACE INTO audit_labels VALUES (?,?,?,?,?,?)",
                (row["instance_id"], row["diff_hash"], row["reviewer"],
                 row["label"], row.get("note", ""),
                 row.get("created_at") or datetime.now(timezone.utc).isoformat()))
            count += 1
    conn.commit()
    return count
