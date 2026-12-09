# VisVerity Project Specification

## Agreed persistence policy

The [project persistence policy](CHECKPOINT_RECOVERY_DESIGN.md) separates
ordinary saves, reconstructible Oxen revisions, and user-managed backups. Its
orderly-close exports and revised checkout/error handling are design requirements,
not claims that all behavior is implemented:

- Editable projects flush pending saves and export metadata on orderly project
  close/switch or application exit. Export failures are surfaced with explicit
  retry/cancel/close-without-export choices; pending-save failures are not
  permission to discard unsaved work.
- Non-Oxen users manage backups; no automatic annotation snapshots, periodic
  full-project checkpoints, or backup retention service are required.
- Before Oxen checkout, resolve working changes with Save and commit, Discard,
  or Cancel. Include SQLite-only metadata changes; successful export alone does
  not establish a matching committed revision. Clean projects need no new commit.
- Read-only historical views never export their locally migrated index or
  rewrite tracked files on close/checkout.

The structure and version descriptions below document the current baseline.

## Folder structure

 - .visverity

  Hidden JSON project descriptor that identifies a folder as a VisVerity project and records its format version.

 - annotations/

 Contains one json lines (.jsonl) file per media item (image, movie, etc.). The folder mirrors the subdirectory structure of `media/`, and each file is named `<media filename>.jsonl`.

 - media/

 The root folder for all images, movies, or other types of files to be annotated

 - metadata/

 CSV index-rehydration archive and `manifest.jsonl` containing versions and CSV checksums; see `PROJECT_INDEX_SPEC.md`. Changed tables are exported in the background before Oxen commits and checkout cleanliness checks. With tracking enabled, the archive is versioned with the dataset. These files are not a continuously synchronized database or a whole-project backup.

 - .oxen/
  Optional Oxen dataset versioning history. This directory is present only when Oxen tracking is enabled.

 - .oxenignore
  - Analogous to `.gitignore`, this file lists paths that Oxen should ignore when tracking is enabled.

 - .visverity-recovery/
  Temporary, Oxen-ignored export/rebuild/upgrade files. Removed after success; unresolved recovery copies are retained.
  

 - project_index.sqlite

  A local SQLite database containing project metadata and derived annotation/query information. It powers media retrieval, complex queries, and filters. It can be rebuilt from suitable metadata CSVs and JSONL, but JSONL alone cannot recreate class definitions and all other metadata. It is ignored by Oxen; when tracking is enabled, `metadata/` is versioned instead.

## Project identity

 - The project name is the project folder name. There is no separate name or description file.
 - The project index identifies users by the operating system login (`user_id`). When Oxen tracking is enabled, commits use the name and email configured in Oxen.

## Format versions

The `.visverity` JSON project descriptor records the project format version,
independently of the application release. Project format 2 uses index schema 2 and annotation
JSONL format 1. The current implementation requires upgrading format 1 projects
before opening them, including after historical Oxen checkout. The agreed policy
instead permits supported historical read-only access and requires consent only
before preparing old working files for editing. Upgrades retain temporary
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

