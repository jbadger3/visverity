"""DuckDB-backed project index for media, annotation status, and categories."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

import duckdb


VALID_STORAGE_MODES = {"reference", "copied"}
VALID_STATUSES = {"unstarted", "in_progress", "done", "skipped", "review"}


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(slots=True)
class MediaRecord:
    id: int
    storage_mode: str
    rel_path: str | None
    source_path: str | None
    width: int | None
    height: int | None
    checksum: str | None
    discovered_at: str


@dataclass(slots=True)
class AnnotationStateRecord:
    media_id: int
    status: str
    has_annotations: bool
    object_count: int
    updated_at: str


@dataclass(slots=True)
class CategoryRecord:
    id: int
    name: str
    color: str | None
    sort_order: int


class ProjectIndex:
    """Stores project media index, annotation progress, and categories in DuckDB."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        self._conn: duckdb.DuckDBPyConnection | None = None
        self._transaction_depth = 0

    def initialize(self) -> None:
        """Create DB file and schema if needed."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._get_connection()
        self._migrate_assets_to_media(conn)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS media (
              id INTEGER PRIMARY KEY,
              storage_mode TEXT NOT NULL CHECK (storage_mode IN ('reference', 'copied')),
              rel_path TEXT,
              source_path TEXT,
              width INTEGER,
              height INTEGER,
              checksum TEXT,
              discovered_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_media_rel_path ON media(rel_path);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_media_source_path ON media(source_path);

            CREATE TABLE IF NOT EXISTS annotation_state (
              media_id INTEGER PRIMARY KEY REFERENCES media(id),
              status TEXT NOT NULL CHECK (status IN ('unstarted','in_progress','done','skipped','review')),
              has_annotations BOOLEAN NOT NULL DEFAULT FALSE,
              object_count INTEGER NOT NULL DEFAULT 0,
              updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_annotation_state_status ON annotation_state(status);

            CREATE TABLE IF NOT EXISTS categories (
              id INTEGER PRIMARY KEY,
              name TEXT NOT NULL,
              color TEXT,
              sort_order INTEGER NOT NULL
            );
            """
        )
        # DuckDB has no ON DELETE CASCADE; annotation_state/media deletion is cascaded in application code.

    @staticmethod
    def _migrate_assets_to_media(conn: duckdb.DuckDBPyConnection) -> None:
        legacy_table = conn.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'main' AND table_name = 'assets'
            """
        ).fetchone()
        if legacy_table is None:
            return

        conn.execute("DROP INDEX IF EXISTS idx_assets_rel_path")
        conn.execute("DROP INDEX IF EXISTS idx_assets_source_path")
        conn.execute("DROP INDEX IF EXISTS idx_annotation_state_status")
        conn.execute(
            """
            CREATE TABLE media (
                id INTEGER PRIMARY KEY,
                storage_mode TEXT NOT NULL CHECK (storage_mode IN ('reference', 'copied')),
                rel_path TEXT,
                source_path TEXT,
                width INTEGER,
                height INTEGER,
                checksum TEXT,
                discovered_at TEXT NOT NULL
            );
            INSERT INTO media SELECT * FROM assets;
            CREATE TABLE migrated_annotation_state (
                media_id INTEGER PRIMARY KEY REFERENCES media(id),
                status TEXT NOT NULL CHECK (status IN ('unstarted','in_progress','done','skipped','review')),
                has_annotations BOOLEAN NOT NULL DEFAULT FALSE,
                object_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            INSERT INTO migrated_annotation_state
            SELECT asset_id, status, has_annotations, object_count, updated_at
            FROM annotation_state;
            DROP TABLE annotation_state;
            DROP TABLE assets;
            ALTER TABLE migrated_annotation_state RENAME TO annotation_state;
            """
        )

    def close(self) -> None:
        """Close the DB connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run operations in a transaction."""
        conn = self._get_connection()
        try:
            self._transaction_depth += 1
            conn.execute("BEGIN TRANSACTION")
            yield
        except Exception:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
        finally:
            self._transaction_depth -= 1

    def upsert_media(
        self,
        *,
        storage_mode: str,
        rel_path: str | None = None,
        source_path: str | None = None,
        width: int | None = None,
        height: int | None = None,
        checksum: str | None = None,
        discovered_at: str | None = None,
    ) -> int:
        """Insert or update media and return its ID."""
        if storage_mode not in VALID_STORAGE_MODES:
            raise ValueError(f"Invalid storage mode: {storage_mode}")
        if not rel_path and not source_path:
            raise ValueError("Either rel_path or source_path must be provided")

        match = None
        if rel_path:
            match = self.find_media_by_rel_path(rel_path)
        if match is None and source_path:
            match = self.find_media_by_source_path(source_path)

        conn = self._get_connection()
        discovered_value = discovered_at or _utc_now_iso()
        if match is None:
            new_id = self._next_id(conn, "media")
            conn.execute(
                """
                INSERT INTO media (
                    id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    storage_mode,
                    rel_path,
                    source_path,
                    width,
                    height,
                    checksum,
                    discovered_value,
                ),
            )
            return new_id

        conn.execute(
            """
            UPDATE media
            SET storage_mode = ?,
                rel_path = ?,
                source_path = ?,
                width = COALESCE(?, width),
                height = COALESCE(?, height),
                checksum = COALESCE(?, checksum)
            WHERE id = ?
            """,
            (storage_mode, rel_path, source_path, width, height, checksum, match.id),
        )
        return match.id

    def restore_media(self, media: MediaRecord) -> int:
        """Restore media with its original ID for deterministic undo behavior."""
        if media.storage_mode not in VALID_STORAGE_MODES:
            raise ValueError(f"Invalid storage mode: {media.storage_mode}")

        conn = self._get_connection()
        conn.execute("DELETE FROM media WHERE id = ?", (media.id,))
        conn.execute(
            """
            INSERT INTO media (
                id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                media.id,
                media.storage_mode,
                media.rel_path,
                media.source_path,
                media.width,
                media.height,
                media.checksum,
                media.discovered_at,
            ),
        )
        return media.id

    def rewrite_rel_path_prefix(self, old_prefix: str, new_prefix: str) -> int:
        """Replace a leading rel_path prefix for all matching media rows (folder rename support)."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, rel_path FROM media WHERE rel_path LIKE ?",
            (f"{old_prefix}%",),
        ).fetchall()
        for media_id, rel_path in rows:
            updated_rel_path = new_prefix + str(rel_path)[len(old_prefix):]
            conn.execute(
                "UPDATE media SET rel_path = ? WHERE id = ?",
                (updated_rel_path, media_id),
            )
        return len(rows)

    def get_media(self, media_id: int) -> MediaRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM media
            WHERE id = ?
            """,
            (media_id,),
        ).fetchone()
        return self._to_media_record(row)

    def find_media_by_rel_path(self, rel_path: str) -> MediaRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM media
            WHERE rel_path = ?
            """,
            (rel_path,),
        ).fetchone()
        return self._to_media_record(row)

    def find_media_by_source_path(self, source_path: str) -> MediaRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM media
            WHERE source_path = ?
            """,
            (source_path,),
        ).fetchone()
        return self._to_media_record(row)

    def get_annotation_state(self, media_id: int) -> AnnotationStateRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT media_id, status, has_annotations, object_count, updated_at
            FROM annotation_state
            WHERE media_id = ?
            """,
            (media_id,),
        ).fetchone()
        if row is None:
            return None
        return AnnotationStateRecord(
            media_id=int(row[0]),
            status=str(row[1]),
            has_annotations=bool(row[2]),
            object_count=int(row[3]),
            updated_at=str(row[4]),
        )

    def get_annotation_states(self, media_ids: Sequence[int]) -> dict[int, AnnotationStateRecord]:
        if not media_ids:
            return {}

        ids = [int(media_id) for media_id in media_ids]
        placeholders = ",".join("?" for _ in ids)
        conn = self._get_connection()
        rows = conn.execute(
            f"""
            SELECT media_id, status, has_annotations, object_count, updated_at
            FROM annotation_state
            WHERE media_id IN ({placeholders})
            """,
            ids,
        ).fetchall()

        return {
            int(row[0]): AnnotationStateRecord(
                media_id=int(row[0]),
                status=str(row[1]),
                has_annotations=bool(row[2]),
                object_count=int(row[3]),
                updated_at=str(row[4]),
            )
            for row in rows
        }

    def delete_media(self, media_id: int) -> bool:
        conn = self._get_connection()
        existed = conn.execute("SELECT COUNT(*) FROM media WHERE id = ?", (media_id,)).fetchone()
        # DuckDB has no ON DELETE CASCADE; remove the child row explicitly first.
        conn.execute("DELETE FROM annotation_state WHERE media_id = ?", (media_id,))
        conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
        return bool(existed and int(existed[0]) > 0)

    def delete_media_by_rel_path(self, rel_path: str) -> bool:
        media = self.find_media_by_rel_path(rel_path)
        if media is None:
            return False
        return self.delete_media(media.id)

    def delete_media_by_source_path(self, source_path: str) -> bool:
        media = self.find_media_by_source_path(source_path)
        if media is None:
            return False
        return self.delete_media(media.id)

    def list_media(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[MediaRecord]:
        conn = self._get_connection()
        if status is None:
            rows = conn.execute(
                """
                SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
                FROM media
                ORDER BY id
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT m.id, m.storage_mode, m.rel_path, m.source_path, m.width, m.height, m.checksum, m.discovered_at
                FROM media m
                INNER JOIN annotation_state s ON s.media_id = m.id
                WHERE s.status = ?
                ORDER BY m.id
                LIMIT ? OFFSET ?
                """,
                (status, limit, offset),
            ).fetchall()
        records = [self._to_media_record(row) for row in rows]
        return [record for record in records if record is not None]

    def set_annotation_state(
        self,
        media_id: int,
        *,
        status: str,
        has_annotations: bool,
        object_count: int,
    ) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid annotation status: {status}")

        conn = self._get_connection()
        conn.execute(
            """
            INSERT INTO annotation_state (media_id, status, has_annotations, object_count, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (media_id) DO UPDATE SET
                status = excluded.status,
                has_annotations = excluded.has_annotations,
                object_count = excluded.object_count,
                updated_at = excluded.updated_at
            """,
            (media_id, status, has_annotations, object_count, _utc_now_iso()),
        )

    def mark_started(self, media_id: int) -> None:
        self.set_annotation_state(
            media_id,
            status="in_progress",
            has_annotations=True,
            object_count=1,
        )

    def mark_done(self, media_id: int) -> None:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT object_count FROM annotation_state WHERE media_id = ?",
            (media_id,),
        ).fetchone()
        object_count = int(row[0]) if row is not None else 0
        self.set_annotation_state(
            media_id,
            status="done",
            has_annotations=object_count > 0,
            object_count=object_count,
        )

    def mark_review(self, media_id: int) -> None:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT object_count FROM annotation_state WHERE media_id = ?",
            (media_id,),
        ).fetchone()
        object_count = int(row[0]) if row is not None else 0
        self.set_annotation_state(
            media_id,
            status="review",
            has_annotations=object_count > 0,
            object_count=object_count,
        )

    def counts_by_status(self) -> dict[str, int]:
        conn = self._get_connection()
        rows = conn.execute(
            """
            SELECT status, COUNT(*)
            FROM annotation_state
            GROUP BY status
            """
        ).fetchall()
        counts = {status: 0 for status in VALID_STATUSES}
        for status, count in rows:
            counts[str(status)] = int(count)
        return counts

    def total_media(self) -> int:
        conn = self._get_connection()
        row = conn.execute("SELECT COUNT(*) FROM media").fetchone()
        return int(row[0]) if row is not None else 0

    def completed_media(self) -> int:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT COUNT(*) FROM annotation_state WHERE status = 'done'"
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def prune_missing_files(self, project_root: Path) -> int:
        """Remove media whose backing files no longer exist."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, storage_mode, rel_path, source_path FROM media"
        ).fetchall()
        to_delete: list[int] = []
        for media_id, storage_mode, rel_path, source_path in rows:
            if storage_mode == "copied" and rel_path:
                file_path = project_root / rel_path
            elif source_path:
                file_path = Path(source_path)
            else:
                to_delete.append(int(media_id))
                continue

            if not file_path.exists():
                to_delete.append(int(media_id))

        for media_id in to_delete:
            self.delete_media(media_id)
        return len(to_delete)

    # -- Categories -----------------------------------------------------

    def list_categories(self) -> list[CategoryRecord]:
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, name, color, sort_order FROM categories ORDER BY sort_order, id"
        ).fetchall()
        return [
            CategoryRecord(id=int(row[0]), name=str(row[1]), color=row[2], sort_order=int(row[3]))
            for row in rows
        ]

    def replace_categories(self, categories: Sequence[dict[str, Any]]) -> None:
        """Replace the full category set, preserving list order via sort_order."""
        conn = self._get_connection()
        conn.execute("DELETE FROM categories")
        for sort_order, category in enumerate(categories):
            category_id = int(category["id"])
            name = str(category.get("name") or f"Category {category_id}")
            color = category.get("color")
            conn.execute(
                "INSERT INTO categories (id, name, color, sort_order) VALUES (?, ?, ?, ?)",
                (category_id, name, color, sort_order),
            )

    def upsert_category(self, *, category_id: int, name: str, color: str | None) -> None:
        conn = self._get_connection()
        existing = conn.execute("SELECT id FROM categories WHERE id = ?", (category_id,)).fetchone()
        if existing is None:
            sort_order = self._next_category_sort_order(conn)
            conn.execute(
                "INSERT INTO categories (id, name, color, sort_order) VALUES (?, ?, ?, ?)",
                (category_id, name, color, sort_order),
            )
        else:
            conn.execute(
                "UPDATE categories SET name = ?, color = ? WHERE id = ?",
                (name, color, category_id),
            )

    def delete_category(self, category_id: int) -> bool:
        conn = self._get_connection()
        before = conn.execute("SELECT COUNT(*) FROM categories WHERE id = ?", (category_id,)).fetchone()
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        return bool(before and int(before[0]) > 0)

    def next_category_id(self) -> int:
        conn = self._get_connection()
        return self._next_id(conn, "categories")

    def _next_category_sort_order(self, conn: duckdb.DuckDBPyConnection) -> int:
        row = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM categories").fetchone()
        return int(row[0]) if row is not None else 0

    # -- Internal helpers -------------------------------------------------

    def _next_id(self, conn: duckdb.DuckDBPyConnection, table: str) -> int:
        # DuckDB primary keys don't auto-increment; reproduce SQLite's
        # rowid-reuse behavior with an explicit max(id)+1 lookup.
        row = conn.execute(f"SELECT COALESCE(MAX(id), 0) + 1 FROM {table}").fetchone()
        return int(row[0]) if row is not None else 1

    def _get_connection(self) -> duckdb.DuckDBPyConnection:
        if self._conn is None:
            self._conn = duckdb.connect(str(self._db_path))
        return self._conn

    @staticmethod
    def _to_media_record(row: tuple | None) -> MediaRecord | None:
        if row is None:
            return None
        return MediaRecord(
            id=int(row[0]),
            storage_mode=str(row[1]),
            rel_path=row[2],
            source_path=row[3],
            width=row[4],
            height=row[5],
            checksum=row[6],
            discovered_at=str(row[7]),
        )
