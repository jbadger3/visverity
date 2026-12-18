# VisVerity Project Specification

## Agreed persistence policy

The [project persistence policy](CHECKPOINT_RECOVERY_DESIGN.md) separates
ordinary saves, reconstructible Oxen revisions, and user-managed backups:

- Editable projects finish and save active edits on orderly project
  close/switch or application exit, without exporting metadata solely for
  that event. Failed annotation saves require a Retry or Close Project decision.
- Non-Oxen users manage backups; no automatic annotation snapshots, periodic
  full-project checkpoints, or backup retention service are required.
- Before Oxen checkout, resolve working changes with Save and commit, Discard,
  or Cancel. Include SQLite-only metadata changes; successful export alone does
  not establish a matching committed revision. Clean projects need no new commit.
- Read-only historical views never export their locally migrated index or
  rewrite tracked files on close/checkout.
- Check Oxen's actual checkout state on every project open and revision change
  before enabling editing. Named branches remain eligible for editing regardless
  of age, subject to format compatibility and successful preparation. Explicit
  commit-ID checkouts are read-only snapshots, even when a branch points to the
  same commit.

The Oxen status snapshot explicitly reports detached checkout state, including
after reopening the repository and without requesting history. Missing or
non-boolean checkout state in a worker snapshot is rejected, not assumed editable.
`Project.rehydrate_project_index(historical=True)` reconstructs the local SQLite
index from supported saved project formats 1, 2, and 3, using historical CSV schemas
and local index migrations. It validates CSV checksums and database integrity
without upgrading/exporting tracked files or applying pending archive rollback.
Current-schema archives preserve their counts without scanning JSONL; older
archives require a read-only JSONL scan to derive counts by representation.
Manifest project versions must match the descriptor; formats 2 and later require
a manifest.
`Project.open(..., historical=True)` rebuilds that local index and returns a
read-only project. Both storage operations replace the local index, so callers
must resolve unexported working metadata and close readers first. Revision
switching uses historical rehydration; opening an already-detached project uses
the historical opener in a cancelable progress worker.

`Project` now carries a runtime access mode (editable, historical read-only,
or blocked with an explicit reason). The workspace annotation writer, direct
annotation/class saves, media deletion, media-delete undo, raw/COCO import
entry points, Oxen discard jobs, index export, `.oxenignore` updates, and normal
index rehydration consult this shared state. Import workers
use the active project object and check again when starting; stale workers cannot
be scheduled for a different project. Discard jobs check before requesting any
Oxen file changes. Historical index reconstruction remains permitted.
COCO export reads from the active project rather than reopening it, defaults to
the user's home directory, and must write outside the project directory. To
avoid changing project files through hard links, exports also refuse to overwrite
files with multiple hard links.
The main window shows a persistent amber banner above the annotation workspace,
distinguishing read-only history from editing blocked by an error. It remains
visible when docks or the status bar are hidden. For individual commit checkouts,
it says: "🔒 Read-only: You're viewing an individual commit. Switch to a branch to
resume editing at its latest commit." When an older-format project's update is
declined, it says: "🔒 Read-only: This project uses an older format. Update it to
enable editing." and shows an "Update Project…" button that asks for consent,
updates, and reopens the project editable. The consent dialog says: "VisVerity
needs to update this project to enable editing. Older versions of VisVerity won't
be able to open it afterward. Update now?" The window disables annotation
editing tools, annotation class changes, SAM acceptance, and undo/redo when the
active project is non-editable. Import is disabled and media deletion is rejected
before an undo command is created. Class creation, removal, renaming, recoloring,
and palette remapping are also disabled; class selection and visibility remain
available. Class changes are persisted before application state is updated;
failed name or color saves restore the table. A failed class undo command
clears the undo history and reports the failure, since Qt has advanced the
stack. Pan/zoom, select mode, annotation-table inspection, and export remain
available. In select mode, overlays can be selected but bounding boxes cannot be
moved or resized and polygon vertices cannot be dragged.
Revision transitions update the active project's access mode and refresh these
controls after resolving pending edits.
`Project.get_index()` skips archive recovery in non-editable modes and rejects
indexes that still require migration or annotation reconciliation. Historical
access accepts supported older project formats but requires a prepared local
index. Callers must rebuild or verify that index for the selected revision;
access alone does not establish its provenance. Pending project-upgrade files
are left untouched.
Declining an upgrade opens the project in `UPGRADE_REQUIRED` access: the
existing local index is kept, or a missing one is rebuilt from metadata CSVs
using the historical reader. A missing index with a pending upgrade is not
rebuilt, since the upgrade workspace may hold the only copy of index-only
changes. Switching revisions from this mode is refused while the local index
has unexported changes.

