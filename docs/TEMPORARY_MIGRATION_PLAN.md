# Temporary plan: project format and migrations

> Historical plan: its project-format 1–3 compatibility assumptions no longer
> apply. Dataset format 4 rejects those formats; see [Dataset migrations](DATASET_MIGRATIONS.md).

Status: historical foundation plan, not an active implementation assignment.
Slices 1 and 2 and dirty-table tracking were delivered in
[#38](https://github.com/jbadger3/visverity/pull/38). The original roadmap
[#37](https://github.com/jbadger3/visverity/issues/37) is superseded by
[#50](https://github.com/jbadger3/visverity/issues/50).

For current decisions use the
[dataset persistence policy](CHECKPOINT_RECOVERY_DESIGN.md) and
[Dataset migrations](DATASET_MIGRATIONS.md). In particular, supported historical
reading must not rewrite tracked files; local index upgrades are independent.
Metadata exports support index rehydration, not an automatic whole-project
backup service. Historical instructions below do not override these policies.

Ordered migration plumbing is implemented; see
[Dataset migrations](DATASET_MIGRATIONS.md) for registration and recovery rules.

## Goal

Keep one project-format version as the compatibility contract while allowing
the index and annotation formats to evolve at different rates. Preserve live
data, support historical archives, and make interrupted upgrades recoverable.
Do not build a general multi-file migration framework in advance of a need.

## Proposed version model

Each supported project version maps to a known set of component formats:

| Project format | Index schema | Annotation JSONL | Meaning |
|---|---:|---:|---|
| 1 | 1 or 2 | 1 | Schema 1 upgrades to compatible local bookkeeping schema 2 |
| 2 | 2 | 1 | Manifest-aware archive and recovery safeguards |
| Next domain format (planned) | Next domain schema | 1 | Class domains and the annotation-count rename |

Project format 2 and index schema 2 are implemented. Assign later versions when
their migrations are implemented; version 3 is not reserved for class domains.
Use a small explicit mapping with compatible index revisions rather than
dynamically accepting arbitrary combinations. A future project version may reuse
either component version. Project format versions are independent of application
release numbers.

| Location | Proposed meaning |
|---|---|
| `.visverity` `version` | Overall project format and compatibility boundary |
| SQLite `PRAGMA user_version` | Index schema version actually present in this database |
| `metadata/manifest.jsonl` | Project and index schema versions and file inventory of a completed CSV archive |
| Annotation JSONL | No per-file or per-record schema marker for now; its format is defined by the project version |

### Archive manifest

Each newly published archive will include `metadata/manifest.jsonl`. It will
contain one UTF-8 JSON object on one line, followed by a newline. For example:

```jsonl
{"project_format_version":2,"index_schema_version":2,"files":{"classes.csv":{"size_bytes":123,"sha256":"<64 lowercase hex characters>"},"media.csv":{"size_bytes":456,"sha256":"<64 lowercase hex characters>"}}}
```

The example shows only two files; an actual manifest must list every required
CSV, including header-only tables, at stable `metadata/<table>.csv` paths.
Each entry records its byte size and SHA-256 digest so restoration can detect
missing or mixed files.
`project_format_version` describes the source project at archive time;
`index_schema_version` identifies the archived CSV schema. Validate both and
their relationship, allowing only explicitly supported transitional states.

The manifest is not itself proof that an archive is valid: restore must verify
its contents, parse the CSVs, apply migrations, and validate the rebuilt index.
The manifest also does not by itself make a multi-file publication atomic.

The project descriptor is not proof that the live index or archive has already
reached the corresponding version. A descriptor may be updated before an index
migration finishes, and an archive may represent an older snapshot. Conversely,
Oxen checkout can replace tracked project files while the local index remains.
Do not silently treat every mismatch as a normal upgrade: identify the specific
operation and either perform a documented recovery path or stop with an
actionable error.

### Legacy and unsupported data

- The existing `.visverity` descriptor already contains project version 1.
- SQLite `user_version = 0` means **unversioned**, not automatically a valid
  version-1 index. Recognize it as legacy index version 1 only after validating
  the expected legacy structure. Inventory supported legacy structures before
  making the validation restrictive.
- A CSV archive without a manifest is a legacy-version candidate, not proof of
  a complete archive. Validate the required files and structure before
  accepting it for recovery. Incomplete publication must not be mistaken for
  a valid legacy archive.
- Reject malformed or unsupported future versions before writes. Do not equate
  an unsupported index with a corrupt index and automatically restore over it.
- Never infer schema version from an application's release number or from
  `origin.version` in an annotation.

## Slice 1: baseline version detection

This slice preserves project format 1 and current annotation behavior. The
implemented behavior is documented in the project and index specifications.

1. Define the version mapping and small, focused version-detection APIs. Parse
   the existing project descriptor without treating invalid values as defaults.
2. Detect a version-1 live index without modifying it. Read `user_version`
   before running schema initialization. Validate unversioned legacy indexes
   before classifying them; handle explicitly stamped version-1 indexes too.
   Surface malformed, unknown, and incompatible states with actionable errors.
3. Ensure project-open entry points do not initialize or replace an unsupported
   index. Keep ordinary version-1 project opening and optional Oxen behavior
   working. Check the UI and recent-project paths as well as `Project.open`.
4. Fresh version-1 indexes may be stamped with index version 1 as part of
   creation. Do not require rewriting an existing legacy index merely to open
   it. Keep compatibility with existing version-1 applications: no new
   incompatible schema, JSONL, or project descriptor.
5. Add focused tests for fresh, unversioned legacy, invalid legacy, stamped
   current, and future indexes; invalid project descriptors; no-write rejection;
   and projects with and without Oxen. Document the version mapping and the
   legacy detection rules in the existing project specs.

Defer archive manifests and project version 2 to the next slice. In particular,
do not introduce a manifest that an older app could leave stale when it rewrites
the CSVs. This slice does not promise the new recovery-confirmation or
annotation-save policies from #37; those remain required later.

## Implemented prerequisite: dirty-table tracking

Index schema 2 adds local `archive_dirty_tables` bookkeeping and transactional
insert/update/delete triggers for archived tables. The upgrade from validated
schema 1 installs tracking, marks all tables dirty, and updates `user_version`
in one transaction; the project descriptor remains 1. New and rebuilt indexes
also start dirty. Missing tracking triggers are repaired conservatively.

The query APIs expose dirty table names and whether an archive refresh is needed.
Canonical exports now reuse clean CSVs and clear markers after validated,
recoverable publication. Checkout exports before checking cleanliness.
Dirty state does not establish whether an archive is committed
to Oxen or whether an external tool has changed it.

## Slice 2: archive and recovery safeguards

Implemented before the incompatible class-domain changes, following the agreed
decisions below. Interrupted upgrades resume with editing blocked and temporary
copies retained until completion. Recovery matches JSONL to media by path;
embedded image IDs can be source-dataset identifiers.

1. Retain stable authoritative paths: `metadata/<table>.csv` and
   `metadata/manifest.jsonl`. Keep temporary exports, rollback copies, recovery
   journals, and upgrade backups out of Oxen tracking.
2. Export a consistent SQLite snapshot into temporary files. Block index
   mutations during export and publication. Use a recoverable journaled
   replacement protocol, not a claim of instantaneous multi-file atomicity.
   Resolve interrupted replacement before permitting restores, exports, or
   commits. External readers and external Oxen commits must wait for VisVerity
   to finish; concurrent external access is outside this guarantee.
3. Use dirty-table tracking to avoid unnecessary CSV exports, retaining and
   checking versions, inventory, sizes, and headers of unchanged files.
   Hash new exports; verify all checksums during recovery and upgrades.
   Clear markers only after successful archive
   publication. Recovery must handle an interruption between publication and
   marker clearing without claiming stale data is current.
4. Require upgrade consent and automatically back up the project descriptor,
   live index using SQLite's backup API, and existing archive. Unchanged media and JSONL
   need not be copied. Protect the new archive format with project descriptor 2,
   retaining index schema 2 and JSONL format 1.
5. Restore only recognized legacy layouts and validated versioned archives
   into a temporary index. Follow #37's confirmation, JSONL reconciliation,
   and validation requirements before replacing the live index. Never
   overwrite JSONL or upgrade a valid index from a stale archive.
6. Integrate archive freshness into checkout preflight so index-only changes
   cannot evade Oxen's clean-tree check. Refresh the archive before checking
   repository cleanliness. Require migration before editing an older revision,
   then notify the user to commit upgrade changes; never commit automatically.
7. Test interruption and rollback, incremental and empty-table exports, old
   archives, future versions, upgrade/reopen, and tracked/untracked projects.
   Oxen commits must include the matching descriptor, manifest, and CSVs together,
   without temporary files, even when users selectively stage changes.

## Later slice: class-domain migration

Use the next required project/index versions and unchanged JSONL format 1.
Implement the index migration together with directly dependent APIs and class behavior.
Preserve IDs, names, colors, order, metadata, counts, and unrelated rows.
Existing classes become active `object` classes; names become unique per domain.
Rename `object_count` to `annotation_count` and update dependent generated
columns, triggers, models, queries, and call sites. Handle old CSV schemas
explicitly. Apply transactional index migrations with their version updates,
and support interruption after the project descriptor is upgraded.

## Coordination with the remaining #37 work

The migration slice does not by itself solve recoverable JSONL writes, pending
reconciliation, import conflicts, media restoration, class archiving, export
policies, or the Classes dock. Those requirements remain in #37. In particular,
class reference validation and recovery must be coordinated with the new
domain schema before the feature is considered complete.

Publish the completed foundation through #38 without closing parent issue #37.
Split the remaining acceptance criteria into bounded follow-ups, starting with
recoverable JSONL saves and pending reconciliation, then class domains and
dependent integrations. Later migrations may consume versions originally
proposed for class domains. Do not mark #37 complete until all remaining
requirements are implemented and verified.

## Agreed recovery decisions

- Require all CSVs specified by a recognized archive format, including
  header-only files for empty tables. Missing required CSVs or annotation
  JSONL stop restoration with an actionable error, not empty defaults. Legacy
  archives need no manifest; a normally unannotated image may have no JSONL.
  An incomplete recovery archive does not prevent opening a valid live index.
- Keep recovery copies temporary and ignored by Oxen. Delete them after
  validated completion; retain them only while recovery remains unresolved.
  CSV metadata and JSONL remain the durable recovery sources. Unexported
  index-only changes must be archived before checkout's clean-tree check.
- For interrupted exports, roll back to the previous complete archive rather
  than resume partial publication. Prepare the new export and rollback copies
  before persisting a replacement-in-progress journal. Only then replace the
  stable files. Validate the installed archive and durably complete replacement
  before clearing dirty markers and cleaning up temporary copies.
- On interruption during replacement, restore the previous archive before
  allowing restores, exports, or commits. Keep rollback copies available
  until recovery validates successfully, including across repeated crashes.
  Missing or damaged rollback data causes an explicit error.
- If no previous complete archive exists, preserve the live index, report the
  lack of a usable recovery archive, and require a fresh complete export.
  Record this initial-export state explicitly so an interrupted new-format
  export cannot be mistaken for a genuine legacy archive.
- Require migration before editing older Oxen revisions. Notify the user to
  commit upgrade changes, without creating an automatic commit.

The implementation must choose ignored temporary paths and implement durable
journal ordering and cleanup consistent with these rules. Future JSONL rewrites
need their own recovery design when required; this slice does not introduce one.
