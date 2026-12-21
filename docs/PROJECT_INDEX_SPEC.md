# Project Index Specification

`project_index.sqlite` is a local, rebuildable index over the project's media and annotations. Its tables are archived as CSV files into `metadata/` and can be rebuilt with `ProjectIndex.rehydrate`. When Oxen tracking is enabled, `metadata/` is versioned with the dataset; otherwise, the archive remains local. Annotation content lives in JSONL files under `annotations/`; the index holds queryable summaries.

SQLite also holds authoritative project metadata, including class definitions
and workflow state, which JSONL alone cannot reconstruct. CSVs primarily make
an Oxen revision's index reconstructible. Outside tracking they are a local
metadata recovery convenience, not a whole-project backup.

Schema: [schema.py](../src/visverity/projects/schema.py). Access layer:
[project_index.py](../src/visverity/projects/project_index.py).

## Agreed lifecycle policy

The [project persistence policy](CHECKPOINT_RECOVERY_DESIGN.md) governs
lifecycle behavior:

- Annotation and SQLite-only metadata changes must be committed or discarded
  before Oxen checkout. Commits include the corresponding CSVs/manifest and
  project files; there is no automatic commit or mandatory new commit for an
  already clean revision.
- Read-only views never export CSVs, even when their local index was
  rebuilt/migrated or the view is closing.
- Flush and save active edits on orderly close/switch/exit; do not export CSVs
  solely for those lifecycle events. CSVs may be stale between exports.
- No periodic whole-project/JSONL snapshots or automatic backup service.
  Recovery from older CSVs plus current JSONL can lose newer metadata or fail
  on unresolved references; do not promise a universally recoverable checkpoint.

The schema and archive mechanisms below describe the current implementation.

## Classes and annotation counts

Classes are shared across annotation representations. `media_class_counts`
records counts by media, annotation type, and class ID; classless captions use
type `caption` and class ID `-1`. Per-media totals and annotation presence are
derived from these rows. Counts represent annotation records, not distinct
physical objects.

COCO imports stage counts for newly imported media in a temporary SQLite table
within the import transaction. When SQLite supports connection-level trigger
control, the count insert briefly disables triggers, then restores them and
updates the summary, archive dirty marker, and affected search entries before
commit. Foreign keys remain enabled. Other writes retain normal triggers; if
trigger control is unavailable, the import uses those triggers for count rows.

Tasks may use overlapping representations, so task-specific totals cannot be
added together to calculate the overall annotation total.

Archiving a class preserves its ID, metadata, annotations, and counts without
rewriting JSONL. Archived classes are hidden from new assignments but can be
shown and restored in the Classes dock. Archive and restore are undoable;
archived names remain reserved. `ProjectState` retains all classes, including
archived ones, and `Project.load_classes()` reads a fresh SQLite snapshot.

Older indexes require a JSONL scan to derive representation counts. See
[Project migrations](PROJECT_MIGRATIONS.md) for historical reconstruction,
missing-class handling, and upgrade behavior.

## Versioning

Project format 3 uses index schema 3 and annotation JSONL format 1. SQLite
`PRAGMA user_version` identifies the index schema; validated legacy indexes
upgrade transactionally. Unsupported versions or structures are rejected
before writes. Existing editable indexes must also be compatible with the
project format according to the registered component mapping. Older projects
require upgrade consent before editing.

Frozen definitions and ordered migrations live in `projects/versions/` and
`projects/migrations/`; see [Project migrations](PROJECT_MIGRATIONS.md).
New indexes start at the current schema. Existing indexes and restored
historical CSVs migrate stepwise before current-schema initialization.

### Archive freshness tracking

Schema 2 adds local `archive_dirty_tables` markers, maintained transactionally
by insert/update/delete triggers and excluded from CSV/Oxen tracking. All tables
start dirty after creation, upgrade, rebuild, or tracking repair. Canonical
exports reuse validated clean CSVs and clear markers only after publication;
custom exports always take a full snapshot and never clear canonical markers.

Routine schema validation reads SQLite metadata, not table rows. Routine archive
checks cover versions, inventory, file sizes, and CSV headers. Exports hash newly
written CSVs once and retain existing checksums for clean tables. Recovery and
upgrades verify full checksums; rebuilds also validate imported data integrity.
Same-size content corruption is detected by full checks, not routine validation.
Changed exports still copy clean CSVs into temporary recovery workspaces.

