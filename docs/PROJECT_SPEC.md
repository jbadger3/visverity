# VisVerity Project Specification

## Folder structure

 - .visverity

  Hidden JSON project descriptor that identifies a folder as a VisVerity project and records its format version.

 - annotations/

 Contains one json lines (.jsonl) file per media item (image, movie, etc.). The folder mirrors the subdirectory structure of `media/`, and each file is named `<media filename>.jsonl`.

 - media/

 The root folder for all images, movies, or other types of files to be annotated

 - metadata/

 CSV recovery archive and `manifest.jsonl` containing versions and CSV checksums; see `PROJECT_INDEX_SPEC.md`. Changed tables are exported in the background before Oxen commits and checkout cleanliness checks. With tracking enabled, the archive is versioned with the dataset.

 - .oxen/
  Optional Oxen dataset versioning history. This directory is present only when Oxen tracking is enabled.

 - .oxenignore
  - Analogous to `.gitignore`, this file lists paths that Oxen should ignore when tracking is enabled.

 - .visverity-recovery/
  Temporary, Oxen-ignored export/rebuild/upgrade files. Removed after success; unresolved recovery copies are retained.

 - .visverity-annotation.lock
  An Oxen-ignored lock file used to serialize annotation operations across app processes.

 - project_index.sqlite

  A local, rebuildable SQLite database that powers retrieval of media files, complex queries, and filters for viewing the data. It is ignored by Oxen; when tracking is enabled, `metadata/` is versioned instead.

## Project identity

 - The project name is the project folder name. There is no separate name or description file.
 - The project index identifies users by the operating system login (`user_id`). When Oxen tracking is enabled, commits use the name and email configured in Oxen.

## Format versions

The `.visverity` JSON project descriptor records the project format version,
independently of the application release. Project format 3 uses index schema 3
and annotation JSONL format 1. Older projects require an explicitly accepted
upgrade before editing, including after historical Oxen checkout. Upgrades retain temporary
recovery copies until completion; Oxen users are reminded to commit afterward.
The component mapping is defined in
[`format_versions.py`](../src/visverity/projects/format_versions.py). Newer
unsupported project versions are rejected; use a compatible VisVerity version
to open them.

Upgrades run consecutive project migrations, checkpointing each completed step.
An interrupted upgrade reuses its original recovery copies and resumes from
the journal. See [Project migrations](PROJECT_MIGRATIONS.md).

Index schema versions are stored separately in SQLite because the index can be
at a different stage from the project or an archived snapshot. See
[`PROJECT_INDEX_SPEC.md`](PROJECT_INDEX_SPEC.md) for legacy index detection.
The archive manifest identifies its snapshot's versions. Annotation JSONL has no
per-file version marker.
