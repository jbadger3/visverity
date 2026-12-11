# Project Index Specification

`project_index.sqlite` is a local, rebuildable index over the project's media and annotations. Its tables are archived as CSV files into `metadata/` and can be rebuilt with `ProjectIndex.rehydrate`. When Oxen tracking is enabled, `metadata/` is versioned with the dataset; otherwise, the archive remains local. Annotation content lives in JSONL files under `annotations/`; the index holds queryable summaries.

SQLite also holds authoritative project metadata, including class definitions
and workflow state; The media JSONL annotation files alone cannot reconstruct that information. CSVs
primarily make an Oxen revision's index reconstructible. Outside tracking they
are a local metadata recovery convenience, not a whole-project backup.

Schema: [src/visverity/projects/schema.py](src/visverity/projects/schema.py). Access layer: [src/visverity/projects/project_index.py](src/visverity/projects/project_index.py).

## Agreed lifecycle policy

The [project persistence policy](CHECKPOINT_RECOVERY_DESIGN.md) governs
lifecycle behavior:

- Annotation and SQLite-only metadata changes must be committed or discarded
  before Oxen checkout. Commits include the corresponding CSVs/manifest and
  project files; there is no automatic commit or mandatory new commit for an
  already clean revision.
- Read-only views never export CSVs, even when their local index was
  rebuilt/migrated or the view is closing.
- Still to implement (#51): export metadata after flushing active edits on
  orderly close/switch/exit of an editable project; surface export failures
  explicitly and retain a usable live database. Reuse an already validated
  clean archive where possible.
- No periodic whole-project/JSONL snapshots or automatic backup service.
  Recovery from older CSVs plus current JSONL can lose newer metadata or fail
  on unresolved references; do not promise a universally recoverable checkpoint.

The schema and archive mechanisms below describe the current implementation.

## Versioning

Project format 2 uses index schema 2 and annotation JSONL format 1. SQLite
`PRAGMA user_version` identifies the index schema; validated legacy indexes
upgrade transactionally. Unsupported versions or structures are rejected
before writes. Older projects require upgrade consent before editing.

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

`dataset_summary_stats` is a standalone single-row table maintained by triggers on `media`.

## Tables

| Table | Purpose | Key columns | Relations |
|---|---|---|---|
| `media` | One row per media item; the center of the index. Holds path, type, dimensions, annotation status and object count. Deletes are soft (`is_deleted`). | `id`, `rel_path` (unique), `media_type` (image/video), `width`, `height`, `annotation_status`, `object_count`, `has_annotations` (generated), `annotator_id`, `extra_metadata`, `jsondata` | `current_run_id` and `deleted_in_run_id` reference `annotation_runs` (SET NULL) |
| `classes` | Annotation class definitions (id, name, color, order). | `id`, `name` (unique), `color`, `sort_order` | Referenced by `media_class_counts` |
| `media_class_counts` | Per-media count of annotations for each class, for filtering by class. | `(media_id, class_id)`, `count` | `media` and `classes` (CASCADE) |
| `tags` | Free-form tag vocabulary. | `id`, `name` (unique), `color` | Referenced by `media_tags` |
| `media_tags` | Many-to-many link between media and tags. | `(media_id, tag_id)` | `media` and `tags` (CASCADE) |
| `annotation_runs` | Named annotation sessions, optionally tied to an Oxen commit. At most one run is `active` (unique index). | `id`, `name`, `status` (active/completed), `oxen_commit_hash` | Referenced by `media` |
| `users` | Project users (annotators). | `id`, `user_id` (unique handle), `name`, `email` (optional), `is_active` | Referenced by `dataset_traceability_logs.user_id` (RESTRICT) |
| `dataset_traceability_logs` | Append-only audit log. Each entry stores the user, optional previous and current Oxen commit hashes, a summary payload, and a SHA-256 `entry_hash` chained to the previous entry. | `id`, `user_id`, `oxen_commit_hash`, `prev_oxen_commit_hash`, `timestamp`, `summary`, `previous_entry_hash`, `entry_hash` (unique) | `users` |
| `dataset_splits` | Train/val/test split membership for media. The schema allows one row per split for each media item. | `(media_id, split)` | `media` (CASCADE) |
| `dataset_summary_stats` | Single row of dataset totals and per-status counts, read in constant time. Derived from `media` by triggers, so it is always current and is not archived. | `id` (always 1), `total_media`, `total_active_media`, `total_annotations`, `*_count` per status | None (derived from `media`) |
| `media_fts` | Contentless FTS5 trigram search table over path, filename, tags and classes. Only active media have search rows; it is kept in sync by triggers and is not archived. | `media_id`, `rel_path`, `filename`, `tags_concat`, `classes_concat` | `media` via triggers |
| `archive_dirty_tables` | Local-only archive freshness markers; not archived. | `table_name` (primary key) | Maintained by triggers on archived tables |

## Allowed values

- `media_type`: `image`, `video`
- `annotation_status`: `unstarted`, `in_progress`, `done`, `skipped`, `review`
- `annotation_runs.status`: `active`, `completed`
- `dataset_splits.split`: `train`, `val`, `test`

## Triggers

- Insert, update and hard delete on `media` keep `media_fts` current. Soft-deleted media are removed from search.
- Insert, update (of `is_deleted`, `annotation_status`, `object_count`) and delete on `media` adjust `dataset_summary_stats` by the difference, so each media write costs one single-row update.
- Insert or delete on `media_tags` touches `media.updated_at`, which fires the update trigger and refreshes `tags_concat`.
- Insert, update or delete on `media_class_counts`, and updates to a class name, refresh `classes_concat` through media update triggers.

## Summary stats

`ProjectIndex.initialize` ensures the singleton row and summary triggers exist, and recomputes the summary when the row is missing or any summary trigger had to be created. `summary_stats()` reads the row and `total_media()` uses it. `total_active_media`, `total_annotations` and per-status counts exclude soft-deleted media; `total_media` counts every row.

## Archive and rehydrate

- Archives contain all `TABLE_NAMES` as pipe-separated CSVs, including header-only empty tables. `manifest.jsonl` is one newline-terminated JSON object containing project/index versions and each CSV's byte size and SHA-256 digest.
- Export blocks SQLite writers through publication. Stable paths are replaced with a rollback journal under ignored `.visverity-recovery/`. Interrupted publication restores the previous archive, never resumes it; missing rollback data stops recovery. Without a previous complete archive, retain the live index and require a fresh export.
- Restore requires every CSV and a manifest for format 2. Recognized legacy archives need no manifest. Project recovery requires consent, reconciles counts from JSONL, and validates foreign keys, SQLite and search integrity before replacing the index. Missing required JSONL, unmatched media files, or unknown class references stop recovery; unannotated or deleted media may lack JSONL. Media are matched by JSONL path because embedded image IDs may belong to a source dataset. Workflow metadata and JSONL are preserved.
- Historical reconstruction uses `Project.rehydrate_project_index(historical=True)`
  / `ProjectIndex.rehydrate(..., historical=True)`. It validates checked-out CSVs
  without applying pending archive rollback or rewriting tracked files.
  It preserves archived counts without reading or enumerating JSONL, even when
  an annotations directory is supplied; this is not an annotation integrity audit.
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
