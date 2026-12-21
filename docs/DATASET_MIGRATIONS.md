# Dataset migrations

This guide separates the agreed migration policy from the current
implementation. Revision switching and opening datasets already checked out at
detached commits support historical read-only access.
They complement the [dataset persistence policy](CHECKPOINT_RECOVERY_DESIGN.md).

**Breaking boundary:** dataset format 4 is the first supported format after the
project-to-dataset transition. Former project formats 1–3, including old Oxen
revisions, are rejected without migration or index recovery. A complete backup
must include SQLite; use an older compatible application to access those files.
The policies below apply only to supported dataset formats, not to the
unsupported pre-rename formats.

## Agreed migration policy

> Opening history never rewrites tracked dataset files. Local index changes are
> automatic. Upgrading tracked formats is required only when preparing an older
> dataset or branch for editing.

Support historical reading, not historical editing. Reading an older saved
format must not require rewriting it into the current format.

### Stored formats versus the local index

Distinguish changes to durable dataset representations from changes to the
local SQLite implementation:

| Change | Required behavior |
|---|---|
| Add a SQLite search index or change a derived summary table | Update or rebuild locally, without upgrading tracked dataset files. |
| Load supported older CSV metadata into newer SQLite tables | Interpret the source schema and migrate locally; leave source CSVs unchanged. |
| Introduce an incompatible durable metadata structure | Upgrade the working files before editing. |
| Change the JSONL representation incompatibly | Read supported historical representations through converters; upgrade before editing. |

Reserve tracked dataset-format upgrades for changes to the stored
representations, not every local index-schema change. The local runtime schema
must be able to evolve without requiring a new tracked dataset-format version.

SQLite is not entirely disposable derived data: it also holds class
definitions, workflow status, and other metadata. That information still needs
a durable representation in exported CSVs or other dataset files.

### Viewing history

Opening a supported historical commit must:

1. Recognize its saved formats and interpret its historical metadata schema.
2. Convert data to the application's current internal representation and build
   a current local index as necessary.
3. Keep the saved JSONL, CSVs, dataset descriptor, and other tracked files
   unchanged. Do not export upgraded CSVs merely because an index was rebuilt.
4. Present the historical dataset read-only, without an upgrade prompt.

For example, show "Historical snapshot - Dataset format 4 - Read-only."
Building a local index is allowed; modifying the saved snapshot is not.
Checking out another revision must rebuild or otherwise validate the local
index against that revision, rather than reuse stale dataset metadata.

When the UI rebuilds or migrates the local index, show the operation in the
existing progress UI. Explain that this updates only the local index, not the
historical dataset files; reconstruction can take time for large datasets.

The internal model stays current. Historical readers and converters adapt
supported saved formats to that model; they do not introduce separate editing
implementations or writers for every old version.

### Current storage-only reconstruction

`Dataset.rehydrate_dataset_index(historical=True)` reads supported dataset
format 4 without upgrading the dataset. It calls
`DatasetIndex.rehydrate(..., historical=True)` to validate the checked-out CSV
archive, import its saved index schema, and migrate the replacement SQLite index
locally. It preserves workflow metadata, checks database integrity, and
publishes the replacement only after validation.

Format-4 archives preserve their representation counts without scanning JSONL.
Current-schema recovery rejects unknown class references.

The source archive is read-only: do not recover a pending export journal, rewrite
the descriptor or ignore file, or export migrated CSVs. A pending rollback may
belong to another revision. Read the selected revision's valid files as they are;
invalid CSV archives fail explicitly instead of being restored from local rollback data.
A manifest is required and its `dataset_format_version` must match the
descriptor's version.

`Dataset.open(..., historical=True)` provides the historical opener:
it rebuilds the local index and returns the dataset in historical read-only mode.
Revision switching uses historical reconstruction after verifying the actual
checkout state. Opening an already-detached Oxen dataset uses this opener in a
cancelable progress worker, without editable upgrade/recovery prompts or an Oxen
commit identity requirement. Invalid archives fail explicitly; cancellation or
failed reconstruction leaves the existing index intact. Callers must protect unexported
metadata and close existing index readers before replacement. `Dataset.get_index()`
alone does not verify that the index corresponds to the selected revision. Normal
editable opening and its upgrade/recovery consent behavior remain unchanged.

Direct `Dataset.get_index()` access rejects legacy indexes and interrupted
annotation rebuilds without migrating the SQLite file. Use the dataset-opening
or checkout workflow to prepare it in a progress worker. Deferred upgrades
reconcile an available local index rather than replacing it with archived
metadata; historical checkout reconstruction uses the selected revision's
archive after callers protect any unexported metadata.

### Preparing an older dataset for editing

- On an older branch, require explicit consent to upgrade its working files
  before enabling edits. The upgrade becomes an ordinary working-tree change
  that can be committed; it does not rewrite existing commits.
