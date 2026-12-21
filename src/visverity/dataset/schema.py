"""
The current schema for all the tables used by the DatasetIndex.
"""

VALID_MEDIA_TYPES = {"image", "video"}
VALID_STATUSES = {"unstarted", "in_progress", "done", "skipped", "review"}
VALID_RUN_STATUSES = {"active", "completed"}
TABLE_NAMES = tuple(
    [
        "users",
        "annotation_runs",
        "tags",
        "classes",
        "media",
        "media_tags",
        "media_class_counts",
        "dataset_traceability_logs",
        "dataset_splits",
    ]
)


FTS_INSERT_SELECT_SQL = """
    INSERT INTO media_fts(rowid, media_id, rel_path, filename, tags_concat, classes_concat)
    SELECT m.id, m.id, m.rel_path || ' ' || m.logical_path,
        replace(m.rel_path, rtrim(m.rel_path, replace(m.rel_path, '/', '')), ''),
        (SELECT COALESCE(GROUP_CONCAT(t.name, ' '), '') FROM media_tags mt JOIN tags t ON mt.tag_id = t.id WHERE mt.media_id = m.id),
        (SELECT COALESCE(GROUP_CONCAT(c.name, ' '), '') FROM media_class_counts cc JOIN classes c ON c.id = cc.class_reference_id WHERE cc.media_id = m.id AND cc.count > 0 AND c.is_archived = 0)
"""
FTS_REBUILD_SQL = FTS_INSERT_SELECT_SQL + " FROM media m WHERE m.is_deleted = 0"

