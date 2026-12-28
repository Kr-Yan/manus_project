"""SQLite WAL persistence layer for sessions, checkpoints, approvals, events, and plugins."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS sessions (
  id                     TEXT PRIMARY KEY,
  title                  TEXT NOT NULL,
  planner_mode           TEXT NOT NULL DEFAULT 'live',
  model_id               TEXT,
  status                 TEXT NOT NULL DEFAULT 'IDLE',
  current_step           INTEGER NOT NULL DEFAULT 0,
  tool_calls_used        INTEGER NOT NULL DEFAULT 0,
  messages_json          TEXT NOT NULL DEFAULT '[]',
  pending_queue_json     TEXT NOT NULL DEFAULT '[]',
  active_plugin_revision INTEGER NOT NULL DEFAULT 0,
  error_message          TEXT,
  created_at             TEXT NOT NULL,
  updated_at             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id           TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  step_index           INTEGER NOT NULL,
  phase                TEXT NOT NULL,
  status               TEXT NOT NULL,
  messages_json        TEXT NOT NULL,
  pending_queue_json   TEXT NOT NULL,
  plugin_snapshot_json TEXT NOT NULL,
  created_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_session_step
  ON checkpoints(session_id, step_index, id);

CREATE TABLE IF NOT EXISTS approvals (
  id              TEXT PRIMARY KEY,
  session_id      TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  step_index      INTEGER NOT NULL,
  plugin_id       TEXT NOT NULL,
  tool_call_id    TEXT NOT NULL,
  tool_name       TEXT NOT NULL,
  tool_args_json  TEXT NOT NULL,
  reason          TEXT NOT NULL,
  risk_level      TEXT NOT NULL DEFAULT 'medium',
  decision        TEXT NOT NULL DEFAULT 'PENDING',
  decision_note   TEXT,
  created_at      TEXT NOT NULL,
  resolved_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_approvals_session_pending
  ON approvals(session_id, decision);

CREATE TABLE IF NOT EXISTS events (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id   TEXT,
  step_index   INTEGER,
  event_type   TEXT NOT NULL,
  severity     TEXT NOT NULL DEFAULT 'info',
  payload_json TEXT NOT NULL,
  created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session_seq
  ON events(session_id, id);

CREATE TABLE IF NOT EXISTS plugins (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  version         TEXT NOT NULL,
  kind            TEXT NOT NULL,
  install_path    TEXT NOT NULL,
  manifest_json   TEXT NOT NULL,
  enabled         INTEGER NOT NULL DEFAULT 1,
  config_json     TEXT NOT NULL DEFAULT '{}',
  config_revision INTEGER NOT NULL DEFAULT 1,
  runtime_status  TEXT NOT NULL DEFAULT 'STOPPED',
  last_error      TEXT,
  installed_at    TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_meta (
  key       TEXT PRIMARY KEY,
  int_value INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO runtime_meta (key, int_value) VALUES ('global_plugin_revision', 0);
"""


