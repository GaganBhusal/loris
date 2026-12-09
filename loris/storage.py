"""SQLite WAL storage, phases.json, and timeline.md synchronization."""

from __future__ import annotations

import fcntl
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS phases (
    phase_num INTEGER PRIMARY KEY,
    command TEXT NOT NULL,
    classification TEXT NOT NULL,
    status TEXT NOT NULL,
    conda_env TEXT,
    python_path TEXT,
    cwd TEXT,
    git_branch TEXT,
    git_commit TEXT,
    gpu_info TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_sec REAL,
    exit_code INTEGER,
    diff_patch TEXT,
    diff_stats_json TEXT,
    log_path TEXT,
    metrics_json TEXT,
    error_summary TEXT,
    snapshot_path TEXT,
    clip_path TEXT,
    notes TEXT
);
"""


class LorisStorage:
    """Thread-safe SQLite + JSON/Markdown phase store inside .loris/."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.loris_dir = self.root / ".loris"
        self.db_path = self.loris_dir / "loris.db"
        self.phases_json_path = self.loris_dir / "phases.json"
        self.timeline_md_path = self.loris_dir / "timeline.md"
        self._lock = threading.Lock()

    def ensure_dirs(self) -> None:
        """Create .loris directory structure if missing."""
        for sub in ("diffs", "logs", "media", "bundles", "snapshots"):
            (self.loris_dir / sub).mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        """Initialize the SQLite database schema."""
        self.ensure_dirs()
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["diff_stats"] = json.loads(d.pop("diff_stats_json") or "{}")
        d["metrics"] = json.loads(d.pop("metrics_json") or "{}")
        return d

    def create_phase(
        self,
        *,
        phase_num: int | None = None,
        command: str,
        classification: str,
        status: str,
        conda_env: str | None = None,
        python_path: str | None = None,
        cwd: str | None = None,
        git_branch: str | None = None,
        git_commit: str | None = None,
        gpu_info: str | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        duration_sec: float | None = None,
        exit_code: int | None = None,
        diff_patch: str | None = None,
        diff_stats: dict[str, Any] | None = None,
        log_path: str | None = None,
        metrics: dict[str, Any] | None = None,
        error_summary: str | None = None,
        snapshot_path: str | None = None,
        clip_path: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Insert a phase, allocating a positive number if none was supplied."""
        started = started_at or utc_now_iso()
        with self._lock, self._connect() as conn:
            if phase_num is None:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT COALESCE(MAX(phase_num), 0) + 1 FROM phases"
                ).fetchone()
                phase_num = int(row[0])
            conn.execute(
                """
                INSERT INTO phases (
                    phase_num, command, classification, status, conda_env,
                    python_path, cwd, git_branch, git_commit, gpu_info,
                    started_at, ended_at, duration_sec, exit_code, diff_patch,
                    diff_stats_json, log_path, metrics_json, error_summary,
                    snapshot_path, clip_path, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    phase_num,
                    command,
                    classification,
                    status,
                    conda_env,
                    python_path,
                    cwd,
                    git_branch,
                    git_commit,
                    gpu_info,
                    started,
                    ended_at,
                    duration_sec,
                    exit_code,
                    diff_patch,
                    json.dumps(diff_stats or {}),
                    log_path,
                    json.dumps(metrics or {}),
                    error_summary,
                    snapshot_path,
                    clip_path,
                    notes,
                ),
            )
        phase = self.get_phase(phase_num)
        assert phase is not None
        self.sync_exports()
        return phase

    def update_phase(self, phase_num: int, **fields: Any) -> dict[str, Any]:
        """Update columns on an existing phase record and sync exports."""
        if not fields:
            phase = self.get_phase(phase_num)
            if phase is None:
                raise KeyError(f"Phase {phase_num} not found")
            return phase

        mapped: dict[str, Any] = {}
        for key, val in fields.items():
            if key == "diff_stats":
                mapped["diff_stats_json"] = json.dumps(val or {})
            elif key == "metrics":
                mapped["metrics_json"] = json.dumps(val or {})
            else:
                mapped[key] = val

        assignments = ", ".join(f"{col} = ?" for col in mapped)
        values = [*mapped.values(), phase_num]

        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"UPDATE phases SET {assignments} WHERE phase_num = ?",
                values,
            )
            if cur.rowcount == 0:
                raise KeyError(f"Phase {phase_num} not found")

        phase = self.get_phase(phase_num)
        assert phase is not None
        self.sync_exports()
        return phase

    def get_phase(self, phase_num: int) -> dict[str, Any] | None:
        """Fetch a single phase by number."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM phases WHERE phase_num = ?",
                (phase_num,),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def list_phases(self, limit: int | None = None) -> list[dict[str, Any]]:
        """List phases ordered by phase_num ascending."""
        query = "SELECT * FROM phases ORDER BY phase_num ASC"
        params: tuple[Any, ...] = ()
        if limit is not None:
            query = "SELECT * FROM (SELECT * FROM phases ORDER BY phase_num DESC LIMIT ?) ORDER BY phase_num ASC"
            params = (limit,)
        with self._lock, self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def sync_exports(self) -> None:
        """Write .loris/phases.json and .loris/timeline.md from SQLite."""
        with (self.loris_dir / ".exports.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._write_exports()

    def _write_exports(self) -> None:
        phases = self.list_phases()
        payload = {
            "project_root": str(self.root),
            "updated_at": utc_now_iso(),
            "phases": phases,
        }
        tmp_json = self.phases_json_path.with_suffix(".json.tmp")
        tmp_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_json.replace(self.phases_json_path)

        lines = [
            f"# Loris Timeline — `{self.root.name}`",
            "",
            f"_Updated: {payload['updated_at']}_",
            "",
        ]
        for p in phases:
            num = p["phase_num"]
            cls = p["classification"]
            status = p["status"]
            cmd = p["command"]
            dur = f"{p['duration_sec']:.2f}s" if p["duration_sec"] is not None else "—"
            env = p.get("conda_env") or "system"
            lines.append(f"## Phase {num} [{cls}] — {status}")
            lines.append(f"- **Command:** `{cmd}`")
            lines.append(f"- **Started:** `{p['started_at']}` | **Duration:** `{dur}` | **Conda:** `{env}`")
            if p.get("git_branch"):
                lines.append(f"- **Git:** `{p['git_branch']}` (`{p.get('git_commit') or '?'}`)")
            ds = p.get("diff_stats") or {}
            if any(ds.get(k, 0) for k in ("files_modified", "files_added", "files_deleted")):
                lines.append(
                    f"- **Diff:** {ds.get('files_modified', 0)} modified, "
                    f"{ds.get('files_added', 0)} added, {ds.get('files_deleted', 0)} deleted "
                    f"(+{ds.get('insertions', 0)}/-{ds.get('deletions', 0)})"
                )
            metrics = p.get("metrics") or {}
            if metrics:
                formatted = ", ".join(f"`{k}={v}`" for k, v in metrics.items())
                lines.append(f"- **Metrics:** {formatted}")
            if p.get("error_summary"):
                lines.append(f"- **Error:** `{p['error_summary'].splitlines()[-1]}`")
            if p.get("snapshot_path"):
                lines.append(f"- **GUI Snapshot:** `{p['snapshot_path']}`")
            if p.get("clip_path"):
                lines.append(f"- **GUI Clip:** `{p['clip_path']}`")
            lines.append("")

        tmp_md = self.timeline_md_path.with_suffix(".md.tmp")
        tmp_md.write_text("\n".join(lines), encoding="utf-8")
        tmp_md.replace(self.timeline_md_path)