## Relationships

```mermaid
erDiagram
    annotation_runs ||--o{ media : "current_run_id / deleted_in_run_id"
    media ||--o{ media_tags : has
    tags ||--o{ media_tags : labels
    media ||--o{ media_class_counts : counts
    classes ||--o{ media_class_counts : counts
    media ||--o{ dataset_splits : assigned
    users ||--o{ dataset_traceability_logs : "user_id"
    media ||--o| media_fts : "media_id (active media search)"
```

`dataset_summary_stats` is a standalone single-row table maintained by triggers
on `media` and `media_class_counts`.

## Tables

| Table | Purpose | Key columns | Relations |
|---|---|---|---|
| `media` | One row per media item, including path, dimensions and workflow status. Deletes are soft (`is_deleted`). Annotation totals are calculated from count rows. | `id`, `rel_path` (unique), `media_type` (image/video), `width`, `height`, `annotation_status`, `annotator_id`, `extra_metadata`, `jsondata` | `current_run_id` and `deleted_in_run_id` reference `annotation_runs` (SET NULL) |
| `classes` | Shared annotation class definitions (id, name, color, order, archived state). | `id`, `name` (unique), `color`, `sort_order`, `is_archived` | Referenced by `media_class_counts` |
| `media_class_counts` | Counts annotation records by representation and shared class. Captions use class ID `-1`. | `(media_id, annotation_type, class_id)`, `count` | `media` (CASCADE) and classes for non-caption rows (RESTRICT) |
| `tags` | Free-form tag vocabulary. | `id`, `name` (unique), `color` | Referenced by `media_tags` |
| `media_tags` | Many-to-many link between media and tags. | `(media_id, tag_id)` | `media` and `tags` (CASCADE) |
| `annotation_runs` | Named annotation sessions, optionally tied to an Oxen commit. At most one run is `active` (unique index). | `id`, `name`, `status` (active/completed), `oxen_commit_hash` | Referenced by `media` |
| `users` | Project users (annotators). | `id`, `user_id` (unique handle), `name`, `email` (optional), `is_active` | Referenced by `dataset_traceability_logs.user_id` (RESTRICT) |
| `dataset_traceability_logs` | Append-only audit log. Each entry stores the user, optional previous and current Oxen commit hashes, a summary payload, and a SHA-256 `entry_hash` chained to the previous entry. | `id`, `user_id`, `oxen_commit_hash`, `prev_oxen_commit_hash`, `timestamp`, `summary`, `previous_entry_hash`, `entry_hash` (unique) | `users` |
| `dataset_splits` | Train/val/test split membership for media. The schema allows one row per split for each media item. | `(media_id, split)` | `media` (CASCADE) |
| `dataset_summary_stats` | Single row of dataset totals and per-status counts, read in constant time. Maintained by triggers and not archived. | `id` (always 1), `total_media`, `total_active_media`, `total_annotations`, `*_count` per status | Derived from `media` and `media_class_counts` |

Imported samples have an import ID and logical path; logical paths may repeat.
The media ID identifies each sample, including repeated paths in one import.
New storage paths incorporate both identities, while existing paths remain
unchanged. Machine-local source mappings also retain copied-import provenance
and legacy relink prefixes; they are not archived with the project.
| `media_fts` | Contentless FTS5 trigram search table over path, filename, tags and classes. Only active media have search rows; it is kept in sync by triggers and is not archived. | `media_id`, `rel_path`, `filename`, `tags_concat`, `classes_concat` | `media` via triggers |
| `archive_dirty_tables` | Local-only archive freshness markers; not archived. | `table_name` (primary key) | Maintained by triggers on archived tables |

## Media filter indexes

The schema retains the existing indexes and adds these filter access paths:

| Index | Table and columns | Purpose |
|---|---|---|
| `idx_class_counts_class_media` | `media_class_counts(class_reference_id, media_id, annotation_type, count)` | Class/media existence checks, optionally constrained by annotation type. |
| `idx_media_deleted_id` | `media(is_deleted, id)` | Active or deleted media in ID order. |
| `idx_media_tags_tag_media` | `media_tags(tag_id, media_id)` | Tag-driven media lookups. |
| `idx_splits_split_media` | `dataset_splits(split, media_id)` | Covering split-driven media lookups. |