class Database:
    """Thread-safe SQLite WAL repository with atomic transaction support."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def recover_interrupted_sessions(self) -> int:
        """Downgrade any sessions left in RUNNING after an unexpected host restart to PAUSED."""
        now = utc_now()
        recovered = 0
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT id, current_step FROM sessions WHERE status = 'RUNNING'"
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE sessions SET status = 'PAUSED', updated_at = ? WHERE id = ?",
                    (now, row["id"]),
                )
                conn.execute(
                    """
                    INSERT INTO events (session_id, step_index, event_type, severity, payload_json, created_at)
                    VALUES (?, ?, 'RECOVERED_AFTER_RESTART', 'warn', ?, ?)
                    """,
                    (
                        row["id"],
                        row["current_step"],
                        json.dumps({"message": "Session recovered as PAUSED after host restart."}),
                        now,
                    ),
                )
                recovered += 1
        return recovered

    def has_runtime_flag(self, key: str) -> bool:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT int_value FROM runtime_meta WHERE key = ?", (key,)
            ).fetchone()
            return bool(row and int(row["int_value"]) != 0)

    def set_runtime_flag(self, key: str, value: int = 1) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO runtime_meta (key, int_value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET int_value = excluded.int_value",
                (key, int(value)),
            )

    def record_runtime_event_once_atomic(
        self,
        flag_key: str,
        event_type: str,
        payload: dict[str, Any],
        severity: str = "warn",
    ) -> dict[str, Any] | None:
        """Atomically set a dedup flag in runtime_meta and append the audit event in ONE SQLite tx."""
        now = utc_now()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT int_value FROM runtime_meta WHERE key = ?", (flag_key,)
            ).fetchone()
            if row and int(row["int_value"]) != 0:
                return None
            conn.execute(
                "INSERT INTO runtime_meta (key, int_value) VALUES (?, 1) "
                "ON CONFLICT(key) DO UPDATE SET int_value = 1",
                (flag_key,),
            )
            cur = conn.execute(
                """
                INSERT INTO events (session_id, step_index, event_type, severity, payload_json, created_at)
                VALUES (NULL, NULL, ?, ?, ?, ?)
                """,
                (event_type, severity, json.dumps(payload, ensure_ascii=False), now),
            )
            ev_id = int(cur.lastrowid)
            return {
                "id": ev_id,
                "session_id": None,
                "step_index": None,
                "event_type": event_type,
                "severity": severity,
                "payload": payload,
                "created_at": now,
            }

    # ---------- Event Helpers ----------
    def append_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        session_id: str | None = None,
        step_index: int | None = None,
        severity: str = "info",
        conn: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        payload_str = json.dumps(payload, ensure_ascii=False)
        if conn is not None:
            cur = conn.execute(
                """
                INSERT INTO events (session_id, step_index, event_type, severity, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (session_id, step_index, event_type, severity, payload_str, now),
            )
            event_id = cur.lastrowid
        else:
            with self.transaction() as c:
                cur = c.execute(
                    """
                    INSERT INTO events (session_id, step_index, event_type, severity, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, step_index, event_type, severity, payload_str, now),
                )
                event_id = cur.lastrowid
        return {
            "id": event_id,
            "session_id": session_id,
            "step_index": step_index,
            "event_type": event_type,
            "severity": severity,
            "payload": payload,
            "created_at": now,
        }

    def list_events(
        self,
        session_id: str | None = None,
        after_id: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            if session_id:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE (session_id = ? OR session_id IS NULL) AND id > ?
                    ORDER BY id ASC LIMIT ?
                    """,
                    (session_id, after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (after_id, limit),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "step_index": r["step_index"],
                "event_type": r["event_type"],
                "severity": r["severity"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ---------- Session & Checkpoint Helpers ----------
    def create_session(
        self,
        title: str,
        planner_mode: str,
        model_id: str | None,
        initial_prompt: str | None = None,
        plugin_revision: int = 0,
    ) -> dict[str, Any]:
        sid = new_id("sess")
        now = utc_now()
        messages: list[dict[str, Any]] = []
        if initial_prompt:
            messages.append({"role": "user", "content": initial_prompt, "ts": now})
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                  id, title, planner_mode, model_id, status, current_step, tool_calls_used,
                  messages_json, pending_queue_json, active_plugin_revision, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'IDLE', 0, 0, ?, '[]', ?, ?, ?)
                """,
                (
                    sid,
                    title,
                    planner_mode,
                    model_id,
                    json.dumps(messages, ensure_ascii=False),
                    plugin_revision,
                    now,
                    now,
                ),
            )
            self.append_event(
                "SESSION_CREATED",
                {"title": title, "planner_mode": planner_mode, "model_id": model_id},
                session_id=sid,
                step_index=0,
                conn=conn,
            )
        return self.get_session(sid)  # type: ignore[return-value]

    def _row_to_session(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "title": r["title"],
            "planner_mode": r["planner_mode"],
            "model_id": r["model_id"],
            "status": r["status"],
            "current_step": r["current_step"],
            "tool_calls_used": r["tool_calls_used"],
            "messages": json.loads(r["messages_json"]),
            "pending_queue": json.loads(r["pending_queue_json"]),
            "active_plugin_revision": r["active_plugin_revision"],
            "error_message": r["error_message"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._row_to_session(row) if row else None

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC").fetchall()
        return [self._row_to_session(r) for r in rows]

    def list_active_session_ids(self) -> list[str]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT id FROM sessions WHERE status IN ('RUNNING', 'AWAITING_APPROVAL', 'PAUSED')"
            ).fetchall()
        return [r["id"] for r in rows]

    def save_checkpoint_atomic(
        self,
        session_id: str,
        *,
        status: str,
        current_step: int,
        tool_calls_used: int,
        messages: list[dict[str, Any]],
        pending_queue: list[dict[str, Any]],
        active_plugin_revision: int,
        phase: str,
        plugin_snapshot: list[dict[str, Any]],
        error_message: str | None = None,
        extra_events: list[tuple[str, dict[str, Any], str]] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        now = utc_now()
        msg_str = json.dumps(messages, ensure_ascii=False)
        queue_str = json.dumps(pending_queue, ensure_ascii=False)
        snap_str = json.dumps(plugin_snapshot, ensure_ascii=False)
        emitted: list[dict[str, Any]] = []
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE sessions
                SET status = ?, current_step = ?, tool_calls_used = ?,
                    messages_json = ?, pending_queue_json = ?,
                    active_plugin_revision = ?, error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    current_step,
                    tool_calls_used,
                    msg_str,
                    queue_str,
                    active_plugin_revision,
                    error_message,
                    now,
                    session_id,
                ),
            )
            cur = conn.execute(
                """
                INSERT INTO checkpoints (
                  session_id, step_index, phase, status,
                  messages_json, pending_queue_json, plugin_snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    current_step,
                    phase,
                    status,
                    msg_str,
                    queue_str,
                    snap_str,
                    now,
                ),
            )
            checkpoint_id = cur.lastrowid
            if extra_events:
                for ev_type, payload, sev in extra_events:
                    emitted.append(
                        self.append_event(
                            ev_type,
                            payload,
                            session_id=session_id,
                            step_index=current_step,
                            severity=sev,
                            conn=conn,
                        )
                    )
        checkpoint = {
            "id": checkpoint_id,
            "session_id": session_id,
            "step_index": current_step,
            "phase": phase,
            "status": status,
            "message_count": len(messages),
            "pending_count": len(pending_queue),
            "plugin_snapshot": plugin_snapshot,
            "created_at": now,
        }
        return checkpoint, emitted

    def list_checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM checkpoints WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        results: list[dict[str, Any]] = []
        prev_snap: dict[str, dict[str, Any]] | None = None
        for r in rows:
            snap_list = json.loads(r["plugin_snapshot_json"])
            snap_map = {p["id"]: p for p in snap_list}
            diffs: list[str] = []
            if prev_snap is not None:
                all_ids = sorted(set(prev_snap.keys()) | set(snap_map.keys()))
                for pid in all_ids:
                    if pid not in prev_snap:
                        diffs.append(f"+ installed {pid}")
                    elif pid not in snap_map:
                        diffs.append(f"- uninstalled {pid}")
                    else:
                        a, b = prev_snap[pid], snap_map[pid]
                        if a.get("enabled") != b.get("enabled"):
                            state = "enabled" if b.get("enabled") else "disabled"
                            diffs.append(f"{pid}: {state}")
                        elif a.get("config_revision") != b.get("config_revision"):
                            diffs.append(
                                f"{pid}: config rev {a.get('config_revision')} -> {b.get('config_revision')}"
                            )
            prev_snap = snap_map
            msgs = json.loads(r["messages_json"])
            results.append(
                {
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "step_index": r["step_index"],
                    "phase": r["phase"],
                    "status": r["status"],
                    "message_count": len(msgs),
                    "pending_count": len(json.loads(r["pending_queue_json"])),
                    "plugin_snapshot": snap_list,
                    "plugin_diffs": diffs,
                    "created_at": r["created_at"],
                }
            )
        return results

    # ---------- Approvals ----------
    def create_approval(
        self,
        session_id: str,
        step_index: int,
        plugin_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_args: dict[str, Any],
        reason: str,
        risk_level: str = "medium",
    ) -> dict[str, Any]:
        aid = new_id("appr")
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                  id, session_id, step_index, plugin_id, tool_call_id,
                  tool_name, tool_args_json, reason, risk_level, decision, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (
                    aid,
                    session_id,
                    step_index,
                    plugin_id,
                    tool_call_id,
                    tool_name,
                    json.dumps(tool_args, ensure_ascii=False),
                    reason,
                    risk_level,
                    now,
                ),
            )
        return self.get_approval(aid)  # type: ignore[return-value]

    def _row_to_approval(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "session_id": r["session_id"],
            "step_index": r["step_index"],
            "plugin_id": r["plugin_id"],
            "tool_call_id": r["tool_call_id"],
            "tool_name": r["tool_name"],
            "tool_args": json.loads(r["tool_args_json"]),
            "reason": r["reason"],
            "risk_level": r["risk_level"],
            "decision": r["decision"],
            "decision_note": r["decision_note"],
            "created_at": r["created_at"],
            "resolved_at": r["resolved_at"],
        }

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return self._row_to_approval(row) if row else None

    def list_approvals(self, session_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
        return [self._row_to_approval(r) for r in rows]

    def resolve_approval(
        self, approval_id: str, decision: str, note: str | None = None
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET decision = ?, decision_note = ?, resolved_at = ?
                WHERE id = ? AND decision = 'PENDING'
                """,
                (decision, note, now, approval_id),
            )
        return self.get_approval(approval_id)

    def create_approval_and_checkpoint_atomic(
        self,
        *,
        session_id: str,
        step_index: int,
        plugin_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_args: dict[str, Any],
        reason: str,
        risk_level: str,
        tool_calls_used: int,
        messages: list[dict[str, Any]],
        pending_queue: list[dict[str, Any]],
        active_plugin_revision: int,
        plugin_snapshot: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Commit approval creation + session AWAITING_APPROVAL + checkpoint + event in ONE SQLite transaction (I1)."""
        aid = new_id("appr")
        now = utc_now()
        queue_with_appr = [dict(x) for x in pending_queue]
        if queue_with_appr:
            queue_with_appr[0]["approval_id"] = aid
        msg_str = json.dumps(messages, ensure_ascii=False)
        queue_str = json.dumps(queue_with_appr, ensure_ascii=False)
        snap_str = json.dumps(plugin_snapshot, ensure_ascii=False)
        args_str = json.dumps(tool_args, ensure_ascii=False)
        emitted: list[dict[str, Any]] = []
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                  id, session_id, step_index, plugin_id, tool_call_id,
                  tool_name, tool_args_json, reason, risk_level, decision, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (aid, session_id, step_index, plugin_id, tool_call_id, tool_name, args_str, reason, risk_level, now),
            )
            conn.execute(
                """
                UPDATE sessions
                SET status = 'AWAITING_APPROVAL', current_step = ?, tool_calls_used = ?,
                    messages_json = ?, pending_queue_json = ?,
                    active_plugin_revision = ?, error_message = NULL, updated_at = ?
                WHERE id = ?
                """,
                (step_index, tool_calls_used, msg_str, queue_str, active_plugin_revision, now, session_id),
            )
            conn.execute(
                """
                INSERT INTO checkpoints (
                  session_id, step_index, phase, status,
                  messages_json, pending_queue_json, plugin_snapshot_json, created_at
                ) VALUES (?, ?, 'AWAITING_APPROVAL', 'AWAITING_APPROVAL', ?, ?, ?, ?)
                """,
                (session_id, step_index, msg_str, queue_str, snap_str, now),
            )
            appr_obj = {
                "id": aid,
                "session_id": session_id,
                "step_index": step_index,
                "plugin_id": plugin_id,
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "tool_args": tool_args,
                "reason": reason,
                "risk_level": risk_level,
                "decision": "PENDING",
                "decision_note": None,
                "created_at": now,
                "resolved_at": None,
            }
            emitted.append(
                self.append_event(
                    "APPROVAL_REQUESTED",
                    appr_obj,
                    session_id=session_id,
                    step_index=step_index,
                    severity="warn",
                    conn=conn,
                )
            )
        return appr_obj, emitted

    def resolve_approval_and_checkpoint_atomic(
        self,
        *,
        session_id: str,
        approval_id: str,
        decision: str,
        note: str | None,
        next_status: str,
        step_index: int,
        tool_calls_used: int,
        messages: list[dict[str, Any]],
        pending_queue: list[dict[str, Any]],
        active_plugin_revision: int,
        plugin_snapshot: list[dict[str, Any]],
        tool_name: str,
    ) -> list[dict[str, Any]]:
        """Atomically commit approval decision + session queue/messages + checkpoint + event in ONE transaction (I1)."""
        now = utc_now()
        msg_str = json.dumps(messages, ensure_ascii=False)
        queue_str = json.dumps(pending_queue, ensure_ascii=False)
        snap_str = json.dumps(plugin_snapshot, ensure_ascii=False)
        emitted: list[dict[str, Any]] = []
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE approvals
                SET decision = ?, decision_note = ?, resolved_at = ?
                WHERE id = ? AND session_id = ? AND decision = 'PENDING'
                """,
                (decision, note, now, approval_id, session_id),
            )
            if cur.rowcount != 1:
                raise ValueError(f"Approval '{approval_id}' is no longer PENDING")
            conn.execute(
                """
                UPDATE sessions
                SET status = ?, current_step = ?, tool_calls_used = ?,
                    messages_json = ?, pending_queue_json = ?,
                    active_plugin_revision = ?, updated_at = ?
                WHERE id = ?
                """,
                (next_status, step_index, tool_calls_used, msg_str, queue_str, active_plugin_revision, now, session_id),
            )
            conn.execute(
                """
                INSERT INTO checkpoints (
                  session_id, step_index, phase, status,
                  messages_json, pending_queue_json, plugin_snapshot_json, created_at
                ) VALUES (?, ?, 'APPROVAL_RESOLVED', ?, ?, ?, ?, ?)
                """,
                (session_id, step_index, next_status, msg_str, queue_str, snap_str, now),
            )
            emitted.append(
                self.append_event(
                    "APPROVAL_RESOLVED",
                    {
                        "approval_id": approval_id,
                        "tool_name": tool_name,
                        "decision": decision,
                        "note": note,
                    },
                    session_id=session_id,
                    step_index=step_index,
                    severity="info" if decision == "APPROVED" else "warn",
                    conn=conn,
                )
            )
        return emitted

    # ---------- Plugins ----------
    def _bump_global_revision_unlocked(self, conn: sqlite3.Connection) -> int:
        conn.execute(
            "UPDATE runtime_meta SET int_value = int_value + 1 WHERE key = 'global_plugin_revision'"
        )
        row = conn.execute(
            "SELECT int_value FROM runtime_meta WHERE key = 'global_plugin_revision'"
        ).fetchone()
        return int(row["int_value"]) if row else 1

    def _row_to_plugin(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "version": r["version"],
            "kind": r["kind"],
            "install_path": r["install_path"],
            "manifest": json.loads(r["manifest_json"]),
            "enabled": bool(r["enabled"]),
            "config": json.loads(r["config_json"]),
            "config_revision": r["config_revision"],
            "runtime_status": r["runtime_status"],
            "last_error": r["last_error"],
            "installed_at": r["installed_at"],
            "updated_at": r["updated_at"],
        }

    def upsert_plugin(
        self,
        *,
        plugin_id: str,
        name: str,
        version: str,
        kind: str,
        install_path: str,
        manifest: dict[str, Any],
        enabled: bool,
        config: dict[str, Any],
    ) -> dict[str, Any]:
        now = utc_now()
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT config_revision FROM plugins WHERE id = ?", (plugin_id,)
            ).fetchone()
            rev = (existing["config_revision"] + 1) if existing else 1
            conn.execute(
                """
                INSERT INTO plugins (
                  id, name, version, kind, install_path, manifest_json,
                  enabled, config_json, config_revision, runtime_status, last_error,
                  installed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'STOPPED', NULL, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  name = excluded.name,
                  version = excluded.version,
                  kind = excluded.kind,
                  install_path = excluded.install_path,
                  manifest_json = excluded.manifest_json,
                  enabled = excluded.enabled,
                  config_json = excluded.config_json,
                  config_revision = ?,
                  updated_at = excluded.updated_at
                """,
                (
                    plugin_id,
                    name,
                    version,
                    kind,
                    install_path,
                    json.dumps(manifest, ensure_ascii=False),
                    1 if enabled else 0,
                    json.dumps(config, ensure_ascii=False),
                    rev,
                    now,
                    now,
                    rev,
                ),
            )
            self._bump_global_revision_unlocked(conn)
        return self.get_plugin(plugin_id)  # type: ignore[return-value]

    def get_plugin(self, plugin_id: str) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM plugins WHERE id = ?", (plugin_id,)).fetchone()
        return self._row_to_plugin(row) if row else None

    def list_plugins(self) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM plugins ORDER BY installed_at ASC").fetchall()
        return [self._row_to_plugin(r) for r in rows]

    def update_plugin_config(self, plugin_id: str, config: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE plugins
                SET config_json = ?, config_revision = config_revision + 1, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(config, ensure_ascii=False), now, plugin_id),
            )
            if cur.rowcount > 0:
                self._bump_global_revision_unlocked(conn)
        return self.get_plugin(plugin_id)

    def update_plugin_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE plugins
                SET enabled = ?, config_revision = config_revision + 1, updated_at = ?
                WHERE id = ?
                """,
                (1 if enabled else 0, now, plugin_id),
            )
            if cur.rowcount > 0:
                self._bump_global_revision_unlocked(conn)
        return self.get_plugin(plugin_id)

    def update_plugin_runtime(
        self, plugin_id: str, runtime_status: str, last_error: str | None = None
    ) -> None:
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE plugins
                SET runtime_status = ?, last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (runtime_status, last_error, now, plugin_id),
            )

    def delete_plugin(self, plugin_id: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM plugins WHERE id = ?", (plugin_id,))
            if cur.rowcount > 0:
                self._bump_global_revision_unlocked(conn)
                return True
            return False

    def get_global_plugin_revision(self) -> int:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT int_value FROM runtime_meta WHERE key = 'global_plugin_revision'"
            ).fetchone()
            return int(row["int_value"]) if row else 0
