"""Persistencia local en SQLite para catálogo, archivos descargados y calendario de Módulo 7.5."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_CACHE_DIR = Path(
    os.environ.get("MCP_CACHE_DIR", str(Path(__file__).resolve().parent / ".cache"))
)
DEFAULT_DB_PATH = DEFAULT_CACHE_DIR / "library.db"


class LibraryStore:
    """Almacén SQLite thread-safe para cursos, módulos, archivos Markdown y eventos."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=OFF")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS courses (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    course_code TEXT NOT NULL DEFAULT '',
                    is_favorite INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS modules (
                    id INTEGER PRIMARY KEY,
                    course_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS module_files (
                    module_id INTEGER NOT NULL,
                    file_id INTEGER NOT NULL,
                    course_id INTEGER NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (module_id, file_id)
                );

                CREATE TABLE IF NOT EXISTS files (
                    file_id INTEGER PRIMARY KEY,
                    course_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT '',
                    sha256 TEXT NOT NULL DEFAULT '',
                    markdown TEXT NOT NULL DEFAULT '',
                    synced_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS calendar_events (
                    uid TEXT PRIMARY KEY,
                    source TEXT NOT NULL DEFAULT 'canvas',
                    course_id INTEGER NOT NULL DEFAULT 0,
                    course_name TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    weight_percent REAL,
                    description TEXT,
                    html_url TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_modules_course ON modules(course_id);
                CREATE INDEX IF NOT EXISTS idx_module_files_file ON module_files(file_id);
                CREATE INDEX IF NOT EXISTS idx_files_course ON files(course_id);
                CREATE INDEX IF NOT EXISTS idx_calendar_due ON calendar_events(due_at);
                """
            )

    def get_sync_status(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            file_rows = conn.execute(
                "SELECT file_id, updated_at, sha256 FROM files"
            ).fetchall()
            courses_count = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
            modules_count = conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0]
            events_count = conn.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]
        return {
            "ok": True,
            "files": {
                str(row["file_id"]): {
                    "updated_at": row["updated_at"],
                    "sha256": row["sha256"],
                }
                for row in file_rows
            },
            "courses_count": courses_count,
            "modules_count": modules_count,
            "calendar_events_count": events_count,
        }

    def sync_catalog(self, payload: dict[str, Any]) -> dict[str, int]:
        courses = payload.get("courses") or []
        modules = payload.get("modules") or []
        calendar_events = payload.get("calendar_events") or []
        downloaded_file_ids = payload.get("downloaded_file_ids")

        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM courses")
            conn.executemany(
                "INSERT INTO courses (id, name, course_code, is_favorite) VALUES (?, ?, ?, ?)",
                [
                    (
                        int(c["id"]),
                        str(c.get("name") or f"Curso {c['id']}"),
                        str(c.get("course_code") or ""),
                        1 if c.get("is_favorite") else 0,
                    )
                    for c in courses
                    if c.get("id") is not None
                ],
            )

            conn.execute("DELETE FROM modules")
            conn.execute("DELETE FROM module_files")
            module_rows = []
            module_file_rows = []
            for m in modules:
                if m.get("id") is None or m.get("course_id") is None:
                    continue
                mod_id = int(m["id"])
                course_id = int(m["course_id"])
                module_rows.append(
                    (
                        mod_id,
                        course_id,
                        str(m.get("name") or f"Módulo {mod_id}"),
                        int(m.get("position") or 0),
                    )
                )
                for idx, fid in enumerate(m.get("file_ids") or []):
                    if fid is not None:
                        module_file_rows.append((mod_id, int(fid), course_id, idx))

            conn.executemany(
                "INSERT INTO modules (id, course_id, name, position) VALUES (?, ?, ?, ?)",
                module_rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO module_files (module_id, file_id, course_id, position) VALUES (?, ?, ?, ?)",
                module_file_rows,
            )

            conn.execute("DELETE FROM calendar_events")
            conn.executemany(
                """
                INSERT INTO calendar_events (
                    uid, source, course_id, course_name, title,
                    due_at, due_date, weight_percent, description, html_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(ev["uid"]),
                        str(ev.get("source") or "canvas"),
                        int(ev.get("course_id") or 0),
                        str(ev.get("course_name") or ""),
                        str(ev.get("title") or ""),
                        str(ev.get("due_at") or ""),
                        str(ev.get("due_date") or str(ev.get("due_at") or "")[:10]),
                        float(ev["weight_percent"]) if ev.get("weight_percent") is not None else None,
                        ev.get("description"),
                        ev.get("html_url"),
                    )
                    for ev in calendar_events
                    if ev.get("uid")
                ],
            )

            if isinstance(downloaded_file_ids, list):
                valid_ids = {int(fid) for fid in downloaded_file_ids if fid is not None}
                existing_ids = {
                    row[0] for row in conn.execute("SELECT file_id FROM files").fetchall()
                }
                stale_ids = existing_ids - valid_ids
                if stale_ids:
                    placeholders = ",".join("?" for _ in stale_ids)
                    conn.execute(
                        f"DELETE FROM files WHERE file_id IN ({placeholders})",
                        tuple(stale_ids),
                    )

        return {
            "courses": len(courses),
            "modules": len(module_rows),
            "calendar_events": len(calendar_events),
        }

    def upsert_file(
        self,
        *,
        file_id: int,
        course_id: int,
        filename: str,
        display_name: str,
        mime_type: str,
        size_bytes: int,
        updated_at: str,
        sha256: str,
        markdown: str,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO files (
                    file_id, course_id, filename, display_name, mime_type,
                    size_bytes, updated_at, sha256, markdown, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_id) DO UPDATE SET
                    course_id = excluded.course_id,
                    filename = excluded.filename,
                    display_name = excluded.display_name,
                    mime_type = excluded.mime_type,
                    size_bytes = excluded.size_bytes,
                    updated_at = excluded.updated_at,
                    sha256 = excluded.sha256,
                    markdown = excluded.markdown,
                    synced_at = excluded.synced_at
                """,
                (
                    file_id,
                    course_id,
                    filename,
                    display_name,
                    mime_type,
                    size_bytes,
                    updated_at,
                    sha256,
                    markdown,
                    time.time(),
                ),
            )

    def list_courses(self, favorites_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE c.is_favorite = 1" if favorites_only else ""
        sql = f"""
            SELECT
                c.id,
                c.name,
                c.course_code,
                c.is_favorite,
                (SELECT COUNT(*) FROM modules m WHERE m.course_id = c.id) AS modules_count,
                (SELECT COUNT(*) FROM files f WHERE f.course_id = c.id) AS downloaded_files_count
            FROM courses c
            {where}
            ORDER BY c.is_favorite DESC, c.name COLLATE NOCASE ASC
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "course_code": row["course_code"],
                "is_favorite": bool(row["is_favorite"]),
                "modules_count": row["modules_count"],
                "downloaded_files_count": row["downloaded_files_count"],
            }
            for row in rows
        ]

    def list_modules(self, course_id: int | None = None) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if course_id is not None:
            where = "WHERE m.course_id = ?"
            params.append(course_id)
        sql = f"""
            SELECT
                m.id,
                m.course_id,
                COALESCE(c.name, '') AS course_name,
                m.name,
                m.position,
                (SELECT COUNT(*) FROM module_files mf
                 JOIN files f ON f.file_id = mf.file_id
                 WHERE mf.module_id = m.id) AS downloaded_files_count
            FROM modules m
            LEFT JOIN courses c ON c.id = m.course_id
            {where}
            ORDER BY m.course_id ASC, m.position ASC, m.id ASC
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": row["id"],
                "course_id": row["course_id"],
                "course_name": row["course_name"],
                "name": row["name"],
                "position": row["position"],
                "downloaded_files_count": row["downloaded_files_count"],
            }
            for row in rows
        ]

    def list_downloaded_files(
        self,
        *,
        course_id: int | None = None,
        module_id: int | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        joins = [
            "LEFT JOIN courses c ON c.id = f.course_id",
        ]
        wheres: list[str] = []
        params: list[Any] = []

        if module_id is not None:
            joins.append("JOIN module_files mf ON mf.file_id = f.file_id")
            wheres.append("mf.module_id = ?")
            params.append(module_id)
        if course_id is not None:
            wheres.append("f.course_id = ?")
            params.append(course_id)
        if query and query.strip():
            like = f"%{query.strip()}%"
            wheres.append("(f.display_name LIKE ? OR f.filename LIKE ?)")
            params.extend([like, like])

        where_sql = f"WHERE {' AND '.join(wheres)}" if wheres else ""
        sql = f"""
            SELECT DISTINCT
                f.file_id,
                f.course_id,
                COALESCE(c.name, '') AS course_name,
                f.display_name,
                f.filename,
                f.mime_type,
                f.size_bytes,
                f.updated_at,
                LENGTH(f.markdown) AS markdown_chars
            FROM files f
            {' '.join(joins)}
            {where_sql}
            ORDER BY f.course_id ASC, f.display_name COLLATE NOCASE ASC
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            mod_rows = conn.execute(
                """
                SELECT mf.file_id, m.id AS module_id, m.name AS module_name
                FROM module_files mf
                JOIN modules m ON m.id = mf.module_id
                ORDER BY m.position ASC
                """
            ).fetchall()

        modules_by_file: dict[int, list[dict[str, Any]]] = {}
        for mr in mod_rows:
            modules_by_file.setdefault(mr["file_id"], []).append(
                {"module_id": mr["module_id"], "module_name": mr["module_name"]}
            )

        return [
            {
                "file_id": row["file_id"],
                "course_id": row["course_id"],
                "course_name": row["course_name"],
                "display_name": row["display_name"],
                "filename": row["filename"],
                "mime_type": row["mime_type"],
                "size_bytes": row["size_bytes"],
                "updated_at": row["updated_at"],
                "markdown_chars": row["markdown_chars"],
                "modules": modules_by_file.get(row["file_id"], []),
            }
            for row in rows
        ]

    def get_file_markdown(self, file_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT f.file_id, f.course_id, COALESCE(c.name, '') AS course_name,
                       f.display_name, f.filename, f.markdown
                FROM files f
                LEFT JOIN courses c ON c.id = f.course_id
                WHERE f.file_id = ?
                """,
                (file_id,),
            ).fetchone()
        if not row:
            return None
        return dict(row)

    def search_in_files(
        self,
        *,
        query: str,
        course_id: int | None = None,
        module_id: int | None = None,
        context_chars: int = 300,
        max_results: int = 12,
    ) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []

        joins = ["LEFT JOIN courses c ON c.id = f.course_id"]
        wheres: list[str] = []
        params: list[Any] = []
        if module_id is not None:
            joins.append("JOIN module_files mf ON mf.file_id = f.file_id")
            wheres.append("mf.module_id = ?")
            params.append(module_id)
        if course_id is not None:
            wheres.append("f.course_id = ?")
            params.append(course_id)
        where_sql = f"WHERE {' AND '.join(wheres)}" if wheres else ""

        sql = f"""
            SELECT DISTINCT
                f.file_id, f.course_id, COALESCE(c.name, '') AS course_name,
                f.display_name, f.markdown
            FROM files f
            {' '.join(joins)}
            {where_sql}
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            md = row["markdown"] or ""
            lower_md = md.lower()
            idx = 0
            file_snippets: list[str] = []
            while len(file_snippets) < 3 and len(results) < max_results:
                pos = lower_md.find(q, idx)
                if pos == -1:
                    break
                start = max(0, pos - context_chars)
                end = min(len(md), pos + len(q) + context_chars)
                file_snippets.append(md[start:end])
                idx = pos + len(q)
            if file_snippets:
                results.append(
                    {
                        "file_id": row["file_id"],
                        "course_id": row["course_id"],
                        "course_name": row["course_name"],
                        "display_name": row["display_name"],
                        "snippets": file_snippets,
                    }
                )
            if len(results) >= max_results:
                break
        return results

    def list_calendar_events(
        self,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        course_id: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        wheres: list[str] = []
        params: list[Any] = []
        if from_date and from_date.strip():
            wheres.append("due_date >= ?")
            params.append(from_date.strip()[:10])
        if to_date and to_date.strip():
            wheres.append("due_date <= ?")
            params.append(to_date.strip()[:10])
        if course_id is not None:
            wheres.append("course_id = ?")
            params.append(course_id)

        where_sql = f"WHERE {' AND '.join(wheres)}" if wheres else ""
        safe_limit = max(1, min(limit, 200))
        params.append(safe_limit)

        sql = f"""
            SELECT uid, source, course_id, course_name, title,
                   due_at, due_date, weight_percent, description, html_url
            FROM calendar_events
            {where_sql}
            ORDER BY due_at ASC, uid ASC
            LIMIT ?
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