When opening an Oxen-tracked project, the controller checks its checkout state
before prompting for upgrades or recovery and before preparing project files.
Already-detached checkouts open read-only with the amber banner, without
upgrade/recovery prompts or requiring an Oxen commit identity. Their local index
is rebuilt from the selected revision's CSVs, even if an index already exists;
tracked files stay unchanged. Invalid archives or checkout
inspection failures prevent opening. A separate, short-lived Oxen worker
inspects other repositories without replacing the active repository, and exits
before project preparation. Non-Oxen project opening remains unchanged.

Before switching revisions, the app exports editable index-only changes and
requires unresolved changes to be committed or explicitly discarded. Discard
includes untracked repository files after a critical confirmation whose default
is Cancel. Historical views are never exported before checkout. The app verifies
the actual checkout state and rebuilds accordingly; uncertain failures keep
editing blocked. A new branch from history uses the same transition and upgrade
checks. Oxen may omit an absent tracked project directory during checkout; the
checkout completion restores it from the selected revision without overwriting
an existing directory.

History graph navigation uses named checkout when the selected commit is a branch
tip. If several branches share that tip, the user chooses which branch to switch
to; canceling leaves the checkout unchanged. Other commits use detached checkout.
This also permits attaching to a named branch at an already selected commit.
Opening an existing commit-ID checkout does not automatically attach it to a branch.

The structure and version descriptions below document the current baseline.

## Folder structure

 - .visverity

  Hidden JSON project descriptor that identifies a folder as a VisVerity project and records its format version.

 - annotations/

 Contains one JSON Lines (`.jsonl`) file per media item. Imported annotations
 mirror their logical image paths under `annotations/imports/<import-id>/` for
 copied images or `annotations/linked/<import-id>/` for linked images. Separate
 imports have separate namespaces, and a COCO import rejects repeated image
 paths within the same dataset.

 - media/

 The root folder for project-owned media. Copied images are stored under
 `media/imports/<import-id>/` using their logical image paths; linked images
 remain outside the project.

 Linked imports use a machine-local mapping from import ID to source root.
 Right-click a linked image in the media list and choose **Relink image
 source…** to select a replacement for the selected image folder. The folder
 may be renamed, but paths inside it must match. The selected image must exist
 there; other images in the import may still be
 missing. Matching paths do not verify image identity. Relinking affects only
 the local mapping, leaves annotations and source files unchanged, and clears
 undo/redo history when the mapping changes. Linked images and their local
 roots are not included in Oxen history; copy the images into the project if
 they need to be project-owned.
 Unmapped linked images and encountered image-load failures are marked in the
 media browser. Selecting an unavailable image shows a placeholder; linked
 images include relinking guidance. These availability indicators are local
 runtime state, not tracked project metadata, and are refreshed on a successful
 image load or when a source mapping changes.

 Raw and COCO imports optionally assign every imported image to the selected
 train, test, or validation split; None leaves images unassigned. Select the
 folder containing the images; nested folders are preserved. The chosen split
 supplies the logical path prefix
 (`train`, `test`, or `val`), independently of the source folder name. With
 None, the selected folder name supplies the prefix. COCO import selects one
 JSON file and one source folder. JSON paths can also use the selected folder's
 name as an anchor. Ambiguous matches abort the import. If an active sample
 already references a source file, or the same source occurs twice in the COCO
 file, the user can cancel or import separate samples. Source provenance for
 new copied imports is stored locally; older copied imports may not be
 recognized as duplicates. The media browser disambiguates repeated filenames
 using import and sample identities.
 Imports buffer each image's JSONL and write it with bounded background
 workers; copied imports also use background copy workers. There is no byte
 limit on buffered annotations. Index changes are committed only after all
 writes finish; on cancellation or failure, running writes finish before
 import-owned files are removed.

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
independently of the application release. Project format 3 uses index schema 3
and annotation JSONL format 1. Formats 1 and 2 require an upgrade before editable
use; supported historical commits can be viewed without upgrading them. Upgrades
retain temporary recovery copies until completion; Oxen users are reminded to
commit afterward.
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

Spatial object annotations can optionally store an `instance_id` shared by
representations of an object within one image and a `track_id` for tracking
across video frames. Both identifiers are integers or non-empty strings and are
omitted when unset. Older application builds reject these new fields; the
project format version does not currently signal their presence. These fields
do not establish video tracking behavior. COCO import splits an object with
both segmentation and keypoints into separate annotations sharing an
image-scoped `instance_id`; its bounding box remains geometry on both. COCO
export does not preserve these identifiers or recombine linked representations.