`ProjectIndex.initialize()` creates these with `CREATE INDEX IF NOT EXISTS`.

## Allowed values

- `media_type`: `image`, `video`
- `annotation_status`: `unstarted`, `in_progress`, `done`, `skipped`, `review`
- `annotation_runs.status`: `active`, `completed`
- `dataset_splits.split`: `train`, `val`, `test`
- `media_class_counts.annotation_type`: `bbox`, `mask`, `polygon`, `keypoints`,
  `caption`, `image_class`

## Triggers

- Insert, update and hard delete on `media` keep `media_fts` current. Soft-deleted media are removed from search.
- Media insert, status/deletion updates and hard deletion adjust the summary.
  Count-row insert, update and delete adjust its total annotations.
- Insert or delete on `media_tags` touches `media.updated_at`, which fires the update trigger and refreshes `tags_concat`.
- Renaming a tag refreshes FTS rows for its active media. Tag assignment edits
  are transactional and retain unrelated memberships. Deleting a tag cascades
  its memberships; undo restores both its ID and all memberships, including
  those on deleted media. Tag content stays in these index tables and metadata
  archives, not annotation JSONL.
  Creation, its optional color choice, and assignment are separate undo steps;
  replaying creation restores the same tag ID. Definitions are validated before
  pushing an edit, so invalid names or colors leave undo/redo history intact.
  Assignment notifications carry the saved media/tag IDs separately from
  definition changes, so checkbox edits and their undo/redo do not reload the
  tag catalog or filter choices. Only tag-dependent media views need requerying.
- Insert, update or delete on `media_class_counts`, and class-name updates,
  refresh `classes_concat` through media update triggers. Archive changes
  refresh affected FTS rows directly without changing media records.
  Archived class names are excluded; paths and tags can still match
  independently. Older local FTS indexes are rebuilt from index tables when
  upgraded, without scanning annotation JSONL.

## Summary stats

`ProjectIndex.initialize` ensures the singleton row and summary triggers exist, and recomputes the summary when the row is missing or any summary trigger had to be created. `summary_stats()` reads the row and `total_media()` uses it. `total_active_media`, `total_annotations` and per-status counts exclude soft-deleted media; `total_media` counts every row.

## Archive and rehydrate

- Archives contain all `TABLE_NAMES` as pipe-separated CSVs, including header-only empty tables. `manifest.jsonl` is one newline-terminated JSON object containing project/index versions and each CSV's byte size and SHA-256 digest.
- Export blocks SQLite writers through publication. Stable paths are replaced with a rollback journal under ignored `.visverity-recovery/`. Interrupted publication restores the previous archive, never resumes it; missing rollback data stops recovery. Without a previous complete archive, retain the live index and require a fresh export.
- Restore requires every CSV and a manifest for formats 2 and later. Recognized format-1 archives need no manifest. Project recovery requires consent, reconciles counts from JSONL, and validates foreign keys, SQLite and search integrity before replacing the index. Missing per-image JSONL counts as empty; invalid or unreadable JSONL, unmatched annotation files, or unknown class references stop current-schema recovery. Media are matched by JSONL path because embedded image IDs may belong to a source dataset. Workflow metadata and JSONL are preserved.
- Historical reconstruction uses `Project.rehydrate_project_index(historical=True)`
  / `ProjectIndex.rehydrate(..., historical=True)`. It validates checked-out CSVs
  without applying pending archive rollback or rewriting tracked files.
  Current-schema archives retain their representation counts without scanning
  JSONL. Older archives require a JSONL scan to rebuild representation counts;
  missing per-image JSONL counts as empty, while invalid or unreadable
  annotations stop reconstruction.
  The manifest's project version must match the descriptor; only format 1 permits
  manifest-free archives. The saved index schema migrates locally before
  validated replacement. Detached project opening uses this through
  `Project.open(historical=True)` in a cancelable progress worker; callers must
  protect unexported metadata and close index readers first.
- Healthy indexes remain usable with incomplete archives. Temporary copies are deleted after success. Concurrent external readers or commits during publication are unsupported.
- Restoring a validated current-schema archive from the project's canonical
  metadata directory clears rebuild-only dirty markers before JSONL
  reconciliation. Actual count repairs remain dirty, as do legacy-schema
  restores and restores from alternate metadata directories.
