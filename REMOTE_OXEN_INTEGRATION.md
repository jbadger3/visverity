# Remote Oxen Integration

Status: Working design, awaiting review. This document does not authorize implementation.
Date: 2026-10-29. Last scope revision: 2026-10-30.

## Objective

Support local-only and remote-backed Visverity projects without requiring a complete dataset download. Preserve the project index as the browsing/query authority. Preserve explicit local commits and pull/push workflows; introduce lazy access without confusing unavailable content with deleted content or empty annotations.

The initial integration supports repositories compatible with Visverity's existing project structure: versioned metadata archives, the media inventory they describe, and the established annotation layout. It does not discover, interpret, or convert arbitrary external dataset schemas. Importing external computer-vision datasets is future work, not a prerequisite for this release.

This is a living design: keep decisions, evidence, unanswered questions, and phase acceptance criteria together. Resolve technical gates through disposable probes before promising particular Oxen APIs or implementing storage semantics.

## Agreed Product Decisions

| ID | Decision |
| --- | --- |
| D1 | Initially support opening existing remote Visverity projects, publishing existing local projects, and creating new remote-backed projects, using the existing project structure. Defer external dataset discovery, conversion, and import. |
| D2 | When opening a remote project, offer Full Download or On Demand and remember the choice locally. Do not silently choose for the user. |
| D3 | On-demand projects fetch annotation files lazily alongside selected media. Never interpret an unfetched file as an empty annotation set. |
| D4 | Collaboration initially uses explicit pull/push and safe conflict blocking. No live shared editing or automatic annotation conflict resolution. |
| D5 | Future external imports are limited to compatible computer-vision datasets, not audio, NLP, or other non-vision workflows. Import into a separate, self-contained Visverity project; do not retain lazy external references, rewrite the source, or implicitly adopt it in place. Allow an explicit images-only import when annotations are unsupported, with a warning and confirmation. |
| D6 | Support OxenHub and self-hosted Oxen servers, with host-scoped credentials and capability/version checks. |
| D7 | Include explicit offline downloads and safe manual removal of downloaded content. Defer automatic LRU eviction and cache-budget enforcement. |
| D8 | Keep writable remote Visverity projects in the initial scope. External computer-vision dataset import and its schema-mapping wizard are explicitly future work and do not block release of the basic integration. |

Recommendation for review: highlight On Demand as the storage-saving option in the opening flow, while requiring an explicit choice.

## Verified Current Architecture

These observations describe the code inspected during planning, not the proposed implementation:

- `ProjectController.open_project_path` validates local `.oxen/`, `annotations/`, and `media/` directories. `Project.open` loads classes from the local SQLite index; it does not bootstrap a clone by itself.
- `Project.initialize` creates the local directory layout, SQLite index, `.oxenignore`, and metadata archives. Local-only behavior must remain supported.
- `ProjectIndex.archive` and `rehydrate` serialize and rebuild SQLite tables from `metadata/*.csv`. `project_index.sqlite` and SQLite sidecars are ignored by Oxen. The CSVs are versioned project data, not a local download cache.
- `MainWindowController._submit_checkout` already orders repository checkout, index rehydration, and UI reload under a tracked operation. Its commit workflow archives the index before staging metadata and committing. Reuse these invariants rather than introducing a second inconsistent remote lifecycle.
- `ProjectWorkspaceDatasetProvider` queries index rows, creates expected absolute paths from project root plus `rel_path`, and synchronously loads media and annotation snapshots. Constructing a `Path` does not prove a file is present; a sweeping removal of `absolute_path` is not inherently required for lazy access.
- `WorkspaceDatasetView.select_media` currently synchronously obtains an annotation snapshot. Selection and readiness must become distinct without loading over the network inside this synchronous path.
- `Project.load_annotations_for_image` currently returns an empty annotation set when the JSONL file does not exist. This is safe only when absence is established, not when files may be unfetched.
- `load_image` constructs `QPixmap` from a local path synchronously. Network transfer must not be added to this function on the UI thread.
- The worker's `_stage` treats an absent selected path as a removal; `_stage_all` adds the repository root. Both require sparse-aware safety review, not merely UI filtering of missing-file status.
- `DiscardReconciler` reads restored media dimensions and annotation files from disk. Checkout, discard, delete, undo, export, and SAM all need defined availability behavior.
- `OxenManager` owns the persistent native worker process. Previously verified `oxenai 0.64.0` lock behavior requires exclusive process ownership of native local repository access; worker exit is the verified lock-release boundary. Do not mix parent-process `Repo` access with child commands.
- At planning time, [pyproject.toml](pyproject.toml) specifies `oxenai>=0.64.0` for development, but Briefcase specifies `>=0.56.1`. Remote support must align supported/packaged versions and server compatibility; do not inherit this mismatch.

## Upstream Evidence And Limitations

Sources read on 2026-10-29:

