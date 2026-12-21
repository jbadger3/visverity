# VisVerity Dataset Specification

This document covers dataset storage, access, and compatibility. Detailed
contracts live in the [persistence and recovery policy](CHECKPOINT_RECOVERY_DESIGN.md),
[migration policy](DATASET_MIGRATIONS.md), [index specification](DATASET_INDEX_SPEC.md),
and [import/export guide](IMPORT_EXPORT_SUPPORT.md).

## Folder structure

| Path | Purpose |
|---|---|
| `.visverity` | JSON descriptor identifying the dataset and its format version. |
| `annotations/` | One JSON Lines (`.jsonl`) file per media item. |
| `media/` | Dataset-owned images; linked images remain outside the dataset. |
| `dataset_index.sqlite` | Authoritative dataset metadata and derived counts/search data; ignored by Oxen. |
| `metadata/` | CSV index archive and `manifest.jsonl` with versions and checksums; versioned when Oxen is enabled. |
| `.oxen/` | Optional dataset version history. |
| `.oxenignore` | Paths excluded from Oxen tracking. |
| `.visverity-recovery/` | Oxen-ignored export/rebuild/upgrade files; unresolved recovery copies are retained until success. |

The dataset name is its folder name; there is no separate name/description file.
The index identifies users by OS login, while Oxen commits use the configured
Oxen name and email.

## Saving, versioning, and backups

- Finish and save active edits before orderly close, dataset switch, or exit.
  Failed annotation saves require **Retry** or **Close Dataset**.
- Closing does not export metadata or create an Oxen commit. CSVs can be stale
  and are not a complete backup. Users manage backups, including SQLite;
  automatic annotation snapshots or periodic dataset checkpoints are not provided.
- Before checkout, resolve repository and SQLite-only changes with **Save and
  commit**, **Discard**, or **Cancel**. Export alone does not establish a matching
  committed revision; clean datasets need no new commit.
- Discard includes untracked files and requires destructive confirmation
  defaulting to Cancel. Uncertain failures keep editing blocked.
- Historical views never export their local index or rewrite tracked files.

The index can be rebuilt from suitable CSVs and JSONL, but JSONL alone cannot
recover class definitions and all other metadata. See the
[recovery policy](CHECKPOINT_RECOVERY_DESIGN.md) for failure boundaries.

## Editing and historical access

- Check actual Oxen checkout state before dataset preparation, upgrade/recovery
  prompts, or enabling editing. Missing, invalid, or uncertain checkout state
  must not be assumed editable.
- Named branches may be edited regardless of age after compatibility checks and
  preparation. Explicit commit-ID checkouts are read-only, even if a branch
  points to the same commit; reopening does not automatically attach a branch.
- Already-detached datasets open read-only without upgrade/recovery prompts or
  requiring an Oxen commit identity. Rebuild their local index from the selected
  revision even if one exists. Invalid archives prevent opening.
- History navigation checks out a named branch at a branch tip, asking which
  branch when several share the tip. Cancel leaves checkout unchanged; other
  commits use detached checkout. Creating a branch from history uses the same
  transition and upgrade checks.
- Read-only viewing requires an index prepared for the selected revision.
  Resolve unexported working metadata and close readers before replacing it.
  Local reconstruction/migration is allowed, but tracked files and pending
  upgrade files remain untouched; normal index access must not perform recovery.
- All mutations respect the dataset's shared access state, including imports,
  deletion, class changes, undo/redo, and Oxen discard. Workers must use the active
  dataset and recheck editability when starting.

A persistent banner explains read-only or blocked access and offers an update
when appropriate. Viewing, selection, visibility controls, pan/zoom, and export
remain available, but selection cannot modify annotation geometry. Persist class
edits before updating UI state; failed saves restore the displayed values, and
failed class undo clears history and reports the error.

COCO export reads the active dataset, defaults to the home directory, and must
write outside the dataset. It refuses to overwrite multiply hard-linked files
to avoid modifying dataset data indirectly.

## Imported media and annotations

Each import has one isolated namespace and one source-root mapping:

- Copied images live under `media/imports/<import-id>/`, with annotations under
  `annotations/imports/<import-id>/`.
- Linked images stay at their source, with annotations under
  `annotations/linked/<import-id>/`.

Both layouts preserve nested logical paths. A selected split supplies the
`train`, `val`, or `test` prefix; without a split, the source folder name supplies
it and images remain unassigned. COCO imports select one JSON file and one image
folder; JSON paths may use that folder name as an anchor. Ambiguous matches or
repeated image paths/IDs within a COCO dataset abort the import.

Previously imported sources are not checked. Reimporting creates separate
samples without restoring or changing deleted samples. Copied-source provenance
is local; repeated filenames are distinguished by import/sample identity.

Imports buffer each image's JSONL without a byte cap and use bounded background
writes/copies. All writes finish before index commit; cancellation/failure waits
for running writes before removing import-owned files.

### Linked sources and relinking

Source-root mappings are machine-local, not part of Oxen history. To relocate
images, use **Relink image source** from an image's context menu. The replacement
folder may have a different name, but internal paths must match and the selected
image must exist. Other images may still be missing; matching paths do not prove
image identity.

Relinking changes only the local mapping, not annotations or source files, and
clears undo/redo when the mapping changes. Copy images into the dataset if they
need to be dataset-owned and tracked.

Unavailable images show local browser indicators and a placeholder with relinking
guidance where applicable. Availability is not tracked metadata; successful image
loads and mapping changes refresh it.

## Archived classes

Archiving preserves class identity, counts, and annotation files. Archived
annotations are hidden by default; **Show archived annotations** reveals them,
subject to existing canvas visibility settings. Restoring the class makes them
available normally. This display setting does not change export behavior.

## Format versions

- Dataset format versions are independent of application releases. The current
  baseline is dataset format **4**, index schema **3**, and annotation JSONL
  format **1**; see [`format_versions.py`](../src/visverity/dataset/format_versions.py).
- Former project formats 1–3 are unsupported, including their historical Oxen
  revisions. They are rejected without migration or index recovery. Keep a
  complete backup, including SQLite, and use an older compatible application
  if access to those projects is needed. Older applications reject format 4.
- The local index is named `dataset_index.sqlite`. If it is missing while a
  legacy `project_index.sqlite` exists, opening and recovery stop rather than
  treating that index as a new dataset or overwriting it.
- Recent datasets use the `recentDatasets` settings key; `recentProjects` is
  neither read nor deleted. Extensions use `get_dataset_root()`.
- Future supported-format upgrades checkpoint each migration step, retain recovery copies, and resume
  from their journal after interruption. Commit upgraded files when using Oxen.
  Do not rebuild a missing index during a pending upgrade: recovery files may
  hold the only index-only metadata. Do not switch revisions from upgrade-required
  access while the index has unexported changes.
- SQLite and archive manifests record their own versions. A manifest's
  `dataset_format_version` must match the descriptor; format 4 requires a manifest.
  Historical reconstruction validates checksums and index integrity without
  applying pending archive rollback. Current-schema archives supply counts
  without a JSONL scan.
- Annotation JSONL has no per-file version marker.

## Annotation identity

Spatial annotations may share an `instance_id` within an image or use a
`track_id` across video frames. Each is an integer or non-empty string, omitted
when unset; these fields do not implement video tracking. Older builds reject
them, and the dataset format version does not currently signal their presence.

COCO import splits combined segmentation/keypoints into separate annotations with
an image-scoped `instance_id`, retaining the box as geometry on both. COCO export
neither preserves these identifiers nor recombines linked representations.

