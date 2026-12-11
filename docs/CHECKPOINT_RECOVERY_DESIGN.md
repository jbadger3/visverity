# Project persistence, metadata export, and recovery

Status: agreed policy; checkout coordination is implemented, while orderly-close
export and other lifecycle changes below still require implementation. This
replaces the earlier complete-checkpoint recovery proposal and the per-operation
recovery approach in PR #47. The filename is retained so existing links continue
to resolve.

See [Project migrations](PROJECT_MIGRATIONS.md) for historical reading and
[Project index](PROJECT_INDEX_SPEC.md) for current archive/index mechanisms.

## Separate responsibilities

1. **Save current work:** JSONL stores annotation content; SQLite stores
   authoritative project metadata and derived annotation/query information.
2. **Make Oxen revisions reconstructible:** export the index metadata to CSVs
   and commit it with the corresponding tracked project changes.
3. **Back up against data loss:** users manage their backup strategy. VisVerity
   does not provide automatic full-project backups or universal recovery.

CSV exports primarily support index rehydration from an Oxen revision. For
untracked projects they also provide a local metadata recovery convenience,
not a continuously synchronized second database or an implicit backup service.

## Normal saves and integrity boundaries

Replace each changed JSONL safely using a complete sibling temporary file,
then update SQLite in an ordinary transaction. If an interactive annotation
save fails, show the error and offer Retry or Close Project immediately; do not
keep a queue of unsaved annotation snapshots. Retrying writes the complete
current snapshot. Closing accepts losing the unsaved edit. The file may already
have been replaced if the subsequent index update failed.

There is no single atomic transaction across JSONL, SQLite, CSV exports, Oxen,
UI state, and undo history. Replacing the official file is sometimes called
"publication"; it does not mean uploading or sharing anything. A failure after
replacement does not mean the file remains unchanged.

Retain explicit errors, safe individual file replacement, SQLite transactions,
and protection against stale UI writes. Do not require per-operation recovery
journals, automatic completion/reversal of every interrupted operation, or
preservation of undo history through uncertain storage outcomes.

## Non-Oxen projects

- Save annotations and metadata normally during editing.
- On orderly project close, project switch, or application exit, flush active
  brush edits and complete a metadata CSV export before releasing the editable
  project. A validated clean archive may be reused; no redundant export is
  necessary when nothing changed.
- Surface export failures with **Retry**, **Cancel closing/switching**, and
  **Close without updating the export**. The last choice explicitly accepts a
  stale archive; keep the usable live database and report that export failed.
- Treat annotation-save failures separately: do not proceed as though the work
  was saved. An export-failure choice is not consent to discard unsaved edits.
- Leave backup copies, historical retention, and disaster recovery to the user.

No automatic JSONL copies, rotating project checkpoints, scheduled database
backups, or periodic dataset-wide CSV exports are required. There is no timer,
edit-count threshold, or checkpoint-retention policy to configure.

Close-time export does not protect against a crash before closing, disk loss,
or later deletion/overwriting of annotation files. A metadata CSV archive alone
is not a whole-project backup.

## Oxen projects

Orderly close also flushes saves and exports metadata for an editable tracked
project, but must not create an automatic commit. Exported files may remain
ordinary uncommitted changes.

The Oxen changes view combines staged and unstaged paths. It displays user
files, including untracked files, and one Index metadata row when archive
tables are dirty or managed metadata files have repository changes. Dirty
markers indicate a possible export, not necessarily a user edit. Descriptor and
`.oxenignore` changes are included in that row rather than shown separately.
Rebuilding from validated, current-schema canonical CSVs establishes a clean
baseline before annotation reconciliation. Actual count repairs and subsequent
edits still mark the affected tables dirty; legacy schema conversion and imports
from alternate archive locations retain conservative dirty markers.

An app-managed commit flushes edits, exports the current index, and stages all
reported repository changes before committing. It includes other user files,
including untracked files, rather than allowing a partial annotation/metadata
commit. Files excluded by Oxen's ignore rules are not included. Changes made
outside the application are not protected from concurrent modification.
If export and staging leave no staged or unstaged repository changes, report
that there is nothing to commit rather than requesting an empty Oxen commit.

Discard All requires a committed revision and explicit destructive
confirmation. It removes staged and unstaged repository changes, including
untracked files, restores the committed metadata rather than exporting the
current index, and rebuilds the index from the restored archive and JSONL.
It then reloads views and clears undo history. Discard and rebuild are not one
transaction: a failure after confirmation blocks editing and closes the project
with recovery instructions.

