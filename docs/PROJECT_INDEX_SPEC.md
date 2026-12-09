# Project Index Specification

`project_index.sqlite` is a local, rebuildable index over the project's media and annotations. Its tables are archived as CSV files into `metadata/` and can be rebuilt with `ProjectIndex.rehydrate`. When Oxen tracking is enabled, `metadata/` is versioned with the dataset; otherwise, the archive remains local. Annotation content lives in JSONL files under `annotations/`; the index holds queryable summaries.

Schema: [src/visverity/projects/schema.py](src/visverity/projects/schema.py). Access layer: [src/visverity/projects/project_index.py](src/visverity/projects/project_index.py).

## Versioning

Project format 3 uses index schema 3 and annotation JSONL format 1. SQLite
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
| `pending_annotation_reconciliation` | Persistent local pending-media markers, introduced in schema 3; not archived and therefore empty after an archive rebuild. | `media_id` (primary key), `restore_sha256` (nullable) | `media` (CASCADE) |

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
- Restore requires every CSV and a manifest for format 2 and later. Recognized legacy archives need no manifest. Project recovery requires consent, reconciles counts from JSONL, and validates foreign keys, SQLite and search integrity before replacing the index. Missing required JSONL, unmatched media files, or unknown class references stop recovery; unannotated or deleted media may lack JSONL. Media are matched by JSONL path because embedded image IDs may belong to a source dataset. Workflow metadata and JSONL are preserved.
- An image deletion records a local `delete-image` intent before removing an existing JSONL. Recovery abandons the deletion if the file remains readable, or finishes the tombstone if the file is absent; unreadable or malformed files retain the intent.
- Healthy indexes remain usable with incomplete archives. Temporary copies are deleted after success. Concurrent external readers or commits during publication are unsupported.
- A local, non-archived pending row with `restore_sha256` records an undo restore of deleted media. On recovery, a missing or valid nonmatching JSONL leaves the tombstone and file unchanged and reconciles counts to the file (empty when absent); matching bytes are parsed and used to restore media and counts atomically. Malformed or unreadable files remain pending. A null digest denotes ordinary reconciliation, whose missing-required-active-file protection is unchanged.
- The reserved `restore_sha256` value `discard-deleted-absent` is a discard intent, not a hash. It is recorded only when a tracked JSONL deletion is being discarded for tombstoned media and the JSONL directory entry was absent at preflight. Recovery keeps the tombstone and atomically reconciles counts from the restored file, or to zero if it is still genuinely absent. A file that existed at preflight but later disappears remains unresolved. A media-only restore cannot revive an annotated tombstone without its JSONL. Unrecognized intent values, malformed files, inspection errors, and dangling symlinks remain pending.
- A discarded tombstoned media deletion uses `discard-deleted-media`, or `discard-deleted-media-and-annotation-absent` when both files were absent at preflight and the batch also restores the JSONL. These are intents, not hashes. For the latter, recovery preserves the tombstone and atomically reconciles counts to zero when both files remain absent; when both are present and readable and the JSONL parses successfully, it atomically undeletes the media and reconciles counts. Ambiguous `discard-deleted-media` intents prompt during project opening: the user may restore from validated current files or keep the media deleted and reconcile counts from current JSONL (or zero when it is genuinely absent). Cancel leaves the intent pending and the project unopened. Missing or unreadable required files, malformed JSONL, and unknown class references preserve the pending marker and all source files so the user can repair them and retry. Neither a dangling file symlink nor a dangling ancestor symlink counts as genuine absence.
- Discarding uncommitted media records `discard-uncommitted-media` before Oxen changes files. If interrupted, recovery retains surviving media and reconciles readable annotations, or removes the JSONL and purges the index row when the media is genuinely absent. Directory changes are synced before clearing the marker; errors and missing required annotations retain it for repair.