SCHEMA = f"""
    PRAGMA foreign_keys = ON;

    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL UNIQUE,       -- Text handle matching dataset_traceability_logs.user_id
        name TEXT NOT NULL,                  -- Display name (e.g., 'Jon Badger')
        email TEXT UNIQUE,                   -- Optional/Required email
        is_active BOOLEAN NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );


    CREATE TABLE IF NOT EXISTS annotation_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'completed')),
        oxen_commit_hash TEXT, created_at TEXT NOT NULL, completed_at TEXT
    );
    CREATE TABLE IF NOT EXISTS media (
        id INTEGER PRIMARY KEY, rel_path TEXT NOT NULL UNIQUE,
        import_id TEXT, logical_path TEXT NOT NULL,
        is_linked INTEGER NOT NULL DEFAULT 0 CHECK(is_linked IN (0, 1)),
        media_type TEXT NOT NULL DEFAULT 'image' CHECK(media_type IN ('image', 'video')),
        width INTEGER, height INTEGER, extra_metadata JSONB, jsondata JSONB,
        annotation_status TEXT NOT NULL DEFAULT 'unstarted' CHECK(annotation_status IN ('unstarted', 'in_progress', 'done', 'skipped', 'review')),
        current_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
        annotator_id TEXT NOT NULL DEFAULT 'local_user',
        is_deleted INTEGER NOT NULL DEFAULT 0 CHECK(is_deleted IN (0, 1)), deleted_at TEXT,
        deleted_in_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
        deleted_commit_hash TEXT, deletion_reason TEXT, updated_at TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_media_logical_path ON media(logical_path);
    CREATE TABLE IF NOT EXISTS tags (
        id INTEGER PRIMARY KEY AUTOINCREMENT, 
        name TEXT NOT NULL UNIQUE,
        color TEXT);
    CREATE TABLE IF NOT EXISTS media_tags (
        media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        PRIMARY KEY(media_id, tag_id)
    );
    CREATE TABLE IF NOT EXISTS classes (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT, sort_order INTEGER NOT NULL DEFAULT 0,
        jsondata JSONB,
        is_archived INTEGER NOT NULL DEFAULT 0 CHECK(is_archived IN (0, 1))
    );

    CREATE TABLE IF NOT EXISTS media_class_counts (
        media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        annotation_type TEXT NOT NULL CHECK(annotation_type IN ('bbox', 'mask', 'polygon', 'keypoints', 'caption', 'image_class')),
        class_id INTEGER NOT NULL,
        class_reference_id INTEGER GENERATED ALWAYS AS (CASE WHEN annotation_type = 'caption' THEN NULL ELSE class_id END) VIRTUAL REFERENCES classes(id) ON DELETE RESTRICT,
        count INTEGER NOT NULL CHECK(count > 0),
        CHECK(annotation_type != 'caption' OR class_id = -1),
        PRIMARY KEY(media_id, annotation_type, class_id)
    );
    CREATE TABLE IF NOT EXISTS dataset_traceability_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        
        -- Traceability Relationships
        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,          -- The self-declared operator identity
        
        -- Event Metadata
        prev_oxen_commit_hash TEXT,          -- The Oxen commit hash of the previous state
        oxen_commit_hash TEXT,               -- Anchors this log entry to a specific Oxen state snapshot
        timestamp TEXT NOT NULL,             -- ISO 8601 string with local timezone offset
        summary JSONB,                       -- The deterministic data payload (e.g., box coords)
        
        -- Cryptographic Hash Chain Columns
        previous_entry_hash TEXT,            -- The 'entry_hash' value of the immediately preceding row
        entry_hash TEXT NOT NULL UNIQUE      -- SHA-256 hash of this entire row's contents + previous_entry_hash
    );

    CREATE TABLE IF NOT EXISTS dataset_splits (
        media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        split TEXT NOT NULL CHECK(split IN ('train', 'val', 'test')),
        created_at TEXT NOT NULL,
        PRIMARY KEY(media_id, split)
    );

    CREATE TABLE IF NOT EXISTS dataset_summary_stats (
        id INTEGER PRIMARY KEY CHECK (id = 1), -- Guarantees a single summary row
        total_media INTEGER NOT NULL DEFAULT 0,
        total_active_media INTEGER NOT NULL DEFAULT 0, -- is_deleted = 0
        total_annotations INTEGER NOT NULL DEFAULT 0,
        unstarted_count INTEGER NOT NULL DEFAULT 0,
        in_progress_count INTEGER NOT NULL DEFAULT 0,
        review_count INTEGER NOT NULL DEFAULT 0,
        done_count INTEGER NOT NULL DEFAULT 0,
        skipped_count INTEGER NOT NULL DEFAULT 0,
        last_updated_at TEXT NOT NULL
    );

    -- ============================================================================
    -- FULL-TEXT SEARCH VIRTUAL TABLE FOR MEDIA
    -- ============================================================================

    CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(
        media_id UNINDEXED,
        rel_path,
        filename,
        tags_concat,       -- Space-separated tag names for fast lookup
        classes_concat,    -- Space-separated names of classes with at least one annotation
        content='',
        contentless_delete=1,  -- Row-id deletes; 'delete' commands with recomputed values corrupt the index
        tokenize='trigram'     -- Substring matching (e.g. '750' in 'sa_223750.jpg'); needs 3+ chars
    );

    -- ============================================================================
    -- HELPER TRIGGER: REFRESH SINGLE MEDIA FTS RECORD
    -- ============================================================================

    -- A. INSERT ON MEDIA (Only if not soft-deleted)
    CREATE TRIGGER IF NOT EXISTS trg_media_fts_after_insert
    AFTER INSERT ON media
    FOR EACH ROW
    WHEN NEW.is_deleted = 0
    BEGIN
        INSERT INTO media_fts(rowid, media_id, rel_path, filename, tags_concat, classes_concat)
        VALUES (
            NEW.id,
            NEW.id,
            NEW.rel_path || ' ' || NEW.logical_path,
            replace(NEW.rel_path, rtrim(NEW.rel_path, replace(NEW.rel_path, '/', '')), ''),
            (
                SELECT COALESCE(GROUP_CONCAT(t.name, ' '), '')
                FROM media_tags mt
                JOIN tags t ON mt.tag_id = t.id
                WHERE mt.media_id = NEW.id
            ),
            (
                SELECT COALESCE(GROUP_CONCAT(c.name, ' '), '')
                FROM media_class_counts cc
                JOIN classes c ON c.id = cc.class_reference_id
                WHERE cc.media_id = NEW.id AND cc.count > 0 AND c.is_archived = 0
            )
        );
    END;

    -- B. UPDATE ON MEDIA (Handles path changes, soft-deletes, and un-deletes)
    CREATE TRIGGER IF NOT EXISTS trg_media_fts_after_update
    AFTER UPDATE ON media
    FOR EACH ROW
    BEGIN
        -- Step 1: Always remove existing entry from FTS index
        DELETE FROM media_fts WHERE rowid = OLD.id;

        -- Step 2: Re-insert ONLY if the media item is NOT soft-deleted
        INSERT INTO media_fts(rowid, media_id, rel_path, filename, tags_concat, classes_concat)
        SELECT
            NEW.id,
            NEW.id,
            NEW.rel_path || ' ' || NEW.logical_path,
            replace(NEW.rel_path, rtrim(NEW.rel_path, replace(NEW.rel_path, '/', '')), ''),
            (SELECT COALESCE(GROUP_CONCAT(t.name, ' '), '') FROM media_tags mt JOIN tags t ON mt.tag_id = t.id WHERE mt.media_id = NEW.id),
            (SELECT COALESCE(GROUP_CONCAT(c.name, ' '), '') FROM media_class_counts cc JOIN classes c ON c.id = cc.class_reference_id WHERE cc.media_id = NEW.id AND cc.count > 0 AND c.is_archived = 0)
        WHERE NEW.is_deleted = 0;
    END;

    -- C. HARD DELETE ON MEDIA (Safeguard if record is purged from DB)
    CREATE TRIGGER IF NOT EXISTS trg_media_fts_after_hard_delete
    AFTER DELETE ON media
    FOR EACH ROW
    BEGIN
        DELETE FROM media_fts WHERE rowid = OLD.id;
    END;

    -- ============================================================================
    -- TAG TRIGGERS: REFRESH FTS WHEN TAGS ARE ADDED OR REMOVED
    -- ============================================================================

    -- D. INSERT ON MEDIA_TAGS (Tag added to image)
    CREATE TRIGGER IF NOT EXISTS trg_media_tags_after_insert
    AFTER INSERT ON media_tags
    FOR EACH ROW
    BEGIN
        -- Force update on media to trigger trg_media_fts_after_update
        UPDATE media 
        SET updated_at = CURRENT_TIMESTAMP 
        WHERE id = NEW.media_id AND is_deleted = 0;
    END;

    -- E. DELETE ON MEDIA_TAGS (Tag removed from image)
    CREATE TRIGGER IF NOT EXISTS trg_media_tags_after_delete
    AFTER DELETE ON media_tags
    FOR EACH ROW
    BEGIN
        -- Force update on media to trigger trg_media_fts_after_update
        UPDATE media 
        SET updated_at = CURRENT_TIMESTAMP 
        WHERE id = OLD.media_id AND is_deleted = 0;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_tags_after_name_update
    AFTER UPDATE OF name ON tags
    FOR EACH ROW
    WHEN OLD.name IS NOT NEW.name
    BEGIN
        UPDATE media SET updated_at = updated_at
        WHERE is_deleted = 0 AND id IN (
            SELECT media_id FROM media_tags WHERE tag_id = NEW.id
        );
    END;

    -- ============================================================================
    -- CLASS TRIGGERS: REFRESH FTS WHEN CLASS COUNTS OR CLASS NAMES CHANGE
    -- ============================================================================

    CREATE TRIGGER IF NOT EXISTS trg_media_class_counts_after_insert
    AFTER INSERT ON media_class_counts
    FOR EACH ROW
    BEGIN
        UPDATE media SET updated_at = updated_at WHERE id = NEW.media_id AND is_deleted = 0;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_media_class_counts_after_update
    AFTER UPDATE ON media_class_counts
    FOR EACH ROW
    BEGIN
        UPDATE media SET updated_at = updated_at WHERE id = NEW.media_id AND is_deleted = 0;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_media_class_counts_after_delete
    AFTER DELETE ON media_class_counts
    FOR EACH ROW
    BEGIN
        UPDATE media SET updated_at = updated_at WHERE id = OLD.media_id AND is_deleted = 0;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_classes_after_name_update
    AFTER UPDATE OF name ON classes
    FOR EACH ROW
    BEGIN
        UPDATE media SET updated_at = updated_at
        WHERE is_deleted = 0 AND id IN (SELECT media_id FROM media_class_counts WHERE class_reference_id = NEW.id);
    END;

    CREATE TRIGGER IF NOT EXISTS trg_classes_after_archive_update
    AFTER UPDATE OF is_archived ON classes
    FOR EACH ROW
    WHEN OLD.is_archived IS NOT NEW.is_archived
    BEGIN
        DELETE FROM media_fts
        WHERE rowid IN (SELECT media_id FROM media_class_counts WHERE class_reference_id = NEW.id);
        {FTS_INSERT_SELECT_SQL}
        FROM media m
        WHERE m.is_deleted = 0 AND m.id IN
            (SELECT media_id FROM media_class_counts WHERE class_reference_id = NEW.id);
    END;

    -- ============================================================================
    -- INDEXES
    -- ============================================================================

    CREATE INDEX IF NOT EXISTS idx_users_user_id ON users(user_id);
    CREATE INDEX IF NOT EXISTS idx_traceability_user ON dataset_traceability_logs(user_id);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_active_run ON annotation_runs(status) WHERE status = 'active';
    CREATE INDEX IF NOT EXISTS idx_media_status ON media(annotation_status, current_run_id);
    CREATE INDEX IF NOT EXISTS idx_media_active_grid ON media(is_deleted, annotation_status);
    CREATE INDEX IF NOT EXISTS idx_media_deleted_id ON media(is_deleted, id);
    CREATE INDEX IF NOT EXISTS idx_class_counts_lookup ON media_class_counts(class_reference_id, annotation_type, media_id);
    CREATE INDEX IF NOT EXISTS idx_class_counts_class_media ON media_class_counts(class_reference_id, media_id, annotation_type, count);
    CREATE INDEX IF NOT EXISTS idx_media_tags_tag_media ON media_tags(tag_id, media_id);
    CREATE INDEX IF NOT EXISTS idx_splits_split ON dataset_splits(split);
    CREATE INDEX IF NOT EXISTS idx_splits_split_media ON dataset_splits(split, media_id);
"""

