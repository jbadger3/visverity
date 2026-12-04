# Project Index Specification

`project_index.sqlite` is a local, rebuildable index over the project's media and annotations. Its tables are archived as CSV files into `metadata/` and can be rebuilt with `ProjectIndex.rehydrate`. When Oxen tracking is enabled, `metadata/` is versioned with the dataset; otherwise, the archive remains local. Annotation content lives in JSONL files under `annotations/`; the index holds queryable summaries.

Schema: [src/visverity/projects/schema.py](src/visverity/projects/schema.py). Access layer: [src/visverity/projects/project_index.py](src/visverity/projects/project_index.py).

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

- `archive` writes every table in `TABLE_NAMES` (all tables above except `media_fts` and `dataset_summary_stats`) to `metadata/<table>.csv`, `|` separated. Empty tables are written as header-only CSVs.
- `rehydrate` builds a replacement database in a temporary sibling directory, recreates the schema, bulk-loads available CSVs (skipping generated columns such as `media.has_annotations` and columns no longer in the schema), then rebuilds `media_fts` and the summary stats. Before replacing the existing index, it validates foreign keys, SQLite integrity and FTS integrity. A failed rebuild leaves the existing index in place.
