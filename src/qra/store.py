"""Audit log and monitoring metrics in SQLite.

Every run is stored: question, sources, latencies, verifier flags, the engineer's
decision and comment. Edited and rejected answers are also exported as new
evaluation cases, so expert feedback grows the test set.
"""

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
FEEDBACK_FILE = ROOT / "data" / "feedback_cases.jsonl"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL,          -- pending_review | approved | edited | rejected | refused
    top_score REAL,
    retrieval_ms REAL,
    llm_ms REAL,
    sources TEXT,                  -- JSON list of "file p.N"
    draft TEXT,
    flags TEXT,                    -- JSON list
    final_answer TEXT,
    comment TEXT,
    reviewed_at TEXT,
    passages TEXT                  -- JSON list of {source_file, page, text, score}
)"""


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def locked(method):
    def wrapper(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)

    wrapper.__name__ = method.__name__
    wrapper.__doc__ = method.__doc__
    return wrapper


class RunStore:
    def __init__(self, path):
        # FastAPI runs sync endpoints in a thread pool: one lock serializes access to the connection
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute(SCHEMA)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(runs)")}
        if "passages" not in columns:  # databases created before the column existed
            self.db.execute("ALTER TABLE runs ADD COLUMN passages TEXT")

    @locked
    def record_run(self, run_id, question, state):
        status = "refused" if state.get("decision") == "refused" else "pending_review"
        self.db.execute(
            "INSERT INTO runs (run_id, created_at, question, status, top_score, retrieval_ms, llm_ms,"
            " sources, draft, flags, passages) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                now(),
                question,
                status,
                state.get("top_score"),
                state.get("retrieval_ms"),
                state.get("llm_ms"),
                json.dumps(
                    [f"{p['source_file']} p.{p['page']}" for p in state.get("passages", [])]
                ),
                state.get("draft"),
                json.dumps(state.get("flags", [])),
                json.dumps(state.get("passages", []), ensure_ascii=False),
            ),
        )
        self.db.commit()
        return status

    @locked
    def record_review(self, run_id, state):
        self.db.execute(
            "UPDATE runs SET status=?, final_answer=?, comment=?, reviewed_at=? WHERE run_id=?",
            (state["decision"], state.get("final_answer"), state.get("comment", ""), now(), run_id),
        )
        self.db.commit()
        if state["decision"] in ("edited", "rejected"):
            self.export_feedback(run_id)

    def export_feedback(self, run_id, path=None):
        """An engineer correction becomes an evaluation case for the next version."""
        run = self.get(run_id)
        case = {
            "question": run["question"],
            "rejected_answer": run["draft"],
            "expert_answer": run["final_answer"],
            "expert_comment": run["comment"],
            "sources_shown": run["sources"],
            "decision": run["status"],
            "run_id": run_id,
        }
        with open(path or FEEDBACK_FILE, "a") as f:
            f.write(json.dumps(case, ensure_ascii=False) + "\n")

    @locked
    def get(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        run = dict(row)
        run["sources"] = json.loads(run["sources"] or "[]")
        run["flags"] = json.loads(run["flags"] or "[]")
        run["passages"] = json.loads(run["passages"] or "[]")
        return run

    @locked
    def list(self, status=None, limit=100):
        query, args = "SELECT run_id FROM runs", ()
        if status:
            query, args = query + " WHERE status=?", (status,)
        rows = self.db.execute(query + " ORDER BY created_at DESC LIMIT ?", (*args, limit))
        return [self.get(r["run_id"]) for r in rows.fetchall()]

    @locked
    def metrics(self):
        runs = self.list(limit=10_000)
        reviewed = [r for r in runs if r["status"] in ("approved", "edited", "rejected")]
        answered = [r for r in runs if r["status"] != "refused"]

        def rate(part, whole):
            return round(len(part) / len(whole), 3) if whole else None

        return {
            "runs": len(runs),
            "pending_review": sum(r["status"] == "pending_review" for r in runs),
            "refusal_rate": rate([r for r in runs if r["status"] == "refused"], runs),
            "approval_rate": rate([r for r in reviewed if r["status"] == "approved"], reviewed),
            "edit_rate": rate([r for r in reviewed if r["status"] == "edited"], reviewed),
            "rejection_rate": rate([r for r in reviewed if r["status"] == "rejected"], reviewed),
            "flagged_rate": rate([r for r in answered if r["flags"]], answered),
            "median_retrieval_ms": (
                round(median(r["retrieval_ms"] for r in runs), 1) if runs else None
            ),
            "median_llm_ms": round(median(r["llm_ms"] for r in answered), 1) if answered else None,
        }
