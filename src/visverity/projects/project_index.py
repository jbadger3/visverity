"""SQLite-backed project index for assets and annotation status."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from typing import Iterator, Sequence


VALID_STORAGE_MODES = {"reference", "copied"}
VALID_STATUSES = {"unstarted", "in_progress", "done", "skipped", "review"}


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(slots=True)
class AssetRecord:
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
    asset_id: int
    status: str
    has_annotations: bool
    object_count: int
    updated_at: str


class ProjectIndex:
    """Stores project asset index and annotation progress in SQLite."""

    def __init__(self, sqlite_path: Path | str) -> None:
        self._sqlite_path = Path(sqlite_path)
        self._conn: sqlite3.Connection | None = None
        self._transaction_depth = 0

    def initialize(self) -> None:
        """Create DB file and schema if needed."""
        self._sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._get_connection()
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS assets (
              id INTEGER PRIMARY KEY,
              storage_mode TEXT NOT NULL CHECK (storage_mode IN ('reference', 'copied')),
              rel_path TEXT,
              source_path TEXT,
              width INTEGER,
              height INTEGER,
              checksum TEXT,
              discovered_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_assets_rel_path
              ON assets(rel_path) WHERE rel_path IS NOT NULL;

            CREATE UNIQUE INDEX IF NOT EXISTS idx_assets_source_path
              ON assets(source_path) WHERE source_path IS NOT NULL;

            CREATE TABLE IF NOT EXISTS annotation_state (
              asset_id INTEGER PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
              status TEXT NOT NULL CHECK (status IN ('unstarted','in_progress','done','skipped','review')),
              has_annotations INTEGER NOT NULL DEFAULT 0 CHECK (has_annotations IN (0,1)),
              object_count INTEGER NOT NULL DEFAULT 0,
              updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_annotation_state_status
              ON annotation_state(status);
            """
        )
        conn.commit()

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
            conn.execute("BEGIN")
            yield
        except Exception:
            conn.rollback()
            raise
        else:
            conn.commit()
        finally:
            self._transaction_depth -= 1

    def upsert_asset(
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
        """Insert or update an asset and return its ID."""
        if storage_mode not in VALID_STORAGE_MODES:
            raise ValueError(f"Invalid storage mode: {storage_mode}")
        if not rel_path and not source_path:
            raise ValueError("Either rel_path or source_path must be provided")

        match = None
        if rel_path:
            match = self.find_asset_by_rel_path(rel_path)
        if match is None and source_path:
            match = self.find_asset_by_source_path(source_path)

        conn = self._get_connection()
        discovered_value = discovered_at or _utc_now_iso()
        if match is None:
            cursor = conn.execute(
                """
                INSERT INTO assets (
                    storage_mode, rel_path, source_path, width, height, checksum, discovered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    storage_mode,
                    rel_path,
                    source_path,
                    width,
                    height,
                    checksum,
                    discovered_value,
                ),
            )
            self._maybe_commit(conn)
            last_row_id = cursor.lastrowid
            if last_row_id is None:
                raise RuntimeError("Failed to determine inserted asset id")
            return int(last_row_id)

        conn.execute(
            """
            UPDATE assets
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
        self._maybe_commit(conn)
        return match.id

    def restore_asset(self, asset: AssetRecord) -> int:
        """Restore an asset with its original ID for deterministic undo behavior."""
        if asset.storage_mode not in VALID_STORAGE_MODES:
            raise ValueError(f"Invalid storage mode: {asset.storage_mode}")

        conn = self._get_connection()
        conn.execute(
            """
            INSERT OR REPLACE INTO assets (
                id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset.id,
                asset.storage_mode,
                asset.rel_path,
                asset.source_path,
                asset.width,
                asset.height,
                asset.checksum,
                asset.discovered_at,
            ),
        )
        self._maybe_commit(conn)
        return asset.id

    def get_asset(self, asset_id: int) -> AssetRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM assets
            WHERE id = ?
            """,
            (asset_id,),
        ).fetchone()
        return self._to_asset_record(row)

    def find_asset_by_rel_path(self, rel_path: str) -> AssetRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM assets
            WHERE rel_path = ?
            """,
            (rel_path,),
        ).fetchone()
        return self._to_asset_record(row)

    def find_asset_by_source_path(self, source_path: str) -> AssetRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
            FROM assets
            WHERE source_path = ?
            """,
            (source_path,),
        ).fetchone()
        return self._to_asset_record(row)

    def get_annotation_state(self, asset_id: int) -> AnnotationStateRecord | None:
        conn = self._get_connection()
        row = conn.execute(
            """
            SELECT asset_id, status, has_annotations, object_count, updated_at
            FROM annotation_state
            WHERE asset_id = ?
            """,
            (asset_id,),
        ).fetchone()
        if row is None:
            return None
        return AnnotationStateRecord(
            asset_id=int(row[0]),
            status=str(row[1]),
            has_annotations=bool(row[2]),
            object_count=int(row[3]),
            updated_at=str(row[4]),
        )

    def get_annotation_states(self, asset_ids: Sequence[int]) -> dict[int, AnnotationStateRecord]:
        if not asset_ids:
            return {}

        ids = [int(asset_id) for asset_id in asset_ids]
        placeholders = ",".join("?" for _ in ids)
        conn = self._get_connection()
        rows = conn.execute(
            f"""
            SELECT asset_id, status, has_annotations, object_count, updated_at
            FROM annotation_state
            WHERE asset_id IN ({placeholders})
            """,
            ids,
        ).fetchall()

        return {
            int(row[0]): AnnotationStateRecord(
                asset_id=int(row[0]),
                status=str(row[1]),
                has_annotations=bool(row[2]),
                object_count=int(row[3]),
                updated_at=str(row[4]),
            )
            for row in rows
        }

    def delete_asset(self, asset_id: int) -> bool:
        conn = self._get_connection()
        cursor = conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        self._maybe_commit(conn)
        return int(cursor.rowcount or 0) > 0

    def delete_asset_by_rel_path(self, rel_path: str) -> bool:
        conn = self._get_connection()
        cursor = conn.execute("DELETE FROM assets WHERE rel_path = ?", (rel_path,))
        self._maybe_commit(conn)
        return int(cursor.rowcount or 0) > 0

    def delete_asset_by_source_path(self, source_path: str) -> bool:
        conn = self._get_connection()
        cursor = conn.execute("DELETE FROM assets WHERE source_path = ?", (source_path,))
        self._maybe_commit(conn)
        return int(cursor.rowcount or 0) > 0

    def list_assets(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[AssetRecord]:
        conn = self._get_connection()
        if status is None:
            rows = conn.execute(
                """
                SELECT id, storage_mode, rel_path, source_path, width, height, checksum, discovered_at
                FROM assets
                ORDER BY id
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT a.id, a.storage_mode, a.rel_path, a.source_path, a.width, a.height, a.checksum, a.discovered_at
                FROM assets a
                INNER JOIN annotation_state s ON s.asset_id = a.id
                WHERE s.status = ?
                ORDER BY a.id
                LIMIT ? OFFSET ?
                """,
                (status, limit, offset),
            ).fetchall()
        records = [self._to_asset_record(row) for row in rows]
        return [record for record in records if record is not None]

    def set_annotation_state(
        self,
        asset_id: int,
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
            INSERT INTO annotation_state (asset_id, status, has_annotations, object_count, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                status = excluded.status,
                has_annotations = excluded.has_annotations,
                object_count = excluded.object_count,
                updated_at = excluded.updated_at
            """,
            (asset_id, status, int(has_annotations), object_count, _utc_now_iso()),
        )
        self._maybe_commit(conn)

    def mark_started(self, asset_id: int) -> None:
        self.set_annotation_state(
            asset_id,
            status="in_progress",
            has_annotations=True,
            object_count=1,
        )

    def mark_done(self, asset_id: int) -> None:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT object_count FROM annotation_state WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        object_count = int(row[0]) if row is not None else 0
        self.set_annotation_state(
            asset_id,
            status="done",
            has_annotations=object_count > 0,
            object_count=object_count,
        )

    def mark_review(self, asset_id: int) -> None:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT object_count FROM annotation_state WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        object_count = int(row[0]) if row is not None else 0
        self.set_annotation_state(
            asset_id,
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

    def total_assets(self) -> int:
        conn = self._get_connection()
        row = conn.execute("SELECT COUNT(*) FROM assets").fetchone()
        return int(row[0]) if row is not None else 0

    def completed_assets(self) -> int:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT COUNT(*) FROM annotation_state WHERE status = 'done'"
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def prune_missing_files(self, project_root: Path) -> int:
        """Remove assets whose backing files no longer exist."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, storage_mode, rel_path, source_path FROM assets"
        ).fetchall()
        to_delete: list[int] = []
        for asset_id, storage_mode, rel_path, source_path in rows:
            if storage_mode == "copied" and rel_path:
                file_path = project_root / rel_path
            elif source_path:
                file_path = Path(source_path)
            else:
                to_delete.append(int(asset_id))
                continue

            if not file_path.exists():
                to_delete.append(int(asset_id))

        for asset_id in to_delete:
            conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
        self._maybe_commit(conn)
        return len(to_delete)

    def _maybe_commit(self, conn: sqlite3.Connection) -> None:
        if self._transaction_depth == 0:
            conn.commit()

    def _get_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self._sqlite_path)
        return self._conn

    @staticmethod
    def _to_asset_record(row: sqlite3.Row | tuple | None) -> AssetRecord | None:
        if row is None:
            return None
        return AssetRecord(
            id=int(row[0]),
            storage_mode=str(row[1]),
            rel_path=row[2],
            source_path=row[3],
            width=row[4],
            height=row[5],
            checksum=row[6],
            discovered_at=str(row[7]),
        )
