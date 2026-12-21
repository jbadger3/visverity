"""SQLite-backed dataset index for queryable media and annotation lineage."""

from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import hashlib
import logging
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Callable, Iterator, Sequence
from uuid import UUID

import orjson
from visverity.annotation.codecs import annotation_from_json
from visverity.annotation.types import Annotation, AnnotationType, annotation_count_key
import polars as pl

from visverity.dataset.schema import (
    FTS_INSERT_SELECT_SQL,
    FTS_REBUILD_SQL,
    SCHEMA,
    SUMMARY_TRIGGER_NAMES,
    VALID_MEDIA_TYPES,
    VALID_STATUSES,
    TABLE_NAMES,
)
from visverity.dataset.index_models import (
    ClassRecord,
    DatasetSummaryStatsRecord,
    MediaRecord,
    TagRecord,
    UserRecord,
)
from visverity.dataset.media_paths import (
    linked_annotation_path,
    media_relative_path,
    namespaced_import_path,
    source_relative_path,
)
from visverity.dataset.archive_tracking import (
    ensure_archive_tracking,
    initialize_archive_tracking,
)
from visverity.dataset.index_version import (
    get_index_schema,
    read_index_version,
    validate_index,
)
from visverity.dataset.migrations.index import migrate_index
from visverity.dataset.format_versions import (
    INDEX_SCHEMA_VERSION,
    MIN_SUPPORTED_DATASET_FORMAT_VERSION,
    DATASET_FORMAT_VERSION,
    DATASET_FORMATS,
)
from visverity.dataset.index_archive import (
    MANIFEST_NAME,
    UnsupportedArchiveVersionError,
    ArchiveRecoveryError,
    archive_lock,
    file_record,
    preparing_archive,
    publish_archive,
    recover_archive,
    sync_file,
    sync_directory,
    validate_archive,
    write_json,
)

_logger = logging.getLogger(__name__)
if TYPE_CHECKING:
    from visverity.dataset.domain import DatasetQuery

_ANNOTATION_COUNT_EXPR = "(SELECT COALESCE(SUM(cc.count), 0) FROM media_class_counts cc WHERE cc.media_id = m.id)"
_MEDIA_COLUMNS = (
    "m.id, m.rel_path, m.width, m.height, m.media_type, m.annotation_status, m.current_run_id, m.annotator_id, "
    f"{_ANNOTATION_COUNT_EXPR}, m.is_deleted, m.deleted_at, m.deleted_in_run_id, m.deleted_commit_hash, m.deletion_reason, m.updated_at, "
    "m.import_id, m.logical_path, m.is_linked"
)
_FILENAME_EXPR = (
    "replace(m.rel_path, rtrim(m.rel_path, replace(m.rel_path, '/', '')), '')"
)
_SORT_EXPRESSIONS = {
    "id": "m.id",
    "filename": f"LOWER({_FILENAME_EXPR})",
    "status": "m.annotation_status",
    "annotation_count": _ANNOTATION_COUNT_EXPR,
    "object_count": _ANNOTATION_COUNT_EXPR,
    "updated_at": "m.updated_at",
}
_SEARCH_TOKEN = re.compile(r"\w+")
_TRIGRAM_MIN_LENGTH = 3
_ANNOTATION_COUNTS_SCHEMA_VERSION = 3

# columns computed by SQLite (GENERATED ALWAYS) that must be excluded from rehydration inserts
_GENERATED_COLUMNS: dict[str, frozenset[str]] = {
    "media": frozenset({"has_annotations"}),
    "media_class_counts": frozenset({"class_reference_id"}),
}


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class IndexAnnotationRebuildRequired(ValueError):
    """The index requires explicit legacy annotation reconstruction."""


