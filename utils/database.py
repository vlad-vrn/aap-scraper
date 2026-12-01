"""
SQLite storage: one local file (config.DB_PATH, default data/calls.db), nothing to install.

Three tables:
  - calls     : one row per call, with the same COLUMNS as the CSV (utils/storage.py),
                unique on (source, source_id) so weekly runs never create duplicates.
                content_hash tells if a call changed since the last run (new deadline...),
                first_seen / last_seen tell when we first and last saw it.
  - runs      : one row per run of main.py (ok / partial / failed).
  - run_stats : per run and per source: calls read, kept, new, updated, unchanged,
                number of requests, duration, error. This is the statistics table.

The team database (embeddings, researchers, matching) can read these tables directly,
or copy them: the key to use is (source, source_id).
"""
import hashlib
import json
import os
import sqlite3
from datetime import datetime

from utils.storage import COLUMNS, PARIS

# collected_at changes at every run: it is not part of the content of a call
HASHED_COLUMNS = [column for column in COLUMNS if column != "collected_at"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id            INTEGER PRIMARY KEY,
    {columns},
    content_hash  TEXT,
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL,
    last_run_id   INTEGER,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_calls_state ON calls(state);
CREATE INDEX IF NOT EXISTS idx_calls_deadline ON calls(deadline);

CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT              -- running | ok | partial | failed
);

CREATE TABLE IF NOT EXISTS run_stats (
    run_id      INTEGER NOT NULL REFERENCES runs(id),
    source      TEXT NOT NULL,
    fetched     INTEGER DEFAULT 0, -- calls read from the source
    kept        INTEGER DEFAULT 0, -- after the filters (not closed, research themes...)
    inserted    INTEGER DEFAULT 0, -- new calls
    updated     INTEGER DEFAULT 0, -- calls that changed since the last run
    unchanged   INTEGER DEFAULT 0,
    requests    INTEGER DEFAULT 0, -- HTTP requests made (robots.txt included)
    duration_s  REAL,
    error       TEXT,              -- e.g. "Blocked: HTTP 403 ..." or "skipped: ..."
    PRIMARY KEY (run_id, source)
);
""".format(columns=",\n    ".join(column + " TEXT" for column in COLUMNS))


def now_iso():
    return datetime.now(PARIS).isoformat(timespec="seconds")


def content_hash(record):
    """Fingerprint of a call: it changes when any of its fields changes."""
    values = [record.get(column, "") for column in HASHED_COLUMNS]
    return hashlib.sha1(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


class Database:
    def __init__(self, path):
        if path != ":memory:":
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    # ---------- runs ----------

    def start_run(self):
        cursor = self.conn.execute("INSERT INTO runs(started_at, status) VALUES (?, 'running')", (now_iso(),))
        self.conn.commit()
        return cursor.lastrowid

    def finish_run(self, run_id, status):
        self.conn.execute("UPDATE runs SET finished_at=?, status=? WHERE id=?", (now_iso(), status, run_id))
        self.conn.commit()

    def save_stats(self, run_id, source, stats):
        names = ["run_id", "source"] + list(stats)
        self.conn.execute(
            "INSERT OR REPLACE INTO run_stats(" + ",".join(names) + ") VALUES ("
            + ",".join("?" * len(names)) + ")",
            [run_id, source] + list(stats.values()))
        self.conn.commit()

    # ---------- calls ----------

    def upsert_calls(self, records, run_id):
        """Insert new calls, update the ones that changed. Returns the counts."""
        counts = {"inserted": 0, "updated": 0, "unchanged": 0}
        now = now_iso()
        for record in records:
            values = [str(record.get(column, "")) for column in COLUMNS]
            fingerprint = content_hash(record)
            row = self.conn.execute("SELECT id, content_hash FROM calls WHERE source=? AND source_id=?",
                                    (record["source"], record["source_id"])).fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO calls(" + ",".join(COLUMNS) + ", content_hash, first_seen, last_seen, last_run_id)"
                    " VALUES (" + ",".join("?" * len(COLUMNS)) + ", ?, ?, ?, ?)",
                    values + [fingerprint, now, now, run_id])
                counts["inserted"] += 1
            elif row["content_hash"] != fingerprint:
                self.conn.execute(
                    "UPDATE calls SET " + ",".join(column + "=?" for column in COLUMNS)
                    + ", content_hash=?, last_seen=?, last_run_id=? WHERE id=?",
                    values + [fingerprint, now, run_id, row["id"]])
                counts["updated"] += 1
            else:
                self.conn.execute("UPDATE calls SET last_seen=?, last_run_id=? WHERE id=?", (now, run_id, row["id"]))
                counts["unchanged"] += 1
        self.conn.commit()
        return counts

    def count_by(self, column):
        if column not in ("source", "state"):
            raise ValueError(column)
        return self.conn.execute(
            "SELECT " + column + ", COUNT(*) AS n FROM calls GROUP BY " + column + " ORDER BY n DESC").fetchall()
