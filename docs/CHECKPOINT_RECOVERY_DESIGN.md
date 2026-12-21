# Project persistence, metadata export, and recovery

Status: agreed policy, not a guarantee of recovery from every failure.

See [Project migrations](PROJECT_MIGRATIONS.md) for historical reading and
[Project index](PROJECT_INDEX_SPEC.md) for current archive/index mechanisms.

## What is saved, versioned, and backed up

- **Current work:** JSONL holds annotations; SQLite holds authoritative project
  metadata and derived annotation counts/search information.
- **Oxen revisions:** metadata CSVs and their manifest allow the index to be
  reconstructed alongside the matching descriptor/schema and annotation/media
  changes.
- **Backups:** users manage full-project backups, including the SQLite index.
  VisVerity does not provide automatic project checkpoints or scheduled backups.

CSVs may be stale even after an orderly close. They are neither a continuously
synchronized database nor a complete backup. Losing SQLite can therefore lose
unexported metadata even when current annotations survive.

## Saving and closing projects

Save annotations by safely replacing their JSONL, then updating SQLite
transactionally. On an interactive save failure, offer **Retry** or **Close
Project** immediately. Retry writes the complete current snapshot; closing
accepts loss of the unsaved edit. Do not queue unsaved snapshots.

Before closing, switching projects, or exiting, finish active brush edits and
save the editable project. This applies with or without Oxen. Closing alone
does **not** export CSVs or create a commit.

There is no atomic transaction across annotations, the index, exports, Oxen, and
UI/undo state. A reported failure may occur after a file was replaced. Preserve
safe file writes and explicit errors, but do not promise automatic rollback,
completion of interrupted operations, or retention of undo history when storage
outcomes are uncertain.

## Oxen commits, discard, and checkout

Account for SQLite-only metadata changes as well as repository changes. Dirty
markers indicate that an export may be needed, not necessarily a user edit.
Local index reconstruction or migration alone is not a user edit; actual repairs
to annotation counts and subsequent edits must still be tracked.

- **Commit:** flush edits, export metadata, and stage all reported repository
  changes, including untracked user files but excluding ignored files. Coordinate
  mutations so annotations and metadata describe the same state; a partially
  staged subset is insufficient. Report when there is nothing to commit.
- **Discard All:** require an existing committed revision and explicit
  destructive confirmation, defaulting to Cancel. Discard staged, unstaged,
  untracked, and database-only changes. Restore committed metadata instead of
  exporting the current index, rebuild from the restored archive and JSONL,
  then refresh views and clear undo history.
- **Checkout:** if changes remain, offer **Save and commit**, **Discard
  changes**, or **Cancel**. Never commit or discard automatically. Proceed only
  after changes are resolved successfully; a clean project needs no new commit.
  Rebuild or validate the selected revision's index and refresh UI/cache/undo
  state before allowing interaction.

Export failure is not permission to discard work. Failed save, export, commit,
or discard must not lead into an unsafe checkout. App-managed coordination does
not protect against concurrent external edits or make arbitrary Oxen commands
safe, and version history is not an off-device backup.

### Failure boundaries and known gaps

Discard and reconstruction are not atomic. After a failure following discard
consent, block editing, report the outcome, and close the project. Recovery
requires restoring a known-good commit on a named branch and rebuilding the
index before editing. Without discard consent, do not instruct users to discard
their work.

Two recovery/interaction gaps remain:

- Checkout currently unlocks before view refresh and the queued selected-image
  reload finish. Interaction should remain blocked until refresh succeeds, with
  reload failures reported.
- There is no manual rebuild action, and reopening does not enforce the required
  rebuild after a failed discard.

## Read-only history

Opening, closing, or leaving a historical revision must not flush editable state,
rewrite the descriptor, or export upgraded CSVs. Only the rebuildable local index
may be created or migrated; tracked source files stay unchanged.

Preserve committed metadata. Current-schema archives provide representation
counts without scanning JSONL. Older archives require a read-only scan: missing
files count as empty, while invalid or unreadable files fail reconstruction.
Discard the local historical view when leaving. Editing an older revision
requires the consent/branch workflow in [Project migrations](PROJECT_MIGRATIONS.md).

## Errors and recovery

Report the affected path and actual outcome, rejecting partial or malformed
annotation loads. If storage state is uncertain, block mutations, including
imports and undo/redo, so stale UI snapshots cannot overwrite changed files.

An existing JSONL that cannot be read or parsed during normal loading blocks
project editing and clears undo history. Ask the user to repair or restore the
file before reopening. A missing JSONL instead means no annotations, even if
archived counts are nonzero; preserve workflow status and run metadata.

Recovery depends on what remains available:

| Available source | Recovery and limits |
|---|---|
| Usable SQLite | Preserve authoritative metadata; rebuild derived counts/search from current JSONL as needed. |
| CSVs and JSONL, without usable SQLite | Restore the index with confirmation. Newer classes, tags, workflow status, deletion state, and other unexported metadata may be lost. |
| Oxen history or a user backup | Restore matching prior files with explicit consent; recent work may be lost. |

Rebuilding SQLite does not roll back annotations, and JSONL cannot reconstruct
all project metadata. Report unresolved class references and other
inconsistencies rather than silently remapping or discarding data. Preserve
failed source data where practical; an export failure is not grounds to replace
a usable index with stale CSVs.

After validated recovery, reload fresh UI/cache state and clear undo history.
If a usable project cannot be validated, explain why and keep unsafe writes
blocked.

## Scale and safeguards

Support tens of thousands to millions of images without dataset-wide copying
for routine saves or closing. Keep normal startup and archive checks lightweight;
reserve full scans/checksums for necessary rebuilds, recovery, and upgrades.
Export only changed metadata tables off the UI thread, accounting for writer-lock
duration as well as background execution.

Not every missed update or silent corruption can be detected. An unclean session
must not trigger an automatic destructive reset. Targeted migration backups
remain separate safeguards, not a general project-backup service.