class ImportedClassCountBatch:
    """Stage class counts for new media through DatasetIndex.import_class_counts.

    The DatasetIndex creates this batch inside an active import transaction so
    annotation counts can be accumulated as media is imported, then bulk-written
    to the index when the context exits successfully.
    """

    _CHUNK_SIZE = 4096

    def __init__(self, conn: sqlite3.Connection, import_id: UUID) -> None:
        self._conn = conn
        self._import_id = str(import_id)
        self._rows: list[tuple[int, str, int, int]] = []
        conn.execute(
            "CREATE TEMP TABLE imported_class_counts ("
            "media_id INTEGER NOT NULL, annotation_type TEXT NOT NULL, "
            "class_id INTEGER NOT NULL, count INTEGER NOT NULL, "
            "PRIMARY KEY(media_id, annotation_type, class_id)) WITHOUT ROWID"
        )

    def add(self, media_id: int, class_counts: dict[tuple[str, int], int]) -> None:
        """Stage one imported media item's counts."""
        for (annotation_type, class_id), count in class_counts.items():
            self._rows.append((media_id, annotation_type, int(class_id), int(count)))
            if len(self._rows) >= self._CHUNK_SIZE:
                self._flush()

    def _flush(self) -> None:
        self._conn.executemany(
            "INSERT INTO temp.imported_class_counts VALUES (?, ?, ?, ?)", self._rows
        )
        self._rows.clear()

    def finish(self) -> None:
        """Insert staged counts and refresh dependent index state."""
        self._flush()
        conn = self._conn
        if (
            conn.execute("SELECT 1 FROM temp.imported_class_counts LIMIT 1").fetchone()
            is None
        ):
            return
        invalid = conn.execute(
            "SELECT 1 FROM temp.imported_class_counts s "
            "LEFT JOIN media m ON m.id = s.media_id "
            "WHERE m.id IS NULL OR m.import_id IS NOT ? OR m.is_deleted != 0 "
            "OR EXISTS (SELECT 1 FROM media_class_counts cc WHERE cc.media_id = s.media_id) "
            "LIMIT 1",
            (self._import_id,),
        ).fetchone()
        if invalid is not None:
            raise ValueError("Class count batches require new media from this import")

        insert_sql = (
            "INSERT INTO media_class_counts(media_id, annotation_type, class_id, count) "
            "SELECT media_id, annotation_type, class_id, count FROM temp.imported_class_counts"
        )
        trigger_flag = getattr(sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER", None)
        if (
            trigger_flag is None
            or not hasattr(conn, "getconfig")
            or not hasattr(conn, "setconfig")
        ):
            _logger.warning(
                "SQLite trigger control is unavailable; using normal import count triggers"
            )
            conn.execute(insert_sql)
            return
        try:
            triggers_enabled = conn.getconfig(trigger_flag)
        except sqlite3.NotSupportedError:
            _logger.warning(
                "SQLite trigger control is unsupported; using normal import count triggers"
            )
            conn.execute(insert_sql)
            return
        if not triggers_enabled:
            raise RuntimeError(
                "SQLite triggers must be enabled before importing counts"
            )
        if not conn.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise RuntimeError(
                "SQLite foreign keys must be enabled before importing counts"
            )
        try:
            conn.setconfig(trigger_flag, False)
        except sqlite3.NotSupportedError:
            if not conn.getconfig(trigger_flag):
                raise RuntimeError("SQLite trigger configuration changed unexpectedly")
            _logger.warning(
                "SQLite trigger control is unsupported; using normal import count triggers"
            )
            conn.execute(insert_sql)
            return
        try:
            if conn.getconfig(trigger_flag):
                raise RuntimeError("Failed to disable SQLite triggers for import")
            conn.execute(insert_sql)
        finally:
            conn.setconfig(trigger_flag, triggers_enabled)
            if conn.getconfig(trigger_flag) != triggers_enabled:
                raise RuntimeError("Failed to restore SQLite trigger configuration")

        conn.execute(
            "UPDATE dataset_summary_stats SET total_annotations = total_annotations + "
            "(SELECT SUM(count) FROM temp.imported_class_counts), "
            "last_updated_at = datetime('now') WHERE id = 1"
        )
        conn.execute(
            "INSERT OR IGNORE INTO archive_dirty_tables(table_name) VALUES ('media_class_counts')"
        )
        conn.execute(
            "DELETE FROM media_fts WHERE rowid IN "
            "(SELECT media_id FROM temp.imported_class_counts)"
        )
        conn.execute(
            FTS_INSERT_SELECT_SQL
            + " FROM (SELECT DISTINCT media_id FROM temp.imported_class_counts) s "
            "JOIN media m ON m.id = s.media_id WHERE m.is_deleted = 0"
        )

    def close(self) -> None:
        """Remove temporary staging data."""
        self._conn.execute("DROP TABLE temp.imported_class_counts")


class DatasetIndex:
    """Stores the local, rebuildable SQLite index for a dataset."""

    def __init__(
        self, db_path: Path | str, *, allow_pending_rebuild: bool = False
    ) -> None:
        self._db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None
        self._transaction_depth = 0
        self._allow_pending_rebuild = allow_pending_rebuild

    def initialize(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._get_connection()
        fresh = (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1"
            ).fetchone()
            is None
        )
        placeholders = ",".join("?" for _ in SUMMARY_TRIGGER_NAMES)
        existing_triggers = conn.execute(
            f"SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ({placeholders})",
            SUMMARY_TRIGGER_NAMES,
        ).fetchone()[0]
        if fresh:
            try:
                conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                initialize_archive_tracking(conn, self._db_path)
                conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                self.close()
                self._db_path.unlink(missing_ok=True)
                raise
        else:
            read_index_version(conn, self._db_path)
            fts_triggers = dict(
                conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                    "AND name IN ('trg_media_fts_after_insert', 'trg_media_fts_after_update')"
                )
            )
            rebuild_fts = any(
                name not in fts_triggers
                or "NEW.logical_path" not in fts_triggers[name]
                or "c.is_archived = 0" not in fts_triggers[name]
                for name in ("trg_media_fts_after_insert", "trg_media_fts_after_update")
            )
            archive_trigger = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
                "AND name = 'trg_classes_after_archive_update'"
            ).fetchone()
            if archive_trigger is None or "c.is_archived = 0" not in archive_trigger[0]:
                rebuild_fts = True
            logical_index = next(
                (
                    row
                    for row in conn.execute('PRAGMA index_list("media")')
                    if row[1] == "idx_media_logical_path"
                ),
                None,
            )
            replace_logical_index = logical_index is not None and logical_index[2]
            if rebuild_fts or replace_logical_index:
                changes = ""
                if rebuild_fts:
                    changes += (
                        "DROP TRIGGER IF EXISTS trg_media_fts_after_insert;\n"
                        "DROP TRIGGER IF EXISTS trg_media_fts_after_update;\n"
                        "DROP TRIGGER IF EXISTS trg_classes_after_archive_update;\n"
                    )
                if replace_logical_index:
                    changes += "DROP INDEX IF EXISTS idx_media_logical_path;\n"
                try:
                    conn.executescript("BEGIN IMMEDIATE;\n" + changes + SCHEMA)
                    if rebuild_fts:
                        conn.execute("DELETE FROM media_fts")
                        conn.execute(FTS_REBUILD_SQL)
                    conn.commit()
                except Exception:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
            else:
                conn.executescript(SCHEMA)
            ensure_archive_tracking(conn, self._db_path)
        has_summary_row = (
            conn.execute("SELECT 1 FROM dataset_summary_stats WHERE id = 1").fetchone()
            is not None
        )
        # Triggers only track changes made after they exist, so existing data needs a one-time backfill.
        if not has_summary_row or existing_triggers < len(SUMMARY_TRIGGER_NAMES):
            self.recompute_summary_stats()

    def dirty_archive_tables(self) -> frozenset[str]:
        """Return archived tables that may have changes not safely exported.

        Markers persist across reopen and are cleared after successful canonical
        archive publication.
        """
        return frozenset(
            row[0]
            for row in self._get_connection().execute(
                "SELECT table_name FROM archive_dirty_tables"
            )
        )

    def archive_needs_refresh(self) -> bool:
        """Return whether any table is marked as needing a fresh CSV archive."""
        return (
            self._get_connection()
            .execute("SELECT 1 FROM archive_dirty_tables LIMIT 1")
            .fetchone()
            is not None
        )

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[None]:
        conn = self._get_connection()
        try:
            self._transaction_depth += 1
            if self._transaction_depth == 1:
                conn.execute("BEGIN TRANSACTION")
            yield
        except Exception:
            if self._transaction_depth == 1:
                conn.execute("ROLLBACK")
            raise
        else:
            if self._transaction_depth == 1:
                conn.execute("COMMIT")
        finally:
            self._transaction_depth -= 1

    def reserve_transaction_write(self) -> None:
        """Reserve the SQLite writer before checking import conflicts."""
        if self._transaction_depth == 0:
            raise RuntimeError("A transaction is required to reserve the writer")
        self._get_connection().execute(
            "UPDATE archive_dirty_tables SET table_name = table_name WHERE 0"
        )

    @contextmanager
    def import_class_counts(self, import_id: UUID) -> Iterator[ImportedClassCountBatch]:
        """Stage and insert counts for newly imported media within a transaction."""
        if self._transaction_depth == 0:
            raise RuntimeError(
                "An import transaction is required to stage class counts"
            )
        conn = self._get_connection()
        if conn.execute(
            "SELECT 1 FROM media WHERE import_id = ? LIMIT 1", (str(import_id),)
        ).fetchone():
            raise ValueError("Class count batches require a new import ID")
        counts = ImportedClassCountBatch(conn, import_id)
        try:
            yield counts
            counts.finish()
        finally:
            counts.close()

    def upsert_media(
        self,
        *,
        rel_path: str,
        media_type: str = "image",
        width: int | None = None,
        height: int | None = None,
    ) -> int:
        if media_type not in VALID_MEDIA_TYPES:
            raise ValueError(f"Invalid media type: {media_type}")
        if not rel_path:
            raise ValueError("rel_path must be provided")
        conn = self._get_connection()
        existing = self.find_media_by_rel_path(rel_path)
        if existing is None:
            media_id = self._next_id(conn, "media")
            logical_path = rel_path.removeprefix("media/")
            payload = MediaRecord(
                media_id, rel_path, width, height, media_type, logical_path=logical_path
            ).to_dict()
            conn.execute(
                "INSERT INTO media(id, rel_path, logical_path, media_type, width, height, jsondata, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    media_id,
                    rel_path,
                    logical_path,
                    media_type,
                    width,
                    height,
                    orjson.dumps(payload).decode("utf-8"),
                    _utc_now_iso(),
                ),
            )
            return media_id
        media_id = existing.id
        stored = conn.execute(
            "SELECT jsondata FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        payload = (
            orjson.loads(stored[0]) if stored and stored[0] else existing.to_dict()
        )
        payload.update(
            {
                "width": width if width is not None else existing.width,
                "height": height if height is not None else existing.height,
                "media_type": media_type,
            }
        )
        conn.execute(
            "UPDATE media SET media_type = ?, width = ?, height = ?, jsondata = ?, updated_at = ? WHERE id = ?",
            (
                media_type,
                payload["width"],
                payload["height"],
                orjson.dumps(payload).decode("utf-8"),
                _utc_now_iso(),
                media_id,
            ),
        )
        return media_id

    def insert_imported_media(
        self,
        *,
        import_id: UUID,
        logical_path: str,
        is_linked: bool,
        linked_rel_path: str | None = None,
        source_relative_path: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> MediaRecord:
        """Insert one imported image without updating any existing media."""
        logical = media_relative_path(logical_path).as_posix()
        if linked_rel_path is not None and (
            not is_linked or source_relative_path is not None
        ):
            raise ValueError("A linked source path cannot be used for copied media.")
        conn = self._get_connection()
        media_id = self._next_id(conn, "media")
        rel_path = (
            namespaced_import_path(import_id, source_relative_path)
            if is_linked and source_relative_path is not None
            else media_relative_path(linked_rel_path).as_posix()
            if linked_rel_path is not None
            else logical
            if is_linked
            else (Path("media") / "imports" / str(import_id) / logical).as_posix()
        )
        record = MediaRecord(
            media_id,
            rel_path,
            width,
            height,
            "image",
            import_id=str(import_id),
            logical_path=logical,
            is_linked=is_linked,
        )
        conn.execute(
            "INSERT INTO media(id, rel_path, import_id, logical_path, is_linked, "
            "media_type, width, height, jsondata, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                media_id,
                rel_path,
                str(import_id),
                logical,
                int(is_linked),
                "image",
                width,
                height,
                orjson.dumps(record.to_dict()).decode("utf-8"),
                _utc_now_iso(),
            ),
        )
        return record

    def assign_media_split(self, media_id: int, split: str) -> None:
        """Assign an imported image to a dataset split."""
        if split not in {"train", "val", "test"}:
            raise ValueError(f"Invalid dataset split: {split!r}")
        self._get_connection().execute(
            "INSERT INTO dataset_splits(media_id, split, created_at) VALUES (?, ?, ?)",
            (media_id, split, _utc_now_iso()),
        )

    def restore_media(
        self,
        media: MediaRecord,
        *,
        discovered_at: str | None = None,
    ) -> int:
        conn = self._get_connection()
        if not media.rel_path:
            raise ValueError("Restored media must have a relative path")
        logical_path = media.logical_path or media.rel_path.removeprefix("media/")
        extra_metadata = (
            orjson.dumps({"discovered_at": discovered_at}).decode("utf-8")
            if discovered_at
            else None
        )
        conn.execute(
            "UPDATE media SET rel_path = ?, import_id = ?, logical_path = ?, is_linked = ?, media_type = ?, width = ?, height = ?, extra_metadata = COALESCE(?, extra_metadata), is_deleted = 0, deleted_at = NULL, deleted_in_run_id = NULL, deleted_commit_hash = NULL, deletion_reason = NULL, updated_at = ? WHERE id = ?",
            (
                media.rel_path,
                media.import_id,
                logical_path,
                media.is_linked,
                media.media_type,
                media.width,
                media.height,
                extra_metadata,
                _utc_now_iso(),
                media.id,
            ),
        )
        if conn.execute("SELECT changes()").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO media(id, rel_path, import_id, logical_path, is_linked, media_type, width, height, extra_metadata, jsondata, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    media.id,
                    media.rel_path,
                    media.import_id,
                    logical_path,
                    media.is_linked,
                    media.media_type,
                    media.width,
                    media.height,
                    extra_metadata,
                    orjson.dumps(media.to_dict()).decode("utf-8"),
                    _utc_now_iso(),
                ),
            )
        return media.id

    def rewrite_rel_path_prefix(self, old_prefix: str, new_prefix: str) -> int:
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, rel_path FROM media WHERE rel_path LIKE ?", (f"{old_prefix}%",)
        ).fetchall()
        for media_id, rel_path in rows:
            new_path = new_prefix + rel_path[len(old_prefix) :]
            conn.execute(
                "UPDATE media SET rel_path = ?, jsondata = json_set(COALESCE(jsondata, '{}'), '$.rel_path', ?) WHERE id = ?",
                (new_path, new_path, media_id),
            )
        return len(rows)

    def get_media(
        self, media_id: int, *, include_deleted: bool = False
    ) -> MediaRecord | None:
        """Get media by ID, excluding deleted records unless explicitly requested."""
        deleted_filter = "" if include_deleted else " AND m.is_deleted = 0"
        row = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE m.id = ?{deleted_filter}",
                (media_id,),
            )
            .fetchone()
        )
        return MediaRecord.from_row(row)

    def find_media_by_rel_path(
        self, rel_path: str, *, include_deleted: bool = False
    ) -> MediaRecord | None:
        """Find media by relative path, excluding deleted records by default."""
        deleted_filter = "" if include_deleted else " AND m.is_deleted = 0"
        row = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m "
                f"WHERE m.rel_path = ?{deleted_filter}",
                (rel_path,),
            )
            .fetchone()
        )
        return MediaRecord.from_row(row)

    def find_media_by_logical_path(
        self, logical_path: str, *, import_id: str | None = None
    ) -> MediaRecord | None:
        """Find active media by logical path, rejecting ambiguous matches."""
        import_clause = " AND m.import_id = ?" if import_id is not None else ""
        rows = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE m.logical_path = ? "
                f"AND m.is_deleted = 0{import_clause} LIMIT 2",
                (logical_path, import_id) if import_id is not None else (logical_path,),
            )
            .fetchall()
        )
        if len(rows) > 1:
            raise ValueError(f"Ambiguous media logical path: {logical_path}")
        return MediaRecord.from_row(rows[0] if rows else None)

    def find_linked_samples(
        self, import_id: UUID, source_relative: str
    ) -> list[MediaRecord]:
        """Find the active linked record for an import and source-relative path."""
        record = self.find_media_by_rel_path(
            namespaced_import_path(import_id, source_relative)
        )
        if record is None or not record.is_linked or record.import_id != str(import_id):
            return []
        return [record]

    def duplicate_filenames(self, filenames: Sequence[str]) -> set[str]:
        """Return names shared by active samples anywhere in the dataset."""
        names = list(dict.fromkeys(filenames))
        duplicates: set[str] = set()
        for offset in range(0, len(names), 500):
            batch = names[offset : offset + 500]
            placeholders = ",".join("?" for _ in batch)
            duplicates.update(
                row[0]
                for row in self._get_connection().execute(
                    f"SELECT {_FILENAME_EXPR} AS filename FROM media m "
                    f"WHERE m.is_deleted = 0 AND {_FILENAME_EXPR} IN ({placeholders}) "
                    "GROUP BY filename HAVING COUNT(*) > 1",
                    batch,
                )
            )
        return duplicates

    def get_annotation_state(
        self,
        media_id: int,
        *,
        run_id: int | None = None,
        annotator_id: str = "local_user",
    ) -> MediaRecord | None:
        row = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE m.id = ? AND m.is_deleted = 0",
                (media_id,),
            )
            .fetchone()
        )
        record = MediaRecord.from_row(row)
        if (
            record is None
            or (run_id is not None and record.current_run_id != run_id)
            or (run_id is None and record.annotator_id != annotator_id)
        ):
            return None
        return record

    def get_annotation_states(self, media_ids: Sequence[int]) -> dict[int, MediaRecord]:
        if not media_ids:
            return {}
        placeholders = ",".join("?" for _ in media_ids)
        rows = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE m.id IN ({placeholders}) AND m.is_deleted = 0 AND m.annotator_id = 'local_user'",
                [int(value) for value in media_ids],
            )
            .fetchall()
        )
        return {
            int(row[0]): status
            for row in rows
            if (status := MediaRecord.from_row(row)) is not None
        }

    def delete_media(self, media_id: int) -> bool:
        conn = self._get_connection()
        existed = (
            conn.execute(
                "SELECT 1 FROM media WHERE id = ? AND is_deleted = 0", (media_id,)
            ).fetchone()
            is not None
        )
        conn.execute(
            "UPDATE media SET is_deleted = 1, deleted_at = ?, deleted_in_run_id = current_run_id, deletion_reason = 'user_deleted', updated_at = ? WHERE id = ? AND is_deleted = 0",
            (_utc_now_iso(), _utc_now_iso(), media_id),
        )
        return existed

    def delete_media_by_rel_path(self, rel_path: str) -> bool:
        media = self.find_media_by_rel_path(rel_path)
        return self.delete_media(media.id) if media else False

    def find_logical_path_conflicts(self, paths: Sequence[str]) -> set[str]:
        """Find existing logical paths, including archived media, in bounded batches."""
        unique_paths = list(dict.fromkeys(paths))
        conflicts: set[str] = set()
        connection = self._get_connection()
        for offset in range(0, len(unique_paths), 500):
            batch = unique_paths[offset : offset + 500]
            placeholders = ",".join("?" for _ in batch)
            conflicts.update(
                row[0]
                for row in connection.execute(
                    f"SELECT logical_path FROM media WHERE logical_path IN ({placeholders})",
                    batch,
                )
            )
        return conflicts

    def find_rel_path_conflicts(self, paths: Sequence[str]) -> set[str]:
        """Find physical or source-relative paths already used by any media."""
        unique_paths = list(dict.fromkeys(paths))
        conflicts: set[str] = set()
        connection = self._get_connection()
        for offset in range(0, len(unique_paths), 500):
            batch = unique_paths[offset : offset + 500]
            placeholders = ",".join("?" for _ in batch)
            conflicts.update(
                row[0]
                for row in connection.execute(
                    f"SELECT rel_path FROM media WHERE rel_path IN ({placeholders})",
                    batch,
                )
            )
        return conflicts

    def linked_source_paths(self, import_id: UUID) -> list[str]:
        """Return source-relative paths for an import, including archived media."""
        rows = self._get_connection().execute(
            "SELECT rel_path FROM media WHERE import_id = ? AND is_linked = 1",
            (str(import_id),),
        )
        return [source_relative_path(import_id, row[0]).as_posix() for row in rows]

    def has_linked_media(self) -> bool:
        """Return whether the index contains any active linked media."""
        return (
            self._get_connection()
            .execute(
                "SELECT 1 FROM media WHERE is_linked = 1 AND is_deleted = 0 LIMIT 1"
            )
            .fetchone()
            is not None
        )

    def purge_media_by_rel_path(self, rel_path: str) -> bool:
        """Hard-delete a media row (soft-deleted or not); dependent rows go via ON DELETE CASCADE."""
        cursor = self._get_connection().execute(
            "DELETE FROM media WHERE rel_path = ?", (rel_path,)
        )
        return cursor.rowcount > 0

    def undelete_media(self, media_id: int) -> None:
        self._get_connection().execute(
            "UPDATE media SET is_deleted = 0, deleted_at = NULL, deleted_in_run_id = NULL, deleted_commit_hash = NULL, deletion_reason = NULL, updated_at = ? WHERE id = ?",
            (_utc_now_iso(), media_id),
        )

    def update_media_dimensions(
        self, media_id: int, *, width: int, height: int
    ) -> None:
        self._get_connection().execute(
            "UPDATE media SET width = ?, height = ?, jsondata = json_set(COALESCE(jsondata, '{}'), '$.width', ?, '$.height', ?), updated_at = ? WHERE id = ?",
            (width, height, width, height, _utc_now_iso(), media_id),
        )

    @staticmethod
    def _build_query_parts(
        query: DatasetQuery, *, active_only: bool = False
    ) -> tuple[str, str, list[Any], bool]:
        """Return (joins, where, params, has_search) for a DatasetQuery."""
        joins = ""
        clauses = []
        if query.deleted_only:
            clauses.append("m.is_deleted = 1")
        if (
            active_only
            or query.active_only
            or (not query.include_deleted and not query.deleted_only)
        ):
            clauses.append("m.is_deleted = 0")
        params: list[Any] = []
        tokens = _SEARCH_TOKEN.findall(query.search_text or "")
        fts_tokens = [token for token in tokens if len(token) >= _TRIGRAM_MIN_LENGTH]
        search_includes_deleted = query.include_deleted or query.deleted_only
        if fts_tokens and not search_includes_deleted:
            joins += " JOIN media_fts ON media_fts.rowid = m.id"
            clauses.append("media_fts MATCH ?")
            params.append(" ".join(f'"{token}"' for token in fts_tokens))
        for token in tokens:
            if len(token) < _TRIGRAM_MIN_LENGTH or search_includes_deleted:
                # Trigram FTS cannot match under 3 chars, so fall back to a path substring match.
                escaped = (
                    token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                pattern = f"%{escaped}%"
                if search_includes_deleted and len(token) >= _TRIGRAM_MIN_LENGTH:
                    clauses.append(
                        "(m.rel_path LIKE ? ESCAPE '\\' OR m.logical_path LIKE ? ESCAPE '\\' "
                        "OR EXISTS (SELECT 1 FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
                        "WHERE mt.media_id = m.id AND t.name LIKE ? ESCAPE '\\') "
                        "OR EXISTS (SELECT 1 FROM media_class_counts cc JOIN classes c "
                        "ON c.id = cc.class_reference_id WHERE cc.media_id = m.id "
                        "AND cc.count > 0 AND c.is_archived = 0 AND c.name LIKE ? ESCAPE '\\'))"
                    )
                    params.extend((pattern, pattern, pattern, pattern))
                else:
                    clauses.append(
                        "(m.rel_path LIKE ? ESCAPE '\\' OR m.logical_path LIKE ? ESCAPE '\\')"
                    )
                    params.extend((pattern, pattern))
        if query.media_ids is not None:
            joins += " JOIN json_each(?) AS ids ON ids.value = m.id"
            params.insert(0, orjson.dumps(list(query.media_ids)).decode("utf-8"))
        if query.statuses:
            clauses.append(
                f"m.annotation_status IN ({','.join('?' for _ in query.statuses)})"
            )
            params.extend(query.statuses)
        minimum_count = (
            query.min_annotation_count
            if query.min_annotation_count is not None
            else query.min_object_count
        )
        if minimum_count is not None:
            clauses.append(f"{_ANNOTATION_COUNT_EXPR} >= ?")
            params.append(int(minimum_count))
        class_conditions = [
            *(("c.id = ?", value) for value in query.class_ids),
            *(("c.name = ?", value) for value in query.class_names),
        ]
        type_conditions = [
            ("cc.annotation_type = ?", value.value) for value in query.annotation_types
        ]
        if class_conditions or type_conditions:
            base = (
                "SELECT 1 FROM media_class_counts cc "
                "LEFT JOIN classes c ON c.id = cc.class_reference_id "
                "WHERE cc.media_id = m.id AND cc.count > 0 "
                "AND (cc.annotation_type = 'caption' OR c.is_archived = 0)"
            )
            if class_conditions and type_conditions:
                for class_condition, class_value in class_conditions:
                    for type_condition, type_value in type_conditions:
                        clauses.append(
                            f"EXISTS ({base} AND {class_condition} AND {type_condition})"
                        )
                        params.extend((class_value, type_value))
            else:
                for condition, value in class_conditions + type_conditions:
                    clauses.append(f"EXISTS ({base} AND {condition})")
                    params.append(value)
        for tag in query.tags:
            clauses.append(
                "EXISTS (SELECT 1 FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
                "WHERE mt.media_id = m.id AND t.name = ?)"
            )
            params.append(tag)
        splits = (query.split,) if query.split is not None else query.splits
        for split in splits:
            if split.value != "unassigned":
                clauses.append(
                    "EXISTS (SELECT 1 FROM dataset_splits ds WHERE ds.media_id = m.id "
                    "AND ds.split = ?)"
                )
                params.append(split.value)
            else:
                clauses.append(
                    "NOT EXISTS (SELECT 1 FROM dataset_splits ds WHERE ds.media_id = m.id)"
                )
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return joins, where, params, bool(fts_tokens and not search_includes_deleted)

    @staticmethod
    def _build_order_by(query: DatasetQuery, *, has_search: bool) -> str:
        direction = "DESC" if query.sort_direction.value == "desc" else "ASC"
        sort_key = query.sort_key.value if query.sort_key is not None else None
        if sort_key is None:
            if query.media_ids is not None:
                return "ids.key, m.id"
            sort_key = "relevance" if has_search else "id"
            direction = "ASC"
        if sort_key == "relevance":
            return f"bm25(media_fts) {direction}, m.id" if has_search else "m.id"
        return f"{_SORT_EXPRESSIONS[sort_key]} {direction}, m.id"

    def query_media(
        self,
        query: DatasetQuery,
        *,
        limit: int = 200,
        offset: int = 0,
        active_only: bool = False,
    ) -> list[MediaRecord]:
        joins, where, params, has_search = self._build_query_parts(
            query, active_only=active_only
        )
        order_by = self._build_order_by(query, has_search=has_search)
        rows = (
            self._get_connection()
            .execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m{joins}{where} ORDER BY {order_by} LIMIT ? OFFSET ?",
                [*params, int(limit), int(offset)],
            )
            .fetchall()
        )
        return [
            record for row in rows if (record := MediaRecord.from_row(row)) is not None
        ]

    def count_media(self, query: DatasetQuery, *, active_only: bool = False) -> int:
        joins, where, params, _ = self._build_query_parts(
            query, active_only=active_only
        )
        row = (
            self._get_connection()
            .execute(f"SELECT COUNT(*) FROM media m{joins}{where}", params)
            .fetchone()
        )
        return int(row[0])

    def set_annotation_state(
        self,
        media_id: int,
        *,
        status: str,
        run_id: int | None = None,
        annotator_id: str = "local_user",
        updated_at: str | None = None,
    ) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid annotation status: {status}")
        timestamp = updated_at or _utc_now_iso()
        conn = self._get_connection()
        conn.execute(
            "UPDATE media SET annotation_status = ?, current_run_id = ?, annotator_id = ?, updated_at = ? WHERE id = ? AND is_deleted = 0",
            (status, run_id, annotator_id, timestamp, media_id),
        )

    def mark_done(self, media_id: int) -> None:
        self.set_annotation_state(media_id, status="done")

    def mark_review(self, media_id: int) -> None:
        self.set_annotation_state(media_id, status="review")

    def counts_by_status(self) -> dict[str, int]:
        rows = (
            self._get_connection()
            .execute(
                "SELECT annotation_status, COUNT(*) FROM media WHERE is_deleted = 0 GROUP BY annotation_status"
            )
            .fetchall()
        )
        counts = {status: 0 for status in VALID_STATUSES}
        counts.update({str(status): int(count) for status, count in rows})
        return counts

    def total_media(self) -> int:
        row = (
            self._get_connection()
            .execute("SELECT total_media FROM dataset_summary_stats WHERE id = 1")
            .fetchone()
        )
        return int(row[0]) if row else 0

    def summary_stats(self) -> DatasetSummaryStatsRecord:
        row = (
            self._get_connection()
            .execute(
                "SELECT id, total_media, total_active_media, total_annotations, unstarted_count, in_progress_count, "
                "review_count, done_count, skipped_count, last_updated_at FROM dataset_summary_stats WHERE id = 1"
            )
            .fetchone()
        )
        record = DatasetSummaryStatsRecord.from_row(row)
        if record is None:
            raise RuntimeError(
                "dataset_summary_stats row is missing; call initialize() first"
            )
        return record

    def recompute_summary_stats(self) -> None:
        """Rebuild the single summary row from media; triggers keep it current afterwards."""
        status_sums = ", ".join(
            f"COALESCE(SUM(is_deleted = 0 AND annotation_status = '{status}'), 0)"
            for status in ("unstarted", "in_progress", "review", "done", "skipped")
        )
        self._get_connection().execute(
            f"""
            INSERT INTO dataset_summary_stats(
                id, total_media, total_active_media, total_annotations,
                unstarted_count, in_progress_count, review_count, done_count,
                skipped_count, last_updated_at
            )
            SELECT 1, COUNT(*), COALESCE(SUM(is_deleted = 0), 0),
                (SELECT COALESCE(SUM(cc.count), 0) FROM media_class_counts cc
                 JOIN media active_media ON active_media.id = cc.media_id
                 WHERE active_media.is_deleted = 0),
                {status_sums}, ?
            FROM media WHERE true
            ON CONFLICT(id) DO UPDATE SET
                total_media=excluded.total_media,
                total_active_media=excluded.total_active_media,
                total_annotations=excluded.total_annotations,
                unstarted_count=excluded.unstarted_count,
                in_progress_count=excluded.in_progress_count,
                review_count=excluded.review_count,
                done_count=excluded.done_count,
                skipped_count=excluded.skipped_count,
                last_updated_at=excluded.last_updated_at
            """,
            (_utc_now_iso(),),
        )

    def completed_media(self) -> int:
        row = (
            self._get_connection()
            .execute(
                "SELECT COUNT(*) FROM media WHERE annotation_status = 'done' AND is_deleted = 0"
            )
            .fetchone()
        )
        return int(row[0]) if row else 0

    def prune_missing_files(self, dataset_root: Path) -> int:
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT id, rel_path FROM media WHERE is_linked = 0"
        ).fetchall()
        ids = [
            int(media_id)
            for media_id, rel_path in rows
            if not rel_path or not (dataset_root / rel_path).exists()
        ]
        for media_id in ids:
            self.delete_media(media_id)
        return len(ids)

    def create_annotation_run(
        self, *, name: str, oxen_commit_hash: str | None = None
    ) -> int:
        cursor = self._get_connection().execute(
            "INSERT INTO annotation_runs(name, status, oxen_commit_hash, created_at, completed_at) VALUES (?, 'active', ?, ?, NULL)",
            (name, oxen_commit_hash, _utc_now_iso()),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("Unable to create annotation run")
        return int(cursor.lastrowid)

    def complete_annotation_run(
        self, run_id: int, *, oxen_commit_hash: str | None = None
    ) -> None:
        """Mark an annotation run complete and record its closing timestamp."""
        if oxen_commit_hash is None:
            cursor = self._get_connection().execute(
                "UPDATE annotation_runs SET status = 'completed', completed_at = ? WHERE id = ? AND status = 'active'",
                (_utc_now_iso(), run_id),
            )
        else:
            cursor = self._get_connection().execute(
                "UPDATE annotation_runs SET status = 'completed', completed_at = ?, oxen_commit_hash = ? WHERE id = ? AND status = 'active'",
                (_utc_now_iso(), oxen_commit_hash, run_id),
            )
        if cursor.rowcount != 1:
            raise ValueError(f"Active annotation run not found: {run_id}")

    def record_audit_event(
        self,
        *,
        user_id: str = "local_user",
        oxen_commit_hash: str | None = None,
        summary: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> int:
        if not user_id:
            raise ValueError("user_id must be provided")
        conn = self._get_connection()
        conn.execute(
            "INSERT INTO users(user_id, name) VALUES (?, ?) ON CONFLICT(user_id) DO NOTHING",
            (user_id, user_id),
        )
        previous = conn.execute(
            "SELECT oxen_commit_hash, entry_hash FROM dataset_traceability_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        previous_commit = previous[0] if previous is not None else None
        previous_entry_hash = previous[1] if previous is not None else None
        event_timestamp = timestamp or _utc_now_iso()
        canonical_payload = {
            "user_id": user_id,
            "prev_oxen_commit_hash": previous_commit,
            "oxen_commit_hash": oxen_commit_hash,
            "timestamp": event_timestamp,
            "summary": summary,
            "previous_entry_hash": previous_entry_hash,
        }
        entry_hash = hashlib.sha256(
            orjson.dumps(canonical_payload, option=orjson.OPT_SORT_KEYS)
        ).hexdigest()
        cursor = conn.execute(
            """
            INSERT INTO dataset_traceability_logs(
                user_id, prev_oxen_commit_hash, oxen_commit_hash, timestamp,
                summary, previous_entry_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                previous_commit,
                oxen_commit_hash,
                event_timestamp,
                orjson.dumps(summary, option=orjson.OPT_SORT_KEYS).decode("utf-8")
                if summary is not None
                else None,
                previous_entry_hash,
                entry_hash,
            ),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("Unable to record annotation audit event")
        return int(cursor.lastrowid)

    def find_user_by_identity(
        self, *, user_id: str, name: str, email: str
    ) -> UserRecord | None:
        row = (
            self._get_connection()
            .execute(
                "SELECT id, user_id, name, email, is_active FROM users "
                "WHERE user_id = ? AND name = ? AND email = ? AND is_active = 1 LIMIT 1",
                (user_id, name, email),
            )
            .fetchone()
        )
        return UserRecord.from_row(row)

    def upsert_user(self, *, user_id: str, name: str, email: str) -> UserRecord:
        if not user_id.strip() or not name.strip() or not email.strip():
            raise ValueError("user_id, name, and email must be provided")
        conn = self._get_connection()
        conn.execute(
            """
            INSERT INTO users(user_id, name, email, is_active)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET
                name = excluded.name,
                email = excluded.email,
                is_active = 1,
                updated_at = datetime('now')
            """,
            (user_id.strip(), name.strip(), email.strip()),
        )
        row = conn.execute(
            "SELECT id, user_id, name, email, is_active FROM users WHERE user_id = ?",
            (user_id.strip(),),
        ).fetchone()
        record = UserRecord.from_row(row)
        if record is None:
            raise RuntimeError("Unable to persist dataset user")
        return record

    def hydrate_from_annotations(
        self,
        annotations_dir: Path | str,
        *,
        default_annotator_id: str = "local_user",
        default_status: str | None = None,
    ) -> int:
        """Rebuild annotation counts and ad-hoc status from versioned JSONL files."""
        root = Path(annotations_dir)
        if not root.exists():
            return 0
        hydrated = 0
        classes = {record.id: record for record in self.list_classes()}
        with self.transaction():
            for path in sorted(root.rglob("*.jsonl")):
                relative = path.relative_to(root).with_suffix("")
                rel_path = (Path("media") / relative).as_posix()
                if rel_path.endswith(".json"):
                    rel_path = rel_path[:-5]
                media = self.find_media_by_rel_path(rel_path)
                if media is None:
                    continue
                annotations: list[Annotation] = []
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip():
                            annotations.append(annotation_from_json(orjson.loads(line)))
                self.validate_annotation_references(
                    annotations, media=rel_path, allow_archived=True, classes=classes
                )
                self.replace_media_class_counts(
                    media.id, Counter(map(annotation_count_key, annotations))
                )
                existing = self.get_annotation_state(
                    media.id, annotator_id=default_annotator_id
                )
                status = (
                    existing.annotation_status
                    if existing is not None
                    else (default_status or ("done" if annotations else "unstarted"))
                )
                timestamp = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(
                    timespec="seconds"
                )
                self.set_annotation_state(
                    media.id,
                    status=status,
                    annotator_id=default_annotator_id,
                    updated_at=timestamp,
                )
                hydrated += 1
        return hydrated

    def reconcile_archive_annotations(
        self,
        annotations_dir: Path,
        *,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> int:
        """Validate recovery JSONL and repair only derived annotation counts.

        Missing files count as empty. Legacy rebuilds recover missing classes
        as placeholders; other unknown references and unreadable or invalid
        annotation files abort recovery.
        """
        connection = self._get_connection()
        pending_rebuild = self.has_pending_annotation_rebuild()
        media_rows = connection.execute(
            "SELECT id, rel_path, import_id, logical_path, is_linked FROM media ORDER BY id"
        ).fetchall()
        known_paths: set[Path] = set()
        classes = {record.id: record for record in self.list_classes()}
        class_names = {record.name for record in classes.values()}
        next_sort_order = (
            max((record.sort_order for record in classes.values()), default=-1) + 1
        )
        corrections = 0
        with self.transaction():
            for position, media in enumerate(media_rows):
                relative = media_relative_path(media["rel_path"])
                if media["is_linked"]:
                    path = linked_annotation_path(
                        annotations_dir,
                        MediaRecord(
                            media["id"],
                            media["rel_path"],
                            None,
                            None,
                            "image",
                            import_id=media["import_id"],
                            logical_path=media["logical_path"],
                            is_linked=True,
                        ),
                    )
                else:
                    if relative.parts[0] != "media":
                        raise ValueError(
                            f"Unmatched media path during recovery: {relative}"
                        )
                    path = annotations_dir / relative.relative_to("media")
                    path = path.with_name(path.name + ".jsonl")
                if not path.resolve().is_relative_to(annotations_dir.resolve()):
                    raise ValueError(f"Annotation path escapes its dataset: {path}")
                known_paths.add(path.resolve())
                counts: Counter[tuple[str, int]] = Counter()
                annotations: list[Annotation] = []
                count = 0
                stored_counts = {
                    (row[0], row[1]): row[2]
                    for row in connection.execute(
                        "SELECT annotation_type, class_id, count FROM media_class_counts WHERE media_id = ?",
                        (media["id"],),
                    )
                }
                if path.exists():
                    try:
                        with path.open("rb") as handle:
                            for line in handle:
                                if not line.strip():
                                    continue
                                annotation = annotation_from_json(orjson.loads(line))
                                annotations.append(annotation)
                                counts[annotation_count_key(annotation)] += 1
                                count += 1
                        if pending_rebuild:
                            missing_ids = sorted(
                                {
                                    class_id
                                    for (annotation_type, class_id) in counts
                                    if annotation_type != AnnotationType.CAPTION
                                    and class_id not in classes
                                }
                            )
                            for class_id in missing_ids:
                                base_name = f"Missing class (ID {class_id})"
                                name = base_name
                                suffix = 2
                                while name in class_names:
                                    name = f"{base_name} [{suffix}]"
                                    suffix += 1
                                metadata = {"missing_class_placeholder": name}
                                connection.execute(
                                    "INSERT INTO classes(id, name, color, sort_order, jsondata) "
                                    "VALUES (?, ?, NULL, ?, ?)",
                                    (
                                        class_id,
                                        name,
                                        next_sort_order,
                                        orjson.dumps(metadata).decode("utf-8"),
                                    ),
                                )
                                classes[class_id] = ClassRecord(
                                    class_id,
                                    name,
                                    None,
                                    next_sort_order,
                                    metadata=metadata,
                                )
                                class_names.add(name)
                                next_sort_order += 1
                        self.validate_annotation_references(
                            annotations,
                            media=str(media["id"]),
                            allow_archived=True,
                            classes=classes,
                        )
                    except (OSError, ValueError, TypeError) as exc:
                        raise ValueError(
                            f"Cannot recover media {media['id']} from {path}: {exc}"
                        ) from exc
                if counts != stored_counts:
                    self.replace_media_class_counts(media["id"], counts)
                    corrections += 1
                if progress is not None:
                    progress(
                        position + 1,
                        len(media_rows),
                        f"Reconciled {path}: {count} annotations; "
                        f"{corrections} media counts corrected",
                    )
            for path in annotations_dir.rglob("*.jsonl"):
                if path.resolve() not in known_paths:
                    raise ValueError(
                        f"Annotation JSONL has no matching archived media: {path}"
                    )
            if pending_rebuild:
                connection.execute("DROP TABLE legacy_media_counts")
                connection.execute("DROP TABLE legacy_class_counts")
        if corrections:
            _logger.warning(
                "Dataset recovery corrected annotation counts for %d media items from JSONL",
                corrections,
            )
        return corrections

    def has_pending_annotation_rebuild(self) -> bool:
        """Return whether legacy annotation counts still need JSONL reconciliation."""
        return (
            self._get_connection()
            .execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'legacy_media_counts'"
            )
            .fetchone()
            is not None
        )

    def rebuild_legacy_annotations(
        self,
        annotations_dir: Path,
        *,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        """Rebuild legacy counts and search entries without discarding metadata."""
        if not self.has_pending_annotation_rebuild():
            return
        connection = self._get_connection()
        connection.execute("INSERT INTO media_fts(media_fts) VALUES ('delete-all')")
        connection.execute(FTS_REBUILD_SQL)
        self.reconcile_archive_annotations(annotations_dir, progress=progress)

    def validate_annotation_references(
        self,
        annotations: Sequence[Annotation],
        *,
        media: str,
        allow_archived: bool = False,
        existing: Sequence[Annotation] = (),
        classes: dict[int, ClassRecord] | None = None,
    ) -> None:
        """Validate class references and reject newly assigned archived classes."""
        if classes is None:
            classes = {record.id: record for record in self.list_classes()}
        existing_assignments = {
            (
                annotation.id,
                annotation.annotation_type,
                getattr(annotation, "class_id", None),
            )
            for annotation in existing
        }
        for annotation in annotations:
            _annotation_type, class_id = annotation_count_key(annotation)
            if annotation.annotation_type == AnnotationType.CAPTION:
                continue
            record = classes.get(class_id)
            prefix = f"Media {media}, annotation {annotation.id}, class {class_id}"
            if record is None:
                raise ValueError(f"{prefix}: class does not exist")
            if (
                record.is_archived
                and not allow_archived
                and (annotation.id, annotation.annotation_type, class_id)
                not in existing_assignments
            ):
                raise ValueError(f"{prefix}: cannot assign an archived class")

    def list_classes(self) -> list[ClassRecord]:
        """Return shared class definitions."""
        rows = (
            self._get_connection()
            .execute(
                "SELECT id, name, color, sort_order, is_archived, jsondata "
                "FROM classes ORDER BY sort_order, id",
            )
            .fetchall()
        )
        return [
            record for row in rows if (record := ClassRecord.from_row(row)) is not None
        ]

    def available_annotation_types(
        self, query: DatasetQuery | None = None
    ) -> set[AnnotationType]:
        """Return types present on active media, excluding archived classes."""
        if query is None:
            joins, where, params = "", " WHERE m.is_deleted = 0", []
        else:
            joins, where, params, _ = self._build_query_parts(query, active_only=True)
        rows = self._get_connection().execute(
            "SELECT DISTINCT counts.annotation_type FROM media AS m "
            f"{joins} JOIN media_class_counts AS counts ON m.id = counts.media_id "
            "LEFT JOIN classes ON classes.id = counts.class_reference_id "
            f"{where} AND (counts.annotation_type = 'caption' OR classes.is_archived = 0)",
            params,
        )
        return {AnnotationType(row[0]) for row in rows}

    def list_tags(self) -> list[str]:
        """Return dataset tag names in alphabetical order."""
        return [tag.name for tag in self.list_tag_records()]

    def list_tag_records(self) -> list[TagRecord]:
        """Return dataset tags, including their colors, in alphabetical order."""
        rows = self._get_connection().execute(
            "SELECT id, name, color FROM tags ORDER BY name COLLATE NOCASE, name"
        )
        return [
            record for row in rows if (record := TagRecord.from_row(row)) is not None
        ]

    def get_tag(self, tag_id: int) -> TagRecord | None:
        """Return one tag definition, if present."""
        return TagRecord.from_row(
            self._get_connection()
            .execute("SELECT id, name, color FROM tags WHERE id = ?", (tag_id,))
            .fetchone()
        )

    def media_tag_ids(self, media_id: int) -> frozenset[int]:
        """Return the tags assigned to a media item."""
        return frozenset(
            row[0]
            for row in self._get_connection().execute(
                "SELECT tag_id FROM media_tags WHERE media_id = ?", (media_id,)
            )
        )

    def tag_media_ids(self, tag_id: int) -> tuple[int, ...]:
        """Return all media assigned to a tag, including deleted media."""
        return tuple(
            row[0]
            for row in self._get_connection().execute(
                "SELECT media_id FROM media_tags WHERE tag_id = ? ORDER BY media_id",
                (tag_id,),
            )
        )

    def validate_tag(
        self, name: str, color: str | None, tag_id: int | None = None
    ) -> str:
        """Validate a tag definition without changing the index.

        Args:
            name: Proposed tag name.
            color: Optional color in #RRGGBB format.
            tag_id: Existing tag to exclude from the uniqueness check.

        Returns:
            The trimmed tag name.

        Raises:
            ValueError: The name or color is invalid, or the name is in use.
        """
        name = name.strip()
        if not name:
            raise ValueError("A tag name is required.")
        if color is not None and re.fullmatch(r"#[0-9a-fA-F]{6}", color) is None:
            raise ValueError("Tag colors must use #RRGGBB format.")
        if any(
            tag.id != tag_id and tag.name.casefold() == name.casefold()
            for tag in self.list_tag_records()
        ):
            raise ValueError(f"A tag named '{name}' already exists.")
        return name

    def create_tag(self, name: str, color: str | None = None) -> int:
        """Create a dataset tag and return its ID."""
        with self.transaction():
            name = self.validate_tag(name, color)
            cursor = self._get_connection().execute(
                "INSERT INTO tags(name, color) VALUES (?, ?)", (name, color)
            )
            assert cursor.lastrowid is not None
            return cursor.lastrowid

    def update_tag(self, tag_id: int, name: str, color: str | None) -> None:
        """Rename or recolor an existing dataset tag."""
        with self.transaction():
            name = self.validate_tag(name, color, tag_id)
            cursor = self._get_connection().execute(
                "UPDATE tags SET name = ?, color = ? WHERE id = ?",
                (name, color, tag_id),
            )
            if not cursor.rowcount:
                raise ValueError(f"Unknown tag: {tag_id}")

    def delete_tag(self, tag_id: int) -> None:
        """Delete a tag and its assignments."""
        with self.transaction():
            cursor = self._get_connection().execute(
                "DELETE FROM tags WHERE id = ?", (tag_id,)
            )
            if not cursor.rowcount:
                raise ValueError(f"Unknown tag: {tag_id}")

    def restore_tag(self, tag: TagRecord, media_ids: Sequence[int]) -> None:
        """Restore a deleted tag and its assignments for undo."""
        with self.transaction():
            name = self.validate_tag(tag.name, tag.color)
            conn = self._get_connection()
            conn.execute(
                "INSERT INTO tags(id, name, color) VALUES (?, ?, ?)",
                (tag.id, name, tag.color),
            )
            conn.executemany(
                "INSERT INTO media_tags(media_id, tag_id) VALUES (?, ?)",
                ((media_id, tag.id) for media_id in media_ids),
            )

    def set_media_tags(self, media_id: int, tag_ids: frozenset[int]) -> None:
        """Replace an active media item's tag assignments transactionally."""
        with self.transaction():
            if self.get_media(media_id) is None:
                raise ValueError(f"Unknown or deleted media: {media_id}")
            conn = self._get_connection()
            previous = self.media_tag_ids(media_id)
            conn.executemany(
                "DELETE FROM media_tags WHERE media_id = ? AND tag_id = ?",
                ((media_id, tag_id) for tag_id in previous - tag_ids),
            )
            conn.executemany(
                "INSERT INTO media_tags(media_id, tag_id) VALUES (?, ?)",
                ((media_id, tag_id) for tag_id in tag_ids - previous),
            )

    def class_has_annotations(
        self, class_id: int, annotation_type: AnnotationType
    ) -> bool:
        """Check for class annotations, including those on deleted media."""
        return (
            self._get_connection()
            .execute(
                "SELECT 1 FROM media_class_counts "
                "WHERE class_reference_id = ? AND annotation_type = ? LIMIT 1",
                (class_id, annotation_type.value),
            )
            .fetchone()
            is not None
        )

    def add_imported_class_metadata(
        self, class_id: int, metadata: dict[str, Any]
    ) -> None:
        """Add metadata to a class without overwriting existing fields."""
        conn = self._get_connection()
        row = conn.execute(
            "SELECT jsondata FROM classes WHERE id = ?", (class_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Class {class_id} does not exist")
        payload = orjson.loads(row[0]) if row[0] else {}
        if any(key in payload and payload[key] not in (None, []) for key in metadata):
            raise ValueError(f"Imported metadata would overwrite class {class_id}")
        payload.update(metadata)
        conn.execute(
            "UPDATE classes SET jsondata = ? WHERE id = ?",
            (orjson.dumps(payload).decode("utf-8"), class_id),
        )

    def replace_classes(self, classes: Sequence[dict[str, Any]]) -> None:
        """Replace shared class definitions."""
        conn = self._get_connection()
        # Upsert instead of DELETE-all: deleting classes cascades away media_class_counts.
        with self.transaction():
            kept_ids: list[int] = []
            for sort_order, class_def in enumerate(classes):
                class_id = int(class_def["id"])
                name = str(class_def.get("name") or f"Class {class_id}")
                color = class_def.get("color")
                existing = conn.execute(
                    "SELECT is_archived, jsondata, name FROM classes WHERE id = ?",
                    (class_id,),
                ).fetchone()
                archived = bool(
                    class_def.get("is_archived", existing[0] if existing else False)
                )
                payload = orjson.loads(existing[1]) if existing and existing[1] else {}
                payload.update(class_def)
                payload.update(
                    name=name,
                    color=color,
                    sort_order=sort_order,
                    is_archived=archived,
                )
                kept_ids.append(class_id)
                jsondata = orjson.dumps(payload).decode("utf-8")
                if existing is None:
                    conn.execute(
                        "INSERT INTO classes(id, name, color, sort_order, jsondata, is_archived) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (class_id, name, color, sort_order, jsondata, int(archived)),
                    )
                else:
                    if existing[2] != name:
                        conn.execute(
                            "UPDATE classes SET name = ? WHERE id = ?",
                            (name, class_id),
                        )
                    conn.execute(
                        "UPDATE classes SET color = ?, sort_order = ?, jsondata = ?, "
                        "is_archived = ? WHERE id = ? AND "
                        "(color IS NOT ? OR sort_order IS NOT ? OR jsondata IS NOT ? "
                        "OR is_archived IS NOT ?)",
                        (
                            color,
                            sort_order,
                            jsondata,
                            int(archived),
                            class_id,
                            color,
                            sort_order,
                            jsondata,
                            int(archived),
                        ),
                    )
            placeholders = ",".join("?" for _ in kept_ids)
            conn.execute(
                f"DELETE FROM classes WHERE is_archived = 0 AND id NOT IN ({placeholders})",
                kept_ids,
            )

    def set_class_archived(self, class_id: int, archived: bool) -> None:
        """Set one class's archive state without changing other class fields."""
        conn = self._get_connection()
        with self.transaction():
            result = conn.execute(
                "UPDATE classes SET is_archived = ?, "
                "jsondata = json_set(COALESCE(jsondata, '{}'), '$.is_archived', json(?)) "
                "WHERE id = ? AND is_archived != ?",
                (
                    int(archived),
                    "true" if archived else "false",
                    class_id,
                    int(archived),
                ),
            )
            if (
                result.rowcount == 0
                and conn.execute(
                    "SELECT 1 FROM classes WHERE id = ?", (class_id,)
                ).fetchone()
                is None
            ):
                raise ValueError(f"Class {class_id} does not exist")

    def update_class_colors(self, colors: dict[int, str]) -> None:
        conn = self._get_connection()
        with self.transaction():
            conn.executemany(
                "UPDATE classes SET color = ?, jsondata = json_set(COALESCE(jsondata, '{}'), '$.color', ?) WHERE id = ? AND color IS NOT ?",
                [(color, color, class_id, color) for class_id, color in colors.items()],
            )

    def replace_media_class_counts(
        self,
        media_id: int,
        class_counts: dict[tuple[str, int], int],
    ) -> None:
        """Replace representation and class counts for one media item."""
        conn = self._get_connection()
        with self.transaction():
            conn.execute(
                "DELETE FROM media_class_counts WHERE media_id = ?", (media_id,)
            )
            for (annotation_type, class_id), class_count in class_counts.items():
                conn.execute(
                    "INSERT INTO media_class_counts(media_id, annotation_type, class_id, count) VALUES (?, ?, ?, ?)",
                    (media_id, annotation_type, int(class_id), int(class_count)),
                )

    def upsert_class(self, *, class_id: int, name: str, color: str | None) -> None:
        conn = self._get_connection()
        row = conn.execute(
            "SELECT sort_order, jsondata FROM classes WHERE id = ?",
            (class_id,),
        ).fetchone()
        sort_order = int(row[0]) if row else self._next_class_sort_order(conn)
        existing = orjson.loads(row[1]) if row and row[1] else {}
        existing.update({"name": name, "color": color, "sort_order": sort_order})
        conn.execute(
            "INSERT INTO classes(id, name, color, sort_order, jsondata) VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, color=excluded.color, sort_order=excluded.sort_order, jsondata=excluded.jsondata",
            (class_id, name, color, sort_order, orjson.dumps(existing).decode("utf-8")),
        )

    def insert_imported_class(
        self, *, class_id: int, name: str, color: str | None, metadata: dict[str, Any]
    ) -> None:
        """Insert a new class while retaining imported category metadata."""
        conn = self._get_connection()
        sort_order = self._next_class_sort_order(conn)
        payload = {
            **metadata,
            "id": class_id,
            "name": name,
            "color": color,
            "sort_order": sort_order,
            "is_archived": False,
        }
        conn.execute(
            "INSERT INTO classes(id, name, color, sort_order, jsondata) VALUES (?, ?, ?, ?, ?)",
            (class_id, name, color, sort_order, orjson.dumps(payload).decode("utf-8")),
        )

    def delete_class(self, class_id: int) -> bool:
        conn = self._get_connection()
        before = (
            conn.execute("SELECT 1 FROM classes WHERE id = ?", (class_id,)).fetchone()
            is not None
        )
        conn.execute("DELETE FROM classes WHERE id = ?", (class_id,))
        return before

    def next_class_id(self) -> int:
        return self._next_id(self._get_connection(), "classes")

    def _next_class_sort_order(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM classes"
        ).fetchone()
        return int(row[0]) if row else 0

    def _next_id(self, conn: sqlite3.Connection, table: str) -> int:
        row = conn.execute(f"SELECT COALESCE(MAX(id), 0) + 1 FROM {table}").fetchone()
        return int(row[0]) if row else 1

    def _get_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            existing_database = self._db_path.exists()
            if existing_database:
                with closing(
                    sqlite3.connect(
                        f"{self._db_path.resolve().as_uri()}?mode=ro", uri=True
                    )
                ) as existing:
                    version = read_index_version(existing, self._db_path)
                    if not self._allow_pending_rebuild:
                        pending_rebuild = existing.execute(
                            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                            "AND name IN ('legacy_media_counts', 'legacy_class_counts') LIMIT 1"
                        ).fetchone()
                        if (
                            version < _ANNOTATION_COUNTS_SCHEMA_VERSION
                            or pending_rebuild
                        ):
                            raise IndexAnnotationRebuildRequired(
                                "The dataset index needs an annotation rebuild before it can be used."
                            )
            connection = sqlite3.connect(str(self._db_path), isolation_level=None)
            connection.row_factory = sqlite3.Row
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                if existing_database:
                    migrate_index(connection, self._db_path)
                    ensure_archive_tracking(connection, self._db_path)
                    if (
                        not self._allow_pending_rebuild
                        and connection.execute(
                            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'legacy_media_counts'"
                        ).fetchone()
                    ):
                        raise IndexAnnotationRebuildRequired(
                            "The dataset index needs an annotation rebuild before it can be used."
                        )
            except Exception:
                connection.close()
                raise
            self._conn = connection
        return self._conn

    def export_table(
        self,
        table_name: str,
        export_dir: Path,
        cursor: sqlite3.Cursor,
        chunk_size: int = 100_000,
        on_chunk: Callable[[int, int], None] | None = None,
    ) -> None:
        """Exports the specified table to the given directory as a | separated csv in chunks.

        on_chunk, when given, is called with (rows_exported, total_rows) after each chunk.
        """
        assert table_name in TABLE_NAMES, f"Invalid table name: {table_name}"
        export_dir.mkdir(parents=True, exist_ok=True)
        export_path = export_dir / f"{table_name}.csv"

        cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
        total_rows = cursor.fetchone()[0]
        columns = [
            f'"{row[1]}"'
            for row in cursor.execute(f'PRAGMA table_xinfo("{table_name}")')
            if row[6] == 0
        ]
        selection = ", ".join(columns)
        if total_rows == 0:
            pl.read_database(
                query=f"SELECT {selection} FROM {table_name} LIMIT 0",
                connection=cursor.connection,
            ).write_csv(export_path, separator="|")
            return

        # ensure clean overwrite by truncating
        with open(export_path, "w", encoding="utf-8", newline="") as fh:
            for chunk_index, offset in enumerate(range(0, total_rows, chunk_size)):
                query = f"SELECT {selection} FROM {table_name} LIMIT {chunk_size} OFFSET {offset}"
                df_chunk = pl.read_database(query=query, connection=cursor.connection)
                df_chunk.write_csv(fh, separator="|", include_header=chunk_index == 0)
                if on_chunk is not None:
                    on_chunk(min(offset + chunk_size, total_rows), total_rows)

    def archive(
        self,
        export_dir: Path,
        chunk_size: int = 100_000,
        progress: Callable[[int, int, str], None] | None = None,
        *,
        dataset_format_version: int = DATASET_FORMAT_VERSION,
        verify_checksums: bool = False,
    ) -> None:
        """Publish a validated, incremental CSV snapshot at stable paths.

        Existing CSVs get lightweight checks unless verify_checksums is enabled
        for an upgrade. Newly exported CSVs are always hashed for the manifest.
        progress, when given, is called with (tables_done, total_tables, message).
        """
        if chunk_size < 1:
            raise ValueError("Archive chunk_size must be positive")
        if self._get_connection().in_transaction:
            raise RuntimeError("Cannot publish an archive inside an index transaction")
        index_version = read_index_version(self._get_connection(), self._db_path)
        if (
            type(dataset_format_version) is not int
            or dataset_format_version < MIN_SUPPORTED_DATASET_FORMAT_VERSION
            or dataset_format_version not in DATASET_FORMATS
            or index_version
            not in DATASET_FORMATS[dataset_format_version].compatible_index_schemas
        ):
            raise UnsupportedArchiveVersionError(
                "Unsupported dataset/index archive version pair"
            )
        with archive_lock(export_dir):
            recover_archive(export_dir)
            with self.transaction():
                # Reserve the writer lock before reading any export data.
                self._get_connection().execute(
                    "UPDATE archive_dirty_tables SET table_name = table_name WHERE 0"
                )
                self._archive(
                    export_dir,
                    chunk_size,
                    progress,
                    dataset_format_version,
                    verify_checksums=verify_checksums,
                )

    def _archive(
        self,
        export_dir: Path,
        chunk_size: int,
        progress: Callable[[int, int, str], None] | None,
        dataset_format_version: int,
        *,
        verify_checksums: bool,
    ) -> None:
        try:
            manifest = validate_archive(
                export_dir, allow_legacy=False, verify_checksums=verify_checksums
            )
        except UnsupportedArchiveVersionError:
            raise
        except ArchiveRecoveryError as exc:
            _logger.info("A full archive refresh is required: %s", exc)
            manifest = None
        dirty = (
            self.dirty_archive_tables()
            if manifest is not None
            and export_dir.resolve() == (self._db_path.parent / "metadata").resolve()
            else frozenset(TABLE_NAMES)
        )
        total_tables = len(TABLE_NAMES)
        if (
            manifest is not None
            and not dirty
            and manifest["dataset_format_version"] == dataset_format_version
        ):
            if progress is not None:
                progress(total_tables, total_tables, "Dataset index export complete")
            return
        cursor = self._get_connection().cursor()
        try:
            with preparing_archive(export_dir) as prepared:
                files: dict[str, dict[str, int | str]] = {}
                for table_index, table_name in enumerate(TABLE_NAMES):
                    on_chunk: Callable[[int, int], None] | None = None
                    if progress is not None:
                        progress(
                            table_index, total_tables, f"Exporting {table_name}..."
                        )

                        def report_chunk(
                            done: int,
                            rows: int,
                            *,
                            _i: int = table_index,
                            _name: str = table_name,
                        ) -> None:
                            progress(
                                _i,
                                total_tables,
                                f"Exporting {_name}: {done:,}/{rows:,} rows",
                            )

                        on_chunk = report_chunk
                    target = prepared / f"{table_name}.csv"
                    if table_name in dirty:
                        self.export_table(
                            table_name,
                            prepared,
                            cursor,
                            chunk_size=chunk_size,
                            on_chunk=on_chunk,
                        )
                    else:
                        shutil.copyfile(export_dir / target.name, target)
                    sync_file(target)
                    if table_name in dirty:
                        files[target.name] = file_record(target)
                    else:
                        assert manifest is not None
                        files[target.name] = manifest["files"][target.name]
                write_json(
                    prepared / MANIFEST_NAME,
                    {
                        "dataset_format_version": dataset_format_version,
                        "index_schema_version": read_index_version(
                            self._get_connection(), self._db_path
                        ),
                        "files": files,
                    },
                )
                publish_archive(
                    export_dir,
                    prepared,
                    reused_files=frozenset(
                        f"{table}.csv" for table in TABLE_NAMES if table not in dirty
                    ),
                    verify_checksums=verify_checksums,
                )
                if (
                    export_dir.resolve()
                    == (self._db_path.parent / "metadata").resolve()
                ):
                    cursor.execute("DELETE FROM archive_dirty_tables")
        finally:
            cursor.close()
        if progress is not None:
            progress(total_tables, total_tables, "Dataset index export complete")

    def rehydrate_table(
        self,
        table_name: str,
        import_dir: Path,
        cursor: sqlite3.Cursor,
        chunk_size: int = 100_000,
        on_chunk: Callable[[int], None] | None = None,
    ) -> None:
        assert (
            table_name
            in get_index_schema(
                read_index_version(cursor.connection, self._db_path)
            ).tables
        ), f"Invalid table name: {table_name}"
        import_path = import_dir / f"{table_name}.csv"

        if not import_path.exists():
            _logger.info(
                f"{table_name} import file does not exist. Skipping rehydration."
            )
            return

        csv_reader = pl.scan_csv(
            import_path,
            separator="|",
            has_header=True,
            infer_schema_length=0,
        )
        # generated columns (e.g. media.has_annotations) are computed by SQLite and cannot be inserted
        generated_columns = _GENERATED_COLUMNS.get(table_name, frozenset())
        # CSVs archived by older versions may carry columns that no longer exist (e.g. media.checksum).
        table_info = cursor.execute(f"PRAGMA table_info({table_name})").fetchall()
        table_columns = {str(row[1]) for row in table_info}
        numeric_columns = {
            row[1] for row in table_info if row[2].upper() in {"INTEGER", "REAL"}
        }
        columns = [
            name
            for name in csv_reader.collect_schema().names()
            if name not in generated_columns and name in table_columns
        ]
        col_name = ", ".join([f'"{col}"' for col in columns])
        placeholders = ", ".join(["?" for _ in columns])
        insert_query = f"INSERT INTO {table_name} ({col_name}) VALUES ({placeholders})"

        imported = 0
        for df_chunk in csv_reader.select(
            [
                pl.col(name).replace(["NULL", "null", "None"], None)
                if name in numeric_columns
                else pl.col(name)
                for name in columns
            ]
        ).collect_batches(chunk_size=chunk_size, engine="streaming"):
            cursor.executemany(insert_query, df_chunk.iter_rows())
            imported += df_chunk.height
            if on_chunk is not None:
                on_chunk(imported)

    def rehydrate(
        self,
        metadata_dir: Path,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        annotations_dir: Path | None = None,
        require_manifest: bool = False,
        historical: bool = False,
        dataset_format_version: int | None = None,
    ) -> None:
        """Build and validate a replacement index before publishing it.

        Historical mode does not recover or modify the source archive. It scans
        JSONL only when rebuilding counts from a legacy schema. Both modes
        migrate the replacement SQLite index locally before publication.

        Args:
            metadata_dir: Directory containing the exported CSV tables.
            progress: Optional progress callback; exceptions cancel the rebuild.
            annotations_dir: JSONL directory for normal reconciliation or
                historical legacy-count reconstruction.
            require_manifest: Reject legacy archives without a manifest.
            historical: Preserve the source archive and skip pending archive
                rollback; current-schema counts need no JSONL reconciliation.
            dataset_format_version: Expected saved dataset version, if known.
                The manifest must match this version.

        Raises:
            ArchiveRecoveryError: If the source versions or archive are invalid.
            ValueError: If requested annotation reconciliation fails.
            sqlite3.Error: If index validation or publication fails.
            OSError: If source files or the local index cannot be accessed.
        """
        if dataset_format_version is not None and (
            type(dataset_format_version) is not int
            or dataset_format_version < MIN_SUPPORTED_DATASET_FORMAT_VERSION
            or dataset_format_version not in DATASET_FORMATS
        ):
            raise UnsupportedArchiveVersionError(
                f"Unsupported dataset version {dataset_format_version}"
            )
        if dataset_format_version is not None:
            require_manifest = True
        with archive_lock(metadata_dir):
            if not metadata_dir.is_dir():
                raise FileNotFoundError(
                    f"Dataset metadata directory does not exist: {metadata_dir}"
                )
            if not historical:
                recover_archive(metadata_dir)
            manifest = validate_archive(metadata_dir, allow_legacy=not require_manifest)
            if (
                manifest is not None
                and dataset_format_version is not None
                and manifest["dataset_format_version"] != dataset_format_version
            ):
                raise ArchiveRecoveryError(
                    f"Archive dataset version {manifest['dataset_format_version']} "
                    f"does not match dataset descriptor version {dataset_format_version}: "
                    f"{metadata_dir}"
                )
            self._restore_archive(
                metadata_dir,
                manifest=manifest,
                progress=progress,
                annotations_dir=(
                    annotations_dir
                    if not historical
                    or manifest is None
                    or manifest["index_schema_version"] < INDEX_SCHEMA_VERSION
                    else None
                ),
            )

    def _restore_archive(
        self,
        metadata_dir: Path,
        *,
        manifest: dict[str, Any] | None,
        progress: Callable[[int, int, str], None] | None,
        annotations_dir: Path | None,
    ) -> None:
        self.close()
        if self._db_path.exists():
            try:
                with closing(
                    sqlite3.connect(
                        f"{self._db_path.resolve().as_uri()}?mode=ro", uri=True
                    )
                ) as existing:
                    read_index_version(existing, self._db_path)
            except sqlite3.DatabaseError as exc:
                if exc.sqlite_errorcode not in (
                    sqlite3.SQLITE_NOTADB,
                    sqlite3.SQLITE_CORRUPT,
                ):
                    raise
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        recovery_root = self._db_path.parent / ".visverity-recovery"
        if recovery_root.is_symlink():
            raise ArchiveRecoveryError(
                f"Recovery workspace must not be a symlink: {recovery_root}"
            )
        recovery_root.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="rebuild-", dir=recovery_root) as directory:
            temporary_path = Path(directory) / "index.sqlite"
            replacement = type(self)(temporary_path, allow_pending_rebuild=True)
            replacement._rehydrate(
                metadata_dir,
                progress=progress,
                index_schema_version=manifest["index_schema_version"]
                if manifest is not None
                else 1,
            )
            try:
                if (
                    manifest is not None
                    and manifest["index_schema_version"] == INDEX_SCHEMA_VERSION
                    and metadata_dir.resolve()
                    == (self._db_path.parent / "metadata").resolve()
                ):
                    # The imported current-schema tables match the canonical
                    # archive; subsequent reconciliation must track real repairs.
                    replacement._get_connection().execute(
                        "DELETE FROM archive_dirty_tables"
                    )
                if (
                    replacement.has_pending_annotation_rebuild()
                    and annotations_dir is None
                ):
                    raise ValueError(
                        "Rebuilding legacy annotation counts requires the annotation JSONL directory."
                    )
                if annotations_dir is not None:
                    replacement.reconcile_archive_annotations(
                        annotations_dir, progress=progress
                    )
                    connection = replacement._get_connection()
                    if connection.execute("PRAGMA foreign_key_check").fetchall():
                        raise sqlite3.IntegrityError(
                            "Invalid annotation class references"
                        )
            finally:
                replacement.close()
            if self._db_path.exists():
                try:
                    with closing(
                        sqlite3.connect(self._db_path, isolation_level=None)
                    ) as previous:
                        checkpoint = previous.execute(
                            "PRAGMA wal_checkpoint(TRUNCATE)"
                        ).fetchone()
                        if checkpoint[0] != 0:
                            raise sqlite3.OperationalError(
                                "Dataset index is still in use; close readers before rebuilding."
                            )
                except sqlite3.DatabaseError as exc:
                    if exc.sqlite_errorcode not in (
                        sqlite3.SQLITE_NOTADB,
                        sqlite3.SQLITE_CORRUPT,
                    ):
                        raise
                if any(
                    Path(f"{self._db_path}{suffix}").exists()
                    for suffix in ("-wal", "-shm")
                ):
                    raise sqlite3.OperationalError(
                        "Dataset index readers must be closed before publication."
                    )
            if progress is not None:
                progress(0, 0, "Publishing rebuilt dataset index...")
            sync_file(temporary_path)
            temporary_path.replace(self._db_path)
            sync_directory(self._db_path.parent)
        for abandoned in recovery_root.iterdir():
            if (
                abandoned.name.startswith("rebuild-")
                and abandoned.is_dir()
                and not abandoned.is_symlink()
            ):
                shutil.rmtree(abandoned)
        if not any(recovery_root.iterdir()):
            recovery_root.rmdir()
        sync_directory(self._db_path.parent)

    def _rehydrate(
        self,
        metadata_dir: Path,
        *,
        progress: Callable[[int, int, str], None] | None = None,
        index_schema_version: int = INDEX_SCHEMA_VERSION,
    ) -> None:
        """Creates a clean dataset index by rehydrating it from the specified metadata directory.

        Args:
            metadata_dir: Directory containing the exported dataset index tables.

        """
        self.close()

        if self._db_path.exists():  # delete old index
            self._db_path.unlink()

        conn = self._get_connection()
        definition = get_index_schema(index_schema_version)
        cursor = conn.cursor()
        try:
            if progress is not None:
                progress(0, 0, "Preparing dataset index...")
            conn.executescript(definition.create_sql)
            cursor.execute(f"PRAGMA user_version = {index_schema_version}")
            validate_index(conn, self._db_path, index_schema_version)
            cursor.execute("PRAGMA foreign_keys = OFF;")
            cursor.execute("PRAGMA synchronous = OFF;")
            cursor.execute("PRAGMA journal_mode = MEMORY;")
            cursor.execute("PRAGMA cache_size = -65536;")
            if progress is not None:
                progress(
                    0,
                    0,
                    "Deferring triggers and secondary indexes until after migration...",
                )

            cursor.execute("BEGIN TRANSACTION;")
            _logger.info("\nBeginning bulk import...")
            for table_name in definition.tables:
                _logger.info(f"Rehydrating table: {table_name}")
                if progress is None:
                    self.rehydrate_table(table_name, metadata_dir, cursor)
                else:
                    progress(0, 0, f"Rehydrating {table_name} table...")
                    path = metadata_dir / f"{table_name}.csv"
                    rows = 0
                    if path.exists():
                        reader = pl.scan_csv(path, separator="|", infer_schema_length=0)
                        first_column = reader.collect_schema().names()[0]
                        for batch in reader.select(first_column).collect_batches(
                            chunk_size=5_000, engine="streaming"
                        ):
                            rows += batch.height
                            progress(0, 0, f"Counting {table_name}: {rows:,} rows")
                    progress(0, max(rows, 1), f"Rehydrating {table_name} table...")
                    self.rehydrate_table(
                        table_name,
                        metadata_dir,
                        cursor,
                        chunk_size=5_000,
                        on_chunk=lambda count, name=table_name, total=rows: progress(
                            count,
                            max(total, 1),
                            f"Rehydrating {name} table: {count:,}/{total:,} rows",
                        ),
                    )
                    if rows == 0:
                        progress(1, 1, f"Rehydrating {table_name} table: 0/0 rows")
            cursor.execute("COMMIT;")
            if progress is not None:
                progress(0, 0, "Migrating restored dataset index...")
            migrate_index(conn, self._db_path)
            if progress is not None:
                progress(0, 0, "Building secondary indexes...")
            _logger.info("\nRebuilding secondary indexes...")
            self.initialize()
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
            ):
                if progress is not None:
                    progress(0, 0, f"Building secondary index {name}...")
            if progress is not None:
                progress(0, 0, "Building search index...")
            _logger.info("\nRebuilding FTS5 search index...")
            cursor.execute(
                "INSERT INTO media_fts(media_fts, rank) VALUES ('pgsz', 16384)"
            )
            cursor.execute("BEGIN TRANSACTION;")
            cursor.execute(FTS_REBUILD_SQL)
            cursor.execute("COMMIT;")
            if progress is not None:
                progress(0, 0, "Restoring triggers and rebuilding summary...")
            self.initialize()
            if progress is not None:
                progress(0, 0, "Checking foreign keys...")

            cursor.execute("PRAGMA foreign_keys = ON;")
            fk_errors = cursor.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_errors:
                raise sqlite3.IntegrityError(
                    f"Foreign key violations detected: {fk_errors}"
                )
            _logger.info("Foreign key check passed successfully.")
            if progress is not None:
                progress(0, 0, "Checking SQLite integrity...")
            if cursor.execute("PRAGMA quick_check").fetchall()[0][0] != "ok":
                raise sqlite3.IntegrityError("Dataset index validation failed.")
            if progress is not None:
                progress(0, 0, "Checking search index integrity...")
            cursor.execute(
                "INSERT INTO media_fts(media_fts) VALUES ('integrity-check')"
            )
            if progress is not None:
                progress(0, 0, "Finalizing dataset index...")
            cursor.execute("PRAGMA SYNCHRONOUS = NORMAL;")
            cursor.execute("PRAGMA JOURNAL_MODE = WAL;")
            _logger.info("Analyzing table statistics for query planner...")
            cursor.execute("ANALYZE;")
            cursor.execute("PRAGMA optimize;")
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            self.close()
            self._db_path.unlink(missing_ok=True)
            raise
        finally:
            self.close()
