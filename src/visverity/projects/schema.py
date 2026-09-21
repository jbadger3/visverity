"""
The current schema for all the tables used by the ProjectIndex.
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
        "dataset_summary_stats"
    ]
)


SCHEMA="""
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
        media_type TEXT NOT NULL DEFAULT 'image' CHECK(media_type IN ('image', 'video')),
        width INTEGER, height INTEGER, checksum TEXT, extra_metadata JSONB, jsondata JSONB,
        annotation_status TEXT NOT NULL DEFAULT 'unstarted' CHECK(annotation_status IN ('unstarted', 'in_progress', 'done', 'skipped', 'review')),
        current_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
        annotator_id TEXT NOT NULL DEFAULT 'local_user', object_count INTEGER NOT NULL DEFAULT 0,
        has_annotations INTEGER GENERATED ALWAYS AS (object_count > 0) STORED,
        is_deleted INTEGER NOT NULL DEFAULT 0 CHECK(is_deleted IN (0, 1)), deleted_at TEXT,
        deleted_in_run_id INTEGER REFERENCES annotation_runs(id) ON DELETE SET NULL,
        deleted_commit_hash TEXT, deletion_reason TEXT, updated_at TEXT NOT NULL DEFAULT ''
    );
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
        jsondata JSONB
    );

    CREATE TABLE IF NOT EXISTS media_class_counts (
        media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
        class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
        count INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(media_id, class_id)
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
        content=''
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
        INSERT INTO media_fts(rowid, media_id, rel_path, filename, tags_concat)
        VALUES (
            NEW.id,
            NEW.id,
            NEW.rel_path,
            replace(NEW.rel_path, rtrim(NEW.rel_path, replace(NEW.rel_path, '/', '')), ''),
            (
                SELECT COALESCE(GROUP_CONCAT(t.name, ' '), '')
                FROM media_tags mt
                JOIN tags t ON mt.tag_id = t.id
                WHERE mt.media_id = NEW.id
            )
        );
    END;

    -- B. UPDATE ON MEDIA (Handles path changes, soft-deletes, and un-deletes)
    CREATE TRIGGER IF NOT EXISTS trg_media_fts_after_update
    AFTER UPDATE ON media
    FOR EACH ROW
    BEGIN
        -- Step 1: Always remove existing entry from FTS index
        INSERT INTO media_fts(media_fts, rowid, media_id, rel_path, filename, tags_concat)
        SELECT 'delete', OLD.id, OLD.id, OLD.rel_path,
            replace(OLD.rel_path, rtrim(OLD.rel_path, replace(OLD.rel_path, '/', '')), ''),
            COALESCE((SELECT GROUP_CONCAT(t.name, ' ') FROM media_tags mt JOIN tags t ON mt.tag_id = t.id WHERE mt.media_id = OLD.id), '')
        WHERE OLD.is_deleted = 0;

        -- Step 2: Re-insert ONLY if the media item is NOT soft-deleted
        INSERT INTO media_fts(rowid, media_id, rel_path, filename, tags_concat)
        SELECT 
            NEW.id,
            NEW.id,
            NEW.rel_path,
            replace(NEW.rel_path, rtrim(NEW.rel_path, replace(NEW.rel_path, '/', '')), ''),
            COALESCE(GROUP_CONCAT(t.name, ' '), '')
        FROM media m
        LEFT JOIN media_tags mt ON m.id = mt.media_id
        LEFT JOIN tags t ON mt.tag_id = t.id
        WHERE m.id = NEW.id AND NEW.is_deleted = 0
        GROUP BY m.id;
    END;

    -- C. HARD DELETE ON MEDIA (Safeguard if record is purged from DB)
    CREATE TRIGGER IF NOT EXISTS trg_media_fts_after_hard_delete
    AFTER DELETE ON media
    FOR EACH ROW
    BEGIN
        INSERT INTO media_fts(media_fts, rowid, media_id, rel_path, filename, tags_concat)
        SELECT 'delete', OLD.id, OLD.id, OLD.rel_path,
            replace(OLD.rel_path, rtrim(OLD.rel_path, replace(OLD.rel_path, '/', '')), ''), ''
        WHERE OLD.is_deleted = 0;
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

    -- ============================================================================
    -- INDEXES
    -- ============================================================================

    CREATE INDEX IF NOT EXISTS idx_users_user_id ON users(user_id);
    CREATE INDEX IF NOT EXISTS idx_traceability_user ON dataset_traceability_logs(user_id);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_active_run ON annotation_runs(status) WHERE status = 'active';
    CREATE INDEX IF NOT EXISTS idx_media_status ON media(annotation_status, current_run_id);
    CREATE INDEX IF NOT EXISTS idx_media_has_annotations ON media(has_annotations);
    CREATE INDEX IF NOT EXISTS idx_media_active_grid ON media(is_deleted, annotation_status);
    CREATE INDEX IF NOT EXISTS idx_class_counts_lookup ON media_class_counts(class_id, count);
    CREATE INDEX IF NOT EXISTS idx_splits_split ON dataset_splits(split);
"""