Before branch or commit checkout:

1. Account for user changes, including SQLite-only metadata changes that Oxen
   cannot see until exported. Local index reconstruction/migration alone is
   not a user edit.
2. If there are unresolved changes, offer **Save and commit**, **Discard
   changes**, or **Cancel**. Do not commit or discard automatically.
3. For Save and commit, flush active brush edits, export metadata, and commit
   a consistent set of corresponding project changes. Keep mutations
   coordinated while preparing that state. An arbitrary partially staged
   subset is not sufficient merely because an export or commit succeeded.
4. For Discard, explicitly abandon the current working changes, including
   database-only metadata, using the supported discard/checkout boundary.
   The critical confirmation includes untracked repository files and defaults
   to Cancel. Export failure is not permission to silently discard work.
5. Verify the current work is resolved before checkout. A clean project needs
   no new commit. Failed save, export, commit, or discard must not continue
   into an unsafe checkout.
6. After checkout, rebuild or validate the local index for the selected revision
   and refresh UI/cache/undo state before exposing it.

Current limitation: checkout unlocks before refreshing project views, and the
selected-image reload is queued for a later event-loop turn. Controls may be
available before that reload finishes. A future change should keep user
interaction blocked until refresh completes, while allowing the internal reads
needed for refresh and reporting reload failures.

If an operation fails after the user confirms discarding changes, report the
failure and close the project. The user must restore a known-good commit on a
named branch with Oxen and rebuild the index before editing. A manual rebuild
action is not yet available; reopening does not enforce this recovery step.
Failures without discard consent must not direct the user to discard their work.

Tracked revisions intended for index rehydration must include matching
descriptor/schema information, metadata CSVs/manifest, and corresponding
annotation/media changes. This policy concerns app-managed operations; it does
not make arbitrary external Oxen commands safe or provide an off-device backup.

## Read-only historical views

Never flush editable state, export upgraded CSVs, or rewrite the descriptor
merely because a supported historical revision was opened or closed. The same
exception applies before leaving that view for another revision.

Build/migrate the local index as necessary, but leave tracked source files
unchanged. Discard the rebuildable local view when leaving. Preparing an older
revision for editing requires the consent/branch workflow in
[Project migrations](PROJECT_MIGRATIONS.md).

Historical reconstruction trusts the committed CSV counts and metadata. It must
not enumerate or parse the full JSONL tree to audit consistency with those CSVs.
Validate individual annotation files when loaded; reserve whole-project
annotation reconciliation for explicit repair/recovery, not history browsing.

## Errors and available recovery

On reported save/load/synchronization errors, show the affected path and actual
outcome. Reject partial or malformed annotation loads. If files may have changed
but state is uncertain, block further mutations, including imports and undo/redo.
Do not let stale editable snapshots overwrite changed files.

Recovery depends on the available sources:

- If SQLite remains usable, preserve its project metadata and rebuild derived
  annotation counts/search information from current JSONL as appropriate.
- If SQLite is unavailable, attempt confirmed index restoration from available
  CSV metadata and current JSONL. Newer class definitions, workflow status,
  tags, deletion state, or other unexported metadata may be lost.
- Unknown class references, missing required JSONL, and other unresolved
  inconsistencies must be reported, not silently mapped, emptied, or discarded.
- Oxen history or a user-managed backup may provide matching prior project
  files. Restoration can lose recent work and requires explicit consent.

Rebuilding SQLite does not roll back annotations. JSONL cannot reconstruct
class definitions and all other metadata. Neither a successful CSV export nor
index reconstruction promises recovery from every failure.

Keep failed source data where practical, and do not replace a usable live index
with stale CSVs merely because an export failed. After successful recovery,
reload fresh UI/cache state and clear undo history. If recovery cannot validate
a usable project, explain the limitation and keep unsafe writes blocked.

## Scale and validation

Design for tens of thousands to millions of media items. Do not copy all JSONL
or media files to support routine saving or orderly close.

Normal startup and archive checks stay lightweight. Full scans/checksums are
appropriate for required rebuilds, recovery, and upgrades, not every open/edit.
Use existing dirty-table tracking to avoid regenerating unchanged CSV tables.
Export off the UI thread, but account for writer-lock duration: background work
alone does not guarantee responsive editing or a cheap export of a large table.

Unexpected termination does not run the orderly-close export path. This policy
does not promise detection of every missed file/index update or silent
corruption; a possible unclean session must not trigger an automatic destructive
reset. Existing targeted migration backups remain a separate safeguard, not an
automatic project-backup service.
