# Project migrations

Project format and index schema have separate ordered migration registries.
`format_versions.py` maps each supported project format to its component
versions; it does not execute migrations. Current versions are project 3,
index 3, and annotation JSONL 1.

## Code layout

- `projects/versions/index_v*.py`: frozen durable table definitions, archive
  columns, and read-only validators. Schemas 2 and 3 reuse schema 1's archived tables.
  Derived search indexes and summaries belong to the current runtime schema.
- `projects/index_version.py`: version recognition and validator dispatch.
  Unversioned indexes must match schema 1; unknown versions are rejected.
- `projects/migrations/index.py`: index migration registry, keyed by source
  version. Every step advances exactly one version in its own transaction.
- `projects/migrations/project.py`: project migration registry and durable
  step-completion checkpoints.
- `projects/archive_tracking.py`: current tracking creation/repair, not an
  implicit migration engine.

Fresh indexes are created and stamped at the current schema in one transaction.
Existing indexes migrate before current-schema initialization. Archive recovery
loads CSVs into their frozen source schema, then migrates before rebuilding
current search indexes and summaries.

## Adding a version

1. Add a frozen index definition if the index changes, retaining older ones.
   Register its creation SQL, archive tables/columns, and validator in
   `INDEX_SCHEMAS`. Update the current runtime schema and dependent APIs too.
2. Register each required index `N -> N+1` function in `INDEX_MIGRATIONS`.
   Historical steps use fixed version-specific definitions, never mutable
   current table lists or the latest-version constant. The runner validates,
   stamps, and commits; step functions must not commit or use `executescript`.
3. Add the project/component mapping and its `N -> N+1` project function to
   `PROJECT_MIGRATIONS`. Project steps also validate any file formats they
   change; the runner checks the required index progress.
4. Advance current version constants only with the complete migration path.
   Test direct, multi-step, interrupted, and resumed upgrades.

Missing steps and downgrades are rejected. Recognition of historical schemas
does not authorize editing them with current runtime code.

## Interruption and recovery

One temporary upgrade workspace, excluded from Oxen tracking, preserves the
original project descriptor, SQLite backup, and archive for the whole chain.
Its journal records source, target, and last completed project versions. The
project descriptor may advance early to prevent older apps from opening the
project; the journal, not that descriptor, identifies migration progress.

Upgrading is required to open an older project, not optional compatibility mode.
Declining cancels opening. Interrupted upgrades block normal project use until
completed; after historical checkout, users must retry the upgrade or close.

Each index step commits data and its SQLite version together. Project progress
is written after a step validates. A crash between those writes can repeat a
project step, so steps must be retryable. Index migrations use their committed
version to avoid repeating work; file migrations need equivalent recovery.

Reopening skips completed steps. Restoring the original index backup resets
progress to the source version. A newer application can extend an interrupted
upgrade's target without replacing its original backup.

Upgrades use full archive checksum verification, not routine lightweight checks.
After all steps, the orchestrator publishes one archive at the final format
and removes recovery copies only after validation. Historical project steps
do not publish intermediate archives. This does not provide automatic recovery
for future JSONL rewrites; those steps must implement their own file safety.