- A detached historical commit stays read-only. VisVerity does not offer to
  create an editable branch from it, because branches cannot yet be merged back
  (#54). Do not automatically upgrade the historical view.
- For a non-Oxen dataset, retain a straightforward upgrade-before-editing
  workflow with the existing temporary migration backups.
- Declining an upgrade must not force a supported historical view to close.

Preserve the affected originals using the migration's targeted temporary
backups until the upgrade succeeds; this does not require automatic whole-dataset
checkpoints. Clearing or rebuilding UI state and undo history at the transition
is preferable to carrying commands across a changed storage format.

Pre-checkout save/commit coordination applies only to editable working datasets.
Never export a locally upgraded historical index merely because its read-only
view is closing or switching revisions. Editable datasets also do not export
metadata merely because they are closing or switching.
Resolve user edits before checkout, including SQLite-only metadata changes;
do not force a new commit for an already clean dataset or commit automatically.

### Compatibility boundaries

Define an explicit supported historical reading range. Unsupported saved
formats must produce a clear explanation rather than guessed interpretations.
An older application or a separate conversion tool may be needed outside
that range; indefinite compatibility is not promised.

This policy does not require downgrade migrations, editing obsolete formats,
rewriting Oxen history, or automatically upgrading files on every checkout.
Returning to an old branch to edit may require upgrading that branch once;
simply inspecting its history must not.

### Implementation acceptance criteria

- Opening and leaving a supported old commit introduces no tracked changes
  and requires no upgrade consent.
- Historical JSONL and metadata are interpreted using their saved formats,
  even when the local SQLite schema is newer.
- Local-only schema changes do not force tracked dataset-format upgrades.
- Preparing an old branch for editing requires upgrade consent; declining
  leaves historical viewing available.
- An upgraded working copy does not alter earlier commits.
- Restoring or viewing a supported old Oxen revision does not silently rewrite
  its source files.
- Closing or leaving a historical read-only view does not export its locally
  migrated index. Editable-dataset close also does not export metadata.

## Current implementation

Dataset format and index schema have separate ordered migration registries.
`format_versions.py` maps each supported dataset format to its component
versions; it does not execute migrations. Current versions are dataset 4,
index 3, and annotation JSONL 1.

### Code layout

- `dataset/versions/index_v*.py`: frozen durable table definitions, archive
  columns, and read-only validators. Schema 2 reuses schema 1's durable tables.
  Derived search indexes and summaries belong to the current runtime schema.
- `dataset/index_version.py`: version recognition and validator dispatch.
  Unversioned indexes must match schema 1; unknown versions are rejected.
- `dataset/migrations/index.py`: index migration registry, keyed by source
  version. Every step advances exactly one version in its own transaction.
- `dataset/migrations/dataset.py`: dataset migration registry and durable
  step-completion checkpoints.
- `dataset/archive_tracking.py`: current tracking creation/repair, not an
  implicit migration engine.

Fresh indexes are created and stamped at the current schema in one transaction.
Existing indexes migrate before current-schema initialization. Archive recovery
loads CSVs into their frozen source schema, then migrates before rebuilding
current search indexes and summaries.

### Adding a version

The current process couples dataset and index version updates. It must be
revised to distinguish local-only index changes from tracked-format changes
under the agreed policy above.

1. Add a frozen index definition if the index changes, retaining older ones.
   Register its creation SQL, archive tables/columns, and validator in
   `INDEX_SCHEMAS`. Update the current runtime schema and dependent APIs too.
2. Register each required index `N -> N+1` function in `INDEX_MIGRATIONS`.
   Historical steps use fixed version-specific definitions, never mutable
   current table lists or the latest-version constant. The runner validates,
   stamps, and commits; step functions must not commit or use `executescript`.
3. Add the dataset/component mapping and its `N -> N+1` dataset function to
   `DATASET_MIGRATIONS`. Dataset steps also validate any file formats they
   change; the runner checks the required index progress.
4. Advance current version constants only with the complete migration path.
   Test direct, multi-step, interrupted, and resumed upgrades.

Missing steps and downgrades are rejected. Recognition of historical schemas
does not authorize editing them with current runtime code.

### Interruption and recovery

One temporary upgrade workspace, excluded from Oxen tracking, preserves the
original dataset descriptor, SQLite backup, and archive for the whole chain.
Its journal records source, target (`dataset_format_version`), and last
completed dataset versions. The
dataset descriptor may advance early to prevent older apps from opening the
dataset; the journal, not that descriptor, identifies migration progress.

Upgrading is required to edit an older dataset. Declining opens it read-only
(`UPGRADE_REQUIRED`) without changing tracked files, including after checkout
of an older named branch; the read-only banner offers the upgrade again.
Interrupted upgrades block editing until completed. A detached historical
commit does not require an upgrade.

Each index step commits data and its SQLite version together. Dataset progress
is written after a step validates. A crash between those writes can repeat a
dataset step, so steps must be retryable. Index migrations use their committed
version to avoid repeating work; file migrations need equivalent recovery.

Reopening skips completed steps. Restoring the original index backup resets
progress to the source version. A newer application can extend an interrupted
upgrade's target without replacing its original backup.

Upgrades use full archive checksum verification, not routine lightweight checks.
After all steps, the orchestrator publishes one archive at the final format
and removes recovery copies only after validation. Historical dataset steps
do not publish intermediate archives. This does not provide automatic recovery
for future JSONL rewrites; those steps must implement their own file safety.
