"""SQLite storage layer for token-ledger with idempotent deduplication."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

from token_ledger.core.models import UsageRecord

DEFAULT_GLOBAL_DB_PATH = Path.home() / ".token-ledger" / "ledger.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    tool TEXT NOT NULL,
    project TEXT NOT NULL,
    session_id TEXT NOT NULL,
    model TEXT NOT NULL,
    routing_strategy TEXT NOT NULL,
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    cache_read_tokens INTEGER NOT NULL CHECK (cache_read_tokens >= 0),
    cache_write_tokens INTEGER NOT NULL CHECK (cache_write_tokens >= 0),
    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
    step_index INTEGER NOT NULL DEFAULT -1
);
CREATE INDEX IF NOT EXISTS idx_usage_logs_tool ON usage_logs(tool);
CREATE INDEX IF NOT EXISTS idx_usage_logs_project ON usage_logs(project);
CREATE INDEX IF NOT EXISTS idx_usage_logs_strategy ON usage_logs(routing_strategy);
CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_logs_dedup
    ON usage_logs(tool, session_id, step_index)
    WHERE step_index >= 0;
"""


UPSERT_SQL = """
INSERT INTO usage_logs (
    timestamp, tool, project, session_id, model, routing_strategy,
    input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, step_index
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(tool, session_id, step_index) WHERE step_index >= 0 DO UPDATE SET
    timestamp = excluded.timestamp,
    project = excluded.project,
    model = excluded.model,
    routing_strategy = excluded.routing_strategy,
    input_tokens = excluded.input_tokens,
    cache_read_tokens = excluded.cache_read_tokens,
    cache_write_tokens = excluded.cache_write_tokens,
    output_tokens = excluded.output_tokens
WHERE (
    excluded.input_tokens
    + excluded.cache_read_tokens
    + excluded.cache_write_tokens
    + excluded.output_tokens
) > (
    usage_logs.input_tokens
    + usage_logs.cache_read_tokens
    + usage_logs.cache_write_tokens
    + usage_logs.output_tokens
)
"""


class LedgerDB:
    """Parameterized SQLite persistence wrapper for UsageRecord items."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, timeout=5.0)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(usage_logs)").fetchall()}
            if "step_index" not in cols:
                conn.execute(
                    "ALTER TABLE usage_logs ADD COLUMN step_index INTEGER NOT NULL DEFAULT -1"
                )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_logs_dedup
                    ON usage_logs(tool, session_id, step_index)
                    WHERE step_index >= 0
                """
            )

    def insert_record(self, record: UsageRecord) -> int:
        """Insert or upgrade a single validated UsageRecord (0 if unchanged)."""
        params = (
            record.timestamp,
            record.tool,
            record.project,
            record.session_id,
            record.model,
            record.routing_strategy,
            record.input_tokens,
            record.cache_read_tokens,
            record.cache_write_tokens,
            record.output_tokens,
            record.step_index,
        )
        with self._connect() as conn:
            cursor = conn.execute(UPSERT_SQL, params)
            if cursor.rowcount == 0:
                return 0
            assert cursor.lastrowid is not None
            return int(cursor.lastrowid)

    def insert_many(self, records: Iterable[UsageRecord]) -> int:
        """Batch-upsert records idempotently and return count of inserted/upgraded rows."""
        rows = [
            (
                r.timestamp,
                r.tool,
                r.project,
                r.session_id,
                r.model,
                r.routing_strategy,
                r.input_tokens,
                r.cache_read_tokens,
                r.cache_write_tokens,
                r.output_tokens,
                r.step_index,
            )
            for r in records
        ]
        if not rows:
            return 0
        with self._connect() as conn:
            before = conn.total_changes
            conn.executemany(UPSERT_SQL, rows)
            return conn.total_changes - before

    def list_records(
        self,
        *,
        tool: str | None = None,
        project: str | None = None,
        model: str | None = None,
        strategy: str | None = None,
    ) -> list[UsageRecord]:
        """Query stored usage records with optional exact-match filters."""
        clauses: list[str] = []
        params: list[str] = []
        if tool is not None:
            clauses.append("tool = ?")
            params.append(tool)
        if project is not None:
            clauses.append("project = ?")
            params.append(project)
        if model is not None:
            clauses.append("model = ?")
            params.append(model)
        if strategy is not None:
            clauses.append("routing_strategy = ?")
            params.append(strategy)

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT timestamp, tool, project, session_id, model, routing_strategy, "
            "input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, step_index "
            f"FROM usage_logs{where} ORDER BY id ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            UsageRecord(
                timestamp=str(row[0]),
                tool=str(row[1]),
                project=str(row[2]),
                session_id=str(row[3]),
                model=str(row[4]),
                routing_strategy=str(row[5]),
                input_tokens=int(row[6]),
                cache_read_tokens=int(row[7]),
                cache_write_tokens=int(row[8]),
                output_tokens=int(row[9]),
                step_index=int(row[10]),
            )
            for row in rows
        ]