- [Oxen v0.64.0 native Python Repo bindings](https://raw.githubusercontent.com/Oxen-AI/Oxen/v0.64.0/crates/oxen-py/src/py_repo.rs)
- [Python clone API](https://docs.oxen.ai/python-api/clone.md)
- [Python RemoteRepo API](https://docs.oxen.ai/python-api/remote_repo.md)
- [Start a repository](https://docs.oxen.ai/getting-started/command-line/start_repository.md)
- [Sync with a remote](https://docs.oxen.ai/getting-started/command-line/sync_remote.md)
- [Setup and authentication](https://docs.oxen.ai/getting-started/command-line/setup.md)

Version-tagged binding source exposes `clone(url, branch, all, filters)`, `set_remote`, `push`, and `pull`. It does not expose a clone remote-mode parameter in the inspected signature; `restore` constructs `is_remote=false`. These are source facts, not installed-runtime verification.

Current CLI documentation describes `clone --remote` as obtaining commit Merkle trees without file contents, and `restore` as downloading individual files. It also documents subtree filters. Do not conflate remote mode, subtree filtering, recursion depth, and commit history: they are different dimensions. The documented clone `--depth` limits directory recursion, not a Git-style history depth.

Current `RemoteRepo` documentation describes revision-specific download, `ls`/`scan`, metadata, `file_exists`, remote creation, and server workspaces. This is unversioned documentation, not proof every method or return shape works on the deployed version/server.

Current pull documentation describes downloading files and checking out a revision. Verify whether partial/remote policy persists; a naive pull could violate on-demand storage.

Authentication documentation distinguishes local name/email identity from host-scoped API tokens in Oxen auth config. Creating a local user does not authenticate remote access.

No runtime or real-server probes have been executed for this plan. Earlier project-specific lock probes inform the ownership constraint above. The capability spike must produce reproducible evidence in the repository rather than relying on session notes or current online documentation alone.

## Recommended Architecture

### Three Independent Axes

1. Repository relationship: local-only or remote-connected, plus configured remotes and selected upstream.
2. Storage policy: full or on-demand; never infer from the mere existence of a remote URL.
3. Per-resource availability and edit state: local, remote-only, fetching, failed/offline, proven absent, locally changed, explicitly deleted. Model availability separately from edit/deletion state rather than as one overloaded enum.

Every project has a local workspace and local index. No diskless project mode is in scope. A full local checkout can have an upstream remote. An on-demand remote project is not simply a local folder that happens to be missing files.

### Durable Versus Local-Only State

- Versioned project data: media inventory, classes, annotations, metadata archives, project format/version and stable identity if a minimal manifest is introduced.
- Oxen-owned state: native refs, commit graph, remote configuration, native storage mode. Access via the worker; do not hand-edit Oxen internals.
- Visverity local workspace state: chosen storage policy, repository identity, active base commit, cache/download records, offline pins, resource revisions, and recovery journal. Keep outside metadata exports and all staging paths; explicitly ignore any in-project local state files.
- Secrets: use supported host-scoped Oxen credential storage or an adapter proven compatible with it. Never persist tokens in project manifests, SQLite exports, recent-project labels, process arguments, URLs, telemetry, or raw logs.
- A small versioned project manifest is a proposal, not an already existing feature. Add one only for concrete format/bootstrap needs. Old local projects and legacy native remote projects need a non-destructive fallback based on recognized metadata/layout, not mandatory instant conversion.
- Pin inventory, annotation reads, media reads, and cache entries to repository identity and immutable commit/content identity. Do not cache solely by `rel_path`, integer `media_id`, mutable branch name, or local mtime.
- Do not use integer media IDs as cross-revision request identities: rehydration can invalidate current UI assumptions. Include workspace generation and revision in request/completion contracts.

### Storage Strategy Gate

Preferred: use Oxen-native remote/sparse semantics through the exclusive worker, retaining local commits and the current history workflow. Prove missing-file and mutation semantics before adopting it.

| Candidate | Approach | Required Proof Or Limitation |
| --- | --- | --- |
| A | Native remote-mode checkout | Must be safely supported by the selected Python/native API or a supported tool transport. |
| B | Filtered local checkout plus revision-pinned `RemoteRepo` downloads | Status/stage/commit/pull/discard must preserve the full repository inventory and never stage unfetched content as deletion. |
| C | App-managed immutable download cache plus a separate edit overlay | Broader change: arbitrary cache paths cannot feed `Project.annotation_path_for_image` directly, and local commit assembly must preserve untouched remote content. Requires design approval if A/B fail. |

Server-side Oxen workspaces are not a drop-in replacement for the agreed local commit/push workflow. Any proposal to use them as the main edit backend requires explicit approval.

CLI use is conditional, not assumed: prove packaging and platform availability, version parity, exclusive worker ownership, output separation, cancellation behavior, and auth handling. Do not install an additional CLI unnoticed or spawn a competing native process while the persistent worker owns the repository.

Do not release editable on-demand support until the chosen strategy supports annotation-only commits and safe sync without full dataset materialization. A full-download-only interim milestone must be labeled as such.

## User Workflows

### Open Local Or Remote

- Retain Open Local Folder as the existing filesystem workflow. Add Open Remote as an explicit source tab/action under the same project-opening experience; do not guess whether arbitrary text is a URL or path.
- For a local folder, read local workspace settings and worker-provided remote/storage information. Remote existence signals connection, not residency. Existing projects default to their established full/local behavior unless a validated native mode or explicit Visverity setting says otherwise.
- For a remote source, validate URL/host/repository identity, credentials/access, server capabilities, branch or commit, and local destination. Resolve the mutable branch to one immutable commit before bootstrap.
- Offer Full Download or On Demand, explain expected transfer/disk totals where known, and remember policy in local settings. Full means the selected revision's required project contents, not automatically every historical version and branch.
- Bootstrap into a temporary destination: native repo state plus project metadata at the pinned revision, validate recognized project format and required archives, rehydrate a replacement SQLite index, then atomically activate/rename where safe.
- If a remote lacks a compatible Visverity project structure, explain that external dataset import is not yet supported and stop without converting or modifying the source. A computer-vision category label alone does not make a repository a compatible project.
- Do not call `Project.get_index` in a way that silently creates a misleading empty index before remote metadata is ready. Missing/corrupt required archives are bootstrap failures, not an empty dataset.
- Native empty projects and older projects without a manifest require explicit validity rules. Create expected local directories if needed; directory absence due to sparse materialization is not evidence that the remote project is invalid.
- Preserve the current active project until bootstrap succeeds when exclusive-worker ownership permits. If a safe worker handoff requires closing the current project first, make that transition explicit and keep a reopen/recovery path. Never activate a half-built destination or delete unrelated user files on cleanup.
- Reopening a cached workspace offline uses its last consistent revision and index. No mandatory network call merely to open or browse cached data. Uncached resources show offline/unavailable and remain uneditable.

### New And Publish

Recommendation: one New Project flow with Local Only or Remote Connected destination choices, sharing name/location and project initialization. This is a proposed UX, not a user-confirmed requirement for exact dialog design.

Remote-connected creation also collects host/namespace/repository name, explicit visibility, local destination, and credentials. Default new remote visibility to private where supported; never silently publish publicly.

Initialize a valid local project/first commit, create or validate the remote destination, attach upstream, and push in documented recoverable phases. Existing nonempty remote history is not overwritten or force-pushed; direct users to Open Remote if it is a compatible Visverity project, or explain that external dataset import is deferred.

Publishing an existing local project reuses the remote-target steps. Keep local commits intact on auth/network failure. A remote created before an upload failure must be tracked for retry; do not automatically delete it on ambiguous failure.

Separate local commit success, remote creation success, remote attachment, upload completion, and remote branch verification in operation results. Retry only the incomplete phase after reconciling actual state.

### Future: Import External Computer-Vision Dataset

This workflow is deferred. Do not build repository-category discovery, external schema interpretation, or an import wizard as part of the initial remote integration.

Future flow: remote source -> validate computer-vision content -> select revision and media subpaths -> configure dataset/annotation mapping -> preview and confirm -> separate Visverity destination -> download/copy selected files -> index/import annotations -> archive/commit destination using existing import conventions.

The wizard may need upfront questions about dataset/task type, media locations, annotation format, field/column names, image-to-annotation identifiers, class mappings, and coordinate conventions. Prefer recognized formats and reuse existing importer behavior; do not assume that a computer-vision category guarantees schema compatibility. Preview representative mappings and validation errors before downloading or converting the full selection.

When annotations are unsupported, offer images-only import with an explicit warning that annotations will not be imported and require confirmation. Do not silently drop annotations or report them as successfully imported. Initially limit media and annotation support to formats Visverity actually supports; audio, NLP, and other non-vision workflows remain excluded.

Category-filtered discovery and content compatibility are separate future concerns. For direct URLs or self-hosted repositories without category metadata, validate supported computer-vision content rather than rejecting solely because a category is absent.

Source repository is read-only throughout; destination history is independent. Selected content must be fully materialized before the import is declared complete. Offer transfer estimate, disk checks, and tracked progress. Do not require all source files to reside under `media/`; use deterministic destination path/collision mapping and record source URL/revision provenance without credentials.

Do not introduce a source-backed runtime provider or lazy cross-repository manifest. Publication of the resulting self-contained project is a separate explicit action.

## Index And Lazy Resource Contract

The index remains the complete browse/search/filter/count inventory, regardless of which files are resident. Residency changes never purge index rows, alter annotation completion status/counts, or rewrite versioned CSVs.

A local path may remain the expected workspace path, but it is not an availability guarantee. Add a narrow project resource access boundary reused by selection, annotations, exports, SAM, and batch operations; avoid a generic remote framework or duplicated provider for each transport unless behavior truly diverges.

Keep index pagination/query methods network-free. Querying the full index must not fetch media or annotation files. Surface cached/remote/offline availability from local state; avoid one remote existence call per visible row.

Bootstrap must download all required index archives and class metadata before activation. Measure archive/index footprint at realistic scale: no full media download does not mean zero metadata storage. Remote-query-backed indexing is outside the initial design; if complete metadata is itself too large, record and revisit scope.

Selection flow:

1. Flush or reject pending edits safely; select stable item identity; bump selection request generation; clear previous render/edit state and mark loading.
2. Resolve media and annotation resource identities at the active pinned commit. Coalesce duplicate fetches; prioritize selected content over prefetch/bulk work.
3. Establish annotation presence from same-revision inventory or explicit remote lookup. A confirmed missing annotation file means an empty annotation set; auth errors, network errors, and unknown presence never do.
4. Fetch necessary media/annotation bytes in background into temporary files; validate expected size/hash when available; atomically publish complete content. Keep dirty local overlays authoritative and never replace them with downloads.
5. Parse/decode off the UI thread where appropriate using thread-safe `QImage` operations; create/use `QPixmap` on the UI thread. Image loader remains a local decode operation, not a blocking network client.
6. Apply completion only if project, selected resource, pinned revision, and generation still match. Late completion may populate a correctly keyed clean cache but must not repaint another selection.
7. Publish the ready annotation snapshot and enable edits/SAM only after the baseline is known. Carry source revision beyond filesystem mtime.
8. Fetch failure leaves an explicit retryable failure state, not the previous image or empty editable annotations. Offline cached resources remain usable; unavailable originals cannot run inference.

Initial prefetch is optional and bounded; no page-wide or all-dataset fetch just for thumbnails. Decide whether server-provided revision-specific thumbnails are supported; otherwise use placeholders and explicitly scheduled downloads. Never substitute thumbnails for original-image annotation coordinates or SAM input.

## Save, Mutation, Sync, And Recovery Rules

- Preserve canonical annotation JSONL and explicit local commit semantics. Require a known baseline before first edit/save; use atomic file replacement and preserve recovery data on failure. Track local dirty revision separately from committed cache state.
- A proven absent baseline can create a new annotation file. An unfetched existing annotation must be fetched before write; errors block rather than overwrite.
- Never infer repository deletion from cache absence. Explicit delete records intent/tombstones and uses normal versioned removal. Removing local downloaded content is a different command.
- Review stage/stage-all, directory add, remove, restore/discard, clean, checkout/merge, archive, undo and batch annotation paths. Do not mask an unsafe native deletion solely in the UI.
- Freeze a consistent index/edit snapshot for commit, archive using existing `ProjectIndexArchiveWorker` sequencing, stage intentional content and metadata only, commit, and refresh. Residency/cache/settings never enter metadata archives or commits.
- Fetch/check remote updates without changing the displayed revision; no automatic pull on tab refresh or selection. Status should distinguish local dirty, local commits awaiting push, remote updates available, unknown/offline, and actual conflicts.
- Pull/checkout: flush edits; require safe working state; serialize repository mutation; cancel or invalidate old fetches; update native revision without breaking storage policy; obtain same-revision metadata; rehydrate replacement index; invalidate stale selections/annotation/SAM/render state; publish consistent new generation.
- If repo revision changes but rehydration fails, keep dataset access suspended with a recoverable state, not old-index/new-files browsing. Resume/rebuild against the actual resulting HEAD or provide supported rollback. Recovery must not depend on unsafe cross-process lock handoff.
- Treat full metadata CSV files and class definitions as shared conflict units. Per-image annotation separation does not eliminate metadata conflicts or colliding numeric IDs across branches. Block divergent/unsafe sync and preserve both sides; do not auto-merge CSV lines or invent an annotation merge engine in v1.
- Investigate remote preflight compare/mergeability APIs and rejected-push behavior. Blocking destructive conflict resolution is in scope; implementing a new collaborative merge system is not. Provide conflict paths/revisions, refresh/retry, and an external-resolution route.
- Pin downloads to local HEAD/base commit until an explicit successful update. If remote branch advances mid-download, finish the originally pinned resource or fail clearly; do not mix revisions.
- One local native repo owner; use `RuntimeJobsService` tracked operations and current project-operation guards. Permit bounded read transfers concurrently only after proving the chosen backend is read-only and does not contend for native repo handles. Otherwise initially serialize safely and expose responsiveness tradeoffs.
- Define safe cancellation per phase. Read-only transfers can be canceled at verified boundaries; native mutation phases remain noncancelable unless proven safe. Project close/shutdown drains or invalidates requests and protects ongoing mutations.
- Timeouts, expired tokens, permission loss, 404, server errors, disk full, checksum mismatch and interrupted push have distinct outcomes. On ambiguous push success, verify the remote branch/commit before retrying; never create duplicate commits merely to retry upload.

## Storage Controls

Expose Download Selected/Filtered/All, make available offline/pin, and Remove Local Download actions with count/byte estimates where possible. Full mode pins selected revision content by policy; on-demand mode pins only explicit offline choices and active edits/resources.

Manual removal is allowed only for reproducible clean resources under a verified safe native/cache strategy. Protect unsaved edits, staged changes, unpushed/new local content, pinned resources, active canvas/SAM/export users, metadata needed for offline index recovery, and recovery journals. Check ownership before unlinking; prevent path traversal and symlink escape.

Account separately for working files, Visverity derivatives/temp files, and Oxen object/history storage. Deleting a visible file may not reclaim native object-store bytes. Report actual reclaimed space; native garbage collection is a separate supported operation, not an ad hoc recursive delete.

Switching On Demand -> Full is a tracked materialization job at the chosen revision; policy becomes fully ready only after completion. Full -> On Demand changes policy without deleting bytes; cleanup is a separate explicit safe action.

Automatic eviction, deduplication optimizations, virtual filesystems, and transparent disk-budget management are deferred.

## Security And Platform Requirements

Use HTTPS by default; self-hosted HTTP requires explicit awareness, with loopback development allowed under documented policy. Validate URL schemes/host/port, escape untrusted path components, reject traversal/symlink escapes and unsafe archive extraction, and never shell-interpolate repository strings.

Host-scoped auth must distinguish name/email identity from authorization, public reads from private/writable access, and read-only access from write permission. Reuse compatible Oxen credentials rather than introducing competing secret storage without need. Redact network/native output before showing details or writing logs.

Test custom hosts, ports, enterprise TLS expectations and expired credentials. Supported platforms remain Linux/macOS/Windows and packaged builds, not Linux-only CLI success. Use truthful phase/elapsed/byte progress; do not assume native APIs expose structured percentage progress.

## Implementation Phases And Dependencies

### Phase 0: Planning Document

- [x] Create this editable repository document with decision IDs, question register, evidence links, and phase acceptance criteria.
- [ ] Review recommendations and resolve technical gates before implementing their dependent behavior.

No runtime changes are part of this phase.

### Phase 1: Capability And Safety Spike

- [ ] Build disposable small remote repos with nested media, an annotated image, a proven-unannotated image, multiple revisions, branches, and intentional deletion.
- [ ] Probe selected installed/package client and test server versions: remote-mode exposure; filters; revision-specific listing/download/auth; missing-file status and stage-all; annotation-only commit; push content completeness; pull/checkout/discard; native storage growth; close/lock behavior; cancel/retry/ambiguous completion.
- [ ] Produce a capability matrix with actual signatures, disk/network measurements and exact outcomes.
- [ ] Choose storage candidate A/B only if invariants hold. If neither holds, return for design approval rather than ship unsafe sparse editing.
- [ ] Align development/Briefcase dependency floors based on evidence, not merely unversioned docs.

Dependencies: blocks writable on-demand design.

Acceptance: local edits can be committed and pushed without downloading unchanged dataset media, absent files never become accidental deletions, and pull/checkout preserve storage policy. Document any missing API/upstream requirement.

### Phase 2: Project Identity, Bootstrap, And Local Settings

- [ ] Define project recognition/version compatibility, local repository relationship/storage policy, revision/recovery state, local-only ignore rules and credential access.
- [ ] Implement remote bootstrap that validates/downloads metadata and atomically rehydrates the index before activation.
- [ ] Reject incompatible external layouts without source mutation, conversion, or a valid-looking empty project.
- [ ] Preserve existing local create/open behavior and support offline reopen.

Dependencies: phase 1's chosen native strategy. Manifest/settings schema design may proceed in parallel with the spike.

Acceptance: a metadata-only remote project lists the complete dataset after restart, has no silent empty index fallback, and local/legacy project tests still pass.

### Phase 3: Shared Resource And Availability Contracts

- [ ] Extend the existing dataset/provider/view boundary with explicit readiness, asynchronous resource requests, revision/generation keys, and errors without adding network I/O to index paging.
- [ ] Keep local provider behavior efficient and compatible.
- [ ] Add worker transport commands, typed outcomes and bounded/coalesced downloads with atomic writes.

Dependencies: phase 2; unit contract design can run in parallel with bootstrap work.

Acceptance: index paging makes zero media requests, duplicate resource requests coalesce, partial downloads never become visible, and cache absence is not deletion.

### Phase 4: Lazy Selected Media And Annotations

- [ ] Update `WorkspaceDatasetView.select_media`, selection/render orchestration, snapshot/readiness signals, image decode flow, annotation write guards and SAM integration.
- [ ] Implement stale request rejection, confirmed-absence handling, offline/retry and baseline-safe saves.
- [ ] Keep undo tied to logical item/revision, not transient download locations.

Dependencies: phase 3.

Acceptance: switching A -> B during fetch cannot render A on B; unfetched/failed annotations cannot be saved as empty; missing originals block inference but do not disappear from the list.

### Phase 5: Commit, Pull/Push, And Revision Recovery

- [ ] Extend the existing exclusive worker and `MainWindowController` commit/checkout job sequencing.
- [ ] Audit mutation paths and protect on-demand resources.
- [ ] Add upstream state, explicit sync, conflict blocking, metadata/index generation swap, failure journals and recovery UI.
- [ ] Ensure refresh never performs automatic remote mutations.

Dependencies: phases 2-4.

Acceptance: a real round trip with two workspaces preserves untouched remote media; concurrent metadata changes are blocked rather than silently overwritten; network failure/restart leaves a consistent or explicitly suspended/recoverable workspace.

### Phase 6: User-Facing Remote Entry Workflows

- [ ] Add Open source choice, Full/On Demand selection, recent-workspace persistence, unified New destination choice, attach/publish target configuration, private/default visibility and permissions checks.
- [ ] Keep dialogs/controllers narrow and use existing runtime job reporting.

Dependencies: phases 2 and 5 for complete writable paths; local/full-download UX work can parallel phases 3-4.

Acceptance: open existing remote, publish local, and create remote each survive a failed phase and retry without deleting data or duplicating remote repos/commits.

### Phase 7: Storage Management And Remaining Consumers

- [ ] Implement explicit downloads/pins/safe manual cleanup and mode switches.
- [ ] Adapt exporters, annotation batch operations, imports, discard, delete and undo to demand needed resources through the same boundary.
- [ ] Define bulk operations' fetch requirements; no silent skip of uncached rows.
- [ ] Bound transfer/decode memory and request queues.

Dependencies: phases 3-5; export/SAM/consumer inventory can run in parallel with phase 4.

Acceptance: export of selected uncached rows fetches needed inputs or fails explicitly; cleanup cannot remove dirty/unpushed/pinned/in-use content; actual disk savings are measurable.

### Phase 8: External Computer-Vision Import (Deferred)

Status: future work, not an initial-release milestone. Retain the phase number for reference; phase 9 does not depend on it.

- [ ] Design computer-vision discovery and content compatibility checks; exclude audio, NLP, and other non-vision workflows.
- [ ] Design an upfront wizard for dataset/task type, media locations, annotation formats, field/identifier/class mappings, coordinate conventions, and preview/validation.
- [ ] Provide explicit images-only import with warning and confirmation when annotations are unsupported.
- [ ] Add paginated revision-pinned source enumeration and materialize selected content into a new independent project, handling collisions/disk failures and provenance safely.
- [ ] Ensure the source remains unchanged and does not accidentally become the destination origin.

Dependencies when resumed: stable basic remote integration, existing import capabilities, and a separate review of the wizard and supported external schemas. Do not generalize the initial project bootstrap to accommodate this deferred workflow.

Future acceptance: source remains unchanged; destination opens/exports offline with source unavailable; mapped fields and annotation conversions are previewed and validated; images-only imports require informed confirmation; unsupported content and partial import failures are explicit.

### Phase 9: Release And Documentation

- [ ] Exercise compatible client/server/platform/package matrix, realistic metadata scale, disk and request accounting, offline behavior, shutdown/recovery and credential redaction.
- [ ] Update README/spec/changelog only for finalized behavior.
- [ ] Document local metadata footprint and limitations, and preserve the local-only regression suite.

Dependencies: phases 1-7 and their in-scope workflows. Deferred phase 8 is not a release dependency.

Acceptance: opening remote Visverity projects, publishing local projects, creating remote-backed projects, and full/on-demand storage have automated coverage plus real-server acceptance results; editable on-demand support passes phase-1 invariants in packaged builds too. External dataset discovery/import is not required for this release.

## Integration Points

| Existing File | Relevant Responsibility |
| --- | --- |
| [CODING_PHILOSOPHY.md](CODING_PHILOSOPHY.md) | MVC, narrow injection, reuse Qt signals and tracked operations; avoid unnecessary coordinator/service layers. |
| [pyproject.toml](pyproject.toml) | Client dependency/packaging version alignment. |
| [src/visverity/projects/project_controller.py](src/visverity/projects/project_controller.py) | `open_project_path`, `create_new_project`, `set_active_project`, `_activate_project` and lifecycle failure handling. |
| [src/visverity/projects/project.py](src/visverity/projects/project.py) | Project recognition/initialization, ignore rules, annotation path/load/save and index access. |
| [src/visverity/projects/project_index.py](src/visverity/projects/project_index.py) | Archive/rehydrate and network-free query inventory. |
| [src/visverity/projects/schema.py](src/visverity/projects/schema.py) | Versioned index schema; do not mix machine residency into archives. |
| [src/visverity/projects/index_archive_worker.py](src/visverity/projects/index_archive_worker.py) | Existing commit snapshot sequencing. |
| [src/visverity/projects/recent_projects_controller.py](src/visverity/projects/recent_projects_controller.py) | Reopen local workspaces with remote-aware labels, no secrets. |
| [src/visverity/dataset/domain.py](src/visverity/dataset/domain.py) | `DatasetMediaItem` and `DatasetAnnotationsSnapshot` revision/readiness contracts. |
| [src/visverity/dataset/workspace_dataset_protocols.py](src/visverity/dataset/workspace_dataset_protocols.py) | Resource access and provider/writer contracts. |
| [src/visverity/dataset/project_workspace_dataset_provider.py](src/visverity/dataset/project_workspace_dataset_provider.py) | Network-free pages and resource-aware media/annotation retrieval. |
| [src/visverity/dataset/project_workspace_dataset_writer.py](src/visverity/dataset/project_workspace_dataset_writer.py) | Safe annotation baselines, batch edits and explicit deletion semantics. |
| [src/visverity/dataset/workspace_dataset_view.py](src/visverity/dataset/workspace_dataset_view.py) | Selection, snapshots, suspension, asynchronous readiness and late-result rejection. |
| [src/visverity/annotation/image_loader.py](src/visverity/annotation/image_loader.py) | Local image decode and UI-thread `QPixmap` constraints. |
| [src/visverity/annotation/annotation_workflow_controller.py](src/visverity/annotation/annotation_workflow_controller.py) | Edit readiness and media/SAM entry points. |
| [src/visverity/oxen/oxen_process_worker.py](src/visverity/oxen/oxen_process_worker.py) | Exclusive repo operations; stage/stage-all/discard; remote commands and safety checks. |
| [src/visverity/oxen/oxen_manager.py](src/visverity/oxen/oxen_manager.py) | Queued process transport, capabilities, results and failure handling. |
| [src/visverity/oxen/oxen_types.py](src/visverity/oxen/oxen_types.py) | Typed remote status/resource/operation results where needed. |
| [src/visverity/oxen/oxen_controller.py](src/visverity/oxen/oxen_controller.py) | Explicit sync controls/status; preserve scoped controller ownership. |
| [src/visverity/oxen/discard_reconciler.py](src/visverity/oxen/discard_reconciler.py) | Restored-resource/index reconciliation without unfetched-empty assumptions. |
| [src/visverity/ui/main_window/main_window_controller.py](src/visverity/ui/main_window/main_window_controller.py) | Existing commit/checkout orchestration, image generation invalidation and recovery. |
| [src/visverity/ui/main_window/media_dock_controller.py](src/visverity/ui/main_window/media_dock_controller.py) | Availability display and media refresh integration. |
| [src/visverity/services/runtime_jobs.py](src/visverity/services/runtime_jobs.py) | Tracked jobs, progress, lifecycle shutdown and mutation exclusion. |
| [src/visverity/importers/import_wizard.py](src/visverity/importers/import_wizard.py) | Preserve current local import behavior; potential reuse for the deferred external computer-vision import wizard, not a new initial-release remote-source workflow. |
| [src/visverity/importers/base.py](src/visverity/importers/base.py) | Existing import archive/staging conventions for supported imports into the active Visverity project. |
| [src/visverity/exporters/export_controller.py](src/visverity/exporters/export_controller.py) | Bulk materialization preflight and explicit transfer failures. |

Introduce new resource/settings components only after phase 1 fixes their responsibilities; keep owning feature code together rather than precreating a broad framework.

## Verification Strategy

Planning research only: no application tests or remote runtime probes have been run for this plan. The checks below are implementation requirements, not completed verification.

Use existing tests/fixtures first; extend the owning test file unless a new integration fixture truly needs a separate home. Confirm the runner/environment with the project's available tooling during implementation.

Focused starting commands:

```bash
pytest tests/visverity/projects/test_project_controller.py tests/visverity/projects/test_project_index_archive.py
pytest tests/visverity/dataset/test_domain.py tests/visverity/dataset/test_provider_protocols.py tests/visverity/dataset/test_project_workspace_dataset_provider.py tests/visverity/dataset/test_project_workspace_dataset_writer.py tests/visverity/dataset/test_workspace_dataset_view.py
pytest tests/visverity/oxen/test_oxen_process_worker.py tests/visverity/oxen/test_oxen_manager_process.py
pytest tests/visverity/annotation/test_annotation_workflow_controller.py tests/visverity/test_runtime_jobs_cleanup.py tests/visverity/test_structural_guards.py
```

Then run relevant UI/export/import suites and full `tests/visverity` for release, using a supported headless Qt environment where required. Recompile touched Designer UI files through the existing Compile All PySide6 UI Files task; never hand-edit generated UI modules.

Mandatory scenarios:

1. Local create/open/commit/checkout/discard behavior unchanged with network unavailable.
2. Full/on-demand open against native remote project; complete inventory/count/filter results identical; on-demand bootstrap transfers metadata only and selected fetches remain bounded.
3. First open without SQLite correctly rehydrates metadata; missing/corrupt archives cannot create a valid-looking empty dataset.
4. Same path at two commits and two remotes never shares incorrect bytes/snapshots; branch advancing mid-request cannot mix revisions.
5. Unknown versus confirmed absent versus fetched-empty annotations; auth/network errors cannot save over unseen annotations; dirty annotations cannot be overwritten by read completion.
6. Selection race, project close, revision switch, and process restart invalidate old callbacks; no stale canvas or SAM state.
7. Stage-all/commit/push after sparse open preserves all untouched remote files without fetching them; explicit deletes still work; cache cleanup stages nothing.
8. Pull/checkout/discard at sparse revisions retain policy and index consistency; index rebuild failure yields recoverable suspension, not mixed data.
9. Two users modify different annotation files but shared CSV metadata/classes; divergence is detected and blocked without data loss or false automatic merge.
10. Offline reopen, cached edits/local commits, uncached failure/retry, full download and mode transitions, manual cleanup/pin/in-use protection.
11. Interrupted downloads/push/bootstrap, disk full, permission loss, malformed remote paths, symlink traversal, hash mismatch, token expiry and redacted diagnostics.
12. Opening a remote with an incompatible non-Visverity layout fails clearly without modifying the source or activating an empty project; existing supported local imports continue to work in remote-backed Visverity projects. External dataset import/wizard tests belong to deferred phase 8.
13. Export, batch annotation, undo/delete/discard and SAM do not silently skip remote-only inputs or block the UI during transfer.
14. Real-server fixtures with measured transferred bytes, object-store and workspace disk usage, request counts and bounded memory. API mocks alone do not prove native storage safety.
15. Linux/macOS/Windows and packaged client smoke tests; OxenHub/private repos and self-hosted compatible server with host-scoped credentials.

## Question Register

### Product Answers And Architecture Recommendations

The explicit product answers above are agreed. Architecture and exact UX choices below remain recommendations where noted.

| ID | Question | Answer Or Recommendation |
| --- | --- | --- |
| Q1 | Are local and remote separate project formats? | Recommended: no, one local-workspace model with independent remote connection and storage policy; exact manifest evolution gated by bootstrap needs. |
| Q2 | How determine source at load? | Recommended: explicit Open source choice; an existing folder uses saved policy and worker-reported repo configuration. Remote URL presence alone is insufficient. |
| Q3 | Separate remote-create option? | Proposed: a destination choice in shared New flow plus Open Remote and Publish actions; exact dialog composition remains reviewable. |
| Q4 | How lazy-load with the project index? | Recommended: keep complete local inventory metadata; fetch bytes only through explicit revision-aware resource requests, never during list queries. |
| Q5 | Annotation strategy? | Agreed: lazy alongside selected image. Required safeguard: known baseline before editing. |
| Q6 | Collaboration? | Agreed: explicit sync and conflict blocking, not realtime or automatic semantic merge. |
| Q7 | External datasets? | Agreed: defer import and its upfront dataset/field-mapping wizard. Future support is computer-vision-only, into a separate fully materialized self-contained project; images-only fallback requires explicit warning/confirmation. No source mutation/lazy cross-repo dependencies. |
| Q8 | Hosts/cache policy? | Agreed: OxenHub plus self-hosted; explicit downloads/manual cleanup first. |

### Technical Investigation Gates

These are not assumptions or questions deferred until production. Resolve them before implementing dependent behavior; record dated evidence and decisions here as the work progresses. T11 belongs solely to deferred phase 8 and does not block the initial release.

| ID | Question | Phase | Required Evidence |
| --- | --- | --- | --- |
| T1 | Which exact packaged client/server versions support safe remote mode and the required Python APIs? | 1 | Runtime signatures and real-server compatibility matrix. |
| T2 | Do native remote/subtree modes ignore unfetched resources for status/staging and preserve complete committed inventory? | 1 | Before/after hashes and native status, commit and server tree comparison. |
| T3 | Can annotation-only commit/push and pull/checkout operate without downloading unrelated contents or uploading missing native objects? | 1 | Network/disk counters and fresh full-clone verification. |
| T4 | How safely remove locally fetched files and reclaim actual disk without native deletion or object loss? | 1, 7 | Stage/status invariants and disk measurements. Disable cleanup until proven. |
| T5 | Are required remote mode/fetch/restore options available through supported Python APIs? If CLI is needed, can it be packaged and used without violating exclusive process ownership? | 1 | Verified transport and ownership behavior before strategy selection. |
| T6 | What metadata/thumbnail information is returned at a pinned revision, with which pagination/auth/error shapes? | 1, 3 | Fixtures including nested/non-ASCII paths and absent annotations. |
| T7 | What is the minimum project recognition/version marker and safe fallback for old remote repos and empty project commits? | 2 | Compatibility tests before bootstrap activation. |
| T8 | How large are metadata archives/index and native tree/history storage for representative datasets? | 1, 9 | Actual footprint and agreed UX/transfer expectations, not invented numeric targets. |
| T9 | What conflict signals/preflights and interrupted-push recovery are available without unsafe mutation/retry? | 1, 5 | Two-client races and ambiguous completion tests. |
| T10 | Which credentials API is compatible with current Oxen native clients and self-hosted deployments; which errors distinguish absent from unauthorized? | 1, 2 | Public/private/read-only permission tests and redaction checks. |
| T11 | For future computer-vision imports, which dataset/task types, media/annotation formats, and field/identifier/class/coordinate mappings can be supported, and when must dimensions be read from full bytes? | 8 (deferred) | Actual importer capabilities, representative mapping previews and explicit images-only confirmation; no promise of automatic arbitrary-format conversion. Not an initial-release gate. |
| T12 | Which operations can read-transfer concurrently without local repo lock contention/GIL blocking? | 1, 3 | Responsiveness/ownership probes before enabling concurrency. |

## Deliberate Exclusions

Initial-release exclusions: external dataset/category discovery, external schema conversion/import, and its dataset/field-mapping wizard. These are retained only as future computer-vision work in phase 8; the initial integration uses compatible Visverity project structures.

Other exclusions: audio, NLP, and other non-vision workflows; realtime collaboration; automatic annotation/CSV merges; force-push workflows; virtual filesystem mounts; diskless workspaces; lazy references to unrelated source repositories; automatic LRU eviction; remote-query replacement of the project index; custom native object-store garbage collection; and unrelated Oxen/UI refactoring. Changing these boundaries requires revisiting this plan.