_STATUS_COUNT_COLUMNS = {
    "unstarted": "unstarted_count",
    "in_progress": "in_progress_count",
    "review": "review_count",
    "done": "done_count",
    "skipped": "skipped_count",
}

SUMMARY_TRIGGER_NAMES = (
    "trg_summary_after_media_insert",
    "trg_summary_before_media_delete",
    "trg_summary_after_media_update",
    "trg_summary_after_count_insert",
    "trg_summary_after_count_update",
    "trg_summary_after_count_delete",
)


def _summary_trigger_sql() -> str:
    """Build triggers that keep dataset_summary_stats current with O(1) work per media write."""

    def contribution(row: str) -> dict[str, str]:
        active = f"({row}.is_deleted = 0)"
        terms = {
            "total_media": "1",
            "total_active_media": active,
            "total_annotations": (
                f"CASE WHEN {row}.is_deleted = 0 THEN "
                f"COALESCE((SELECT SUM(count) FROM media_class_counts WHERE media_id = {row}.id), 0) "
                "ELSE 0 END"
            ),
        }
        for status, column in _STATUS_COUNT_COLUMNS.items():
            terms[column] = (
                f"({row}.is_deleted = 0 AND {row}.annotation_status = '{status}')"
            )
        return terms

    def assignments(add: str | None, subtract: str | None) -> str:
        added = contribution(add) if add else {}
        removed = contribution(subtract) if subtract else {}
        columns = added.keys() | removed.keys()
        lines = []
        for column in contribution("NEW"):
            if column not in columns:
                continue
            expr = column
            if column in removed:
                expr += f" - {removed[column]}"
            if column in added:
                expr += f" + {added[column]}"
            lines.append(f"{column} = {expr}")
        lines.append("last_updated_at = datetime('now')")
        return ",\n            ".join(lines)

    def trigger(
        name: str,
        event: str,
        add: str | None,
        subtract: str | None,
        *,
        when: str = "AFTER",
    ) -> str:
        return f"""
    CREATE TRIGGER IF NOT EXISTS {name}
    {when} {event} ON media
    FOR EACH ROW
    BEGIN
        UPDATE dataset_summary_stats SET
            {assignments(add, subtract)}
        WHERE id = 1;
    END;
"""

    insert_name, delete_name, update_name, *_ = SUMMARY_TRIGGER_NAMES
    return (
        trigger(insert_name, "INSERT", "NEW", None)
        + trigger(delete_name, "DELETE", None, "OLD", when="BEFORE")
        + trigger(
            update_name,
            "UPDATE OF is_deleted, annotation_status",
            "NEW",
            "OLD",
        )
        + """
    CREATE TRIGGER IF NOT EXISTS trg_summary_after_count_insert
    AFTER INSERT ON media_class_counts
    BEGIN
        UPDATE dataset_summary_stats
        SET total_annotations = total_annotations + NEW.count,
            last_updated_at = datetime('now')
        WHERE id = 1 AND EXISTS (SELECT 1 FROM media WHERE id = NEW.media_id AND is_deleted = 0);
    END;
    CREATE TRIGGER IF NOT EXISTS trg_summary_after_count_delete
    AFTER DELETE ON media_class_counts
    BEGIN
        UPDATE dataset_summary_stats
        SET total_annotations = total_annotations - OLD.count,
            last_updated_at = datetime('now')
        WHERE id = 1 AND EXISTS (SELECT 1 FROM media WHERE id = OLD.media_id AND is_deleted = 0);
    END;
    CREATE TRIGGER IF NOT EXISTS trg_summary_after_count_update
    AFTER UPDATE ON media_class_counts
    BEGIN
        UPDATE dataset_summary_stats
        SET total_annotations = total_annotations
            - CASE WHEN EXISTS (SELECT 1 FROM media WHERE id = OLD.media_id AND is_deleted = 0) THEN OLD.count ELSE 0 END
            + CASE WHEN EXISTS (SELECT 1 FROM media WHERE id = NEW.media_id AND is_deleted = 0) THEN NEW.count ELSE 0 END,
            last_updated_at = datetime('now')
        WHERE id = 1;
    END;
"""
    )


SCHEMA += _summary_trigger_sql()
