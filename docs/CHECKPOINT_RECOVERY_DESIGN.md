# Checkpoint-based project recovery

Status: agreed design direction, not implemented. This document proposes a
simpler integrity contract to replace the per-operation recovery approach in
PR #47. Existing implementation details remain documented in
[Project index](PROJECT_INDEX_SPEC.md) and
[Project migrations](PROJECT_MIGRATIONS.md).

## Goal and integrity contract

JSONL files are the ground truth for annotations. SQLite holds both derived
annotation data and project metadata. Exported index CSVs preserve the metadata
needed to recreate SQLite. Oxen provides versioned project snapshots when
tracking is enabled.

The application does not promise a single atomic transaction across annotation
files, SQLite, CSV archives, Oxen, UI state, and undo history.

Instead:

> Normal edits save annotations and update the index sequentially. If an
> interruption leaves project state uncertain, VisVerity stops editing and can
> restore the last complete checkpoint. Changes since that checkpoint may be
> lost.

The goal is a usable, consistent project after recovery, not preservation or
resumption of every interrupted operation.

## Normal editing

For an annotation edit:

1. Write the complete new JSONL to a sibling temporary file and safely replace
   the official annotation file.
2. Update derived SQLite data in an ordinary SQLite transaction.
3. If either step reports a failure, block further mutations and enter recovery.

Replacing the official file is sometimes called "publication." It does not mean
uploading or sharing the file. A failure after replacement does not mean that
the annotations remain unchanged.

Keep safe individual file writes and ordinary database transactions. Do not
attempt to roll back every possible combination of file and database changes.
CSV archives are checkpoint data, not a second database that must be updated
atomically with every annotation edit.

## Checkpoints

A complete checkpoint contains a matching set of:

- Annotation JSONL files.
- Exported index CSVs, including class definitions and project metadata.
- Project descriptor and schema/version information.
- Media files or references sufficient to restore the project.

Pause project mutations while establishing a consistent snapshot. Retain the
previous complete checkpoint until the new checkpoint is complete. A failed
checkpoint attempt must not replace the only usable recovery point.

For tracked projects, Oxen can provide versioned checkpoints. The checkpoint
workflow must establish consistency; an arbitrary partially staged commit must
not automatically be treated as a complete checkpoint.

Oxen remains optional. Before implementation, define the equivalent fallback
for untracked projects: a local complete checkpoint, or an explicitly weaker
recovery promise. CSV exports alone are not a complete project checkpoint.

## Rebuild versus restore

These are different operations:

| Operation | Inputs and outcome |
|---|---|
| Rebuild the current index | Uses current JSONL and available project metadata, attempting to preserve recent work. |
| Restore a checkpoint | Restores matching annotations and metadata from a complete saved state, then recreates SQLite. Later work may be lost. |

JSONL cannot reconstruct all index contents. Class definitions, workflow status,
and other metadata require the live database or an appropriate metadata backup.
For example, restoring old class CSVs while retaining newer JSONL may leave
annotations referring to classes that do not exist in those CSVs.

Checkpoint restoration is the guaranteed fallback. Preserving newer valid work
may be offered as a separate recovery attempt, but is not a correctness
requirement for every edit, import, deletion, or discard.

## Failure handling and recovery

On a detected synchronization failure:

1. Block further project mutations, including edits and undo/redo.
2. Explain the failure and that work since the last checkpoint may be lost.
3. Preserve the failed working state where practical; do not silently discard it.
4. Offer restoration of the last complete checkpoint with explicit consent.
5. Restore the matching project files and metadata, rebuild SQLite, and validate
   the recovered project before allowing edits.
6. Reopen with fresh UI state and empty undo history.

Do not continue editing from cached annotations after files may have changed.
Do not preserve undo history across an uncertain storage outcome by repairing
historical command snapshots.

Recovery itself may fail. Keep the source checkpoint unchanged, keep the project
blocked, and allow restoration to be retried rather than inferring how far the
original operation progressed. If no valid checkpoint is available, report that
limitation rather than claiming successful recovery.

## Detecting uncertainty

Reported write and synchronization errors trigger recovery immediately.
Unexpected termination needs a separate detection mechanism because no failure
handler runs afterward.

A small durable "session not cleanly closed" marker can trigger recovery checks
on the next open. An unclean session indicates possible inconsistency, not proof
that data was damaged. The exact marker and recovery-check behavior remain to be
specified.

Normal startup should retain lightweight metadata/header checks. Full scans and
checksum verification belong to exceptional recovery and checkpoint validation,
not every routine open or edit. This design does not promise detection of every
form of silent corruption.

## Intended simplification

Under this contract, avoid requiring:

- Per-operation recovery intents for every interrupted mutation.
- Digest-based decisions about whether to resume an interrupted restoration.
- Automatic completion or reversal of partially executed destructive operations.
- Undo preservation through uncertain storage outcomes.
- Rewriting historical class snapshots after external changes.
- Keeping the UI editable after partially successful bulk operations.

Retain explicit errors, safe individual file writes, SQLite transactions,
mutation coordination, and protection against stale UI writes. Concentrate the
stronger cross-file consistency requirements at checkpoint creation and
restoration rather than spreading them through every interactive operation.

## Before implementation

Choose a clean implementation baseline and a replacement issue plan. Define
checkpoint scope, creation frequency, untracked-project behavior, failure
detection, and compatibility with projects created by the superseded work.
This document does not authorize closing issues, resetting branches, or
discarding existing projects.
