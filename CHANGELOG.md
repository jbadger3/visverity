# Changelog

## Unreleased

### Fixed

- Preserve interrupted uncommitted-media discard intents and block stale edits
  when restored annotation files are missing.

### Added

- Add project/index schema 3 with persistent local pending annotation
  reconciliation markers and migrations from earlier versions.
- Add frozen index definitions and ordered project/index migrations, with
  transactional schema steps and resumable project upgrade checkpoints.
- Track which project-index tables may need a fresh CSV archive using persistent,
  transactional triggers and a compatible index-schema-2 upgrade.
- Add project-format-2 archive manifests, recoverable incremental CSV exports,
  explicit upgrade/recovery confirmation, and JSONL-validated index restoration.
- Offer an explicit open-time recovery choice for ambiguous interrupted media
  discards, preserving pending state when source files cannot be validated.
- Automate Linux and macOS releases, including signed and notarized macOS DMGs;
  keep Windows builds non-blocking and exclude Windows packages from releases.
- Bundle and surface application, Qt/PySide, ICU, and third-party license
  notices, with an inventory for dependency and model terms.
- Verify and publish versioned Qt and PySide source archives with release-
  specific links in the license viewer.
- Add release artifact verification and packaged Qt runtime smoke tests.

### Changed

- Use lightweight CSV archive checks for routine exports; retain full checksum
  verification for recovery and upgrades.
- Detect unsupported or unrecognized project indexes before writing or
  rebuilding them, and preserve newer-format projects in recent projects.
- License the public VisVerity core under MIT and update the About/license views.
- Remove unused Qt compositor components, developer tools, modules, and QML
  while preserving Wayland client support.
- Make Oxen versioning optional, require `.visverity` project descriptors, and
  rebuild missing indexes in a cancelable background task.

### Fixed

- Refresh class state after failed COCO imports, invalidate published snapshots,
  and sync annotation directories before clearing reconciliation markers.
- Protect stale annotation edits after incomplete COCO imports and snapshot
  refresh errors, and sync annotation removals before purging discarded media.
- Recover interrupted image deletions and allow reload of failed deletion undo.
- Clear the active annotation editing block when an empty project is selected.
- Preserve annotation undo/redo history and unsaved edits when a JSONL load
  fails before publication, until the file is repaired and annotations are reloaded.
- Reject conflicting COCO class IDs before import changes any files or metadata;
  preserve existing class colors, order, and custom metadata during import.
- Keep missing indexes available for CSV restoration after canceled or failed
  project opening; discover interrupted discard recovery without creating or
  upgrading an index.
- Allow tracked annotation deletions for tombstoned media to be discarded safely,
  including recovery across interrupted publication without masking missing files.

- Reset in-process annotation locks after fork to avoid inherited thread deadlocks.
- Avoid truncating existing annotation JSONL when preparing a save fails.
- Include index-only changes in Oxen checkout checks, stage matching project
  metadata together, and keep temporary recovery files out of tracking.
- Fail tests on unexpected message boxes instead of blocking for user input.
- Preserve dock visibility when the main window is hidden and restore saved
  visibility for all four docks without treating window hiding as a user action.

## 0.2.0

### Added

- Add opt-in performance tracing for inference, annotation loading, caching, and rendering.
- Cache CoreML compiled models and warn when SAM2 or SAM3 requires compilation.
- Route inference worker failure diagnostics through the shared JSON logger.
- Add opt-in packaged project and SAM smoke tests.

### Changed

- Use CoreML MLProgram with static shapes for SAM2 and SAM3 on macOS, with CPU
  fallback. SAM3's language encoder uses CPU only; other components use CPU and GPU.
- Speed up SAM and saved-mask rendering with foreground crops, batched raster
  jobs, parallel processing, and reduced copying and scanning.
- Use bilinear upsampling for SAM2 and mask-derived interpolation bounds for SAM3.
- Set the SAM3 review score minimum to 0.30; SAM2 retains its full range.
- Reset SAM3 text and pending inference with Escape and support up to 20
  positive or negative box prompts.
- Increase the model-loading timeout to five minutes, limit loading logs to
  failures, and show asynchronous inference errors in a dialog.
- Remove the unsupported synchronous SAM inference path.

### Fixed

- Return no SAM3 masks when no candidates pass the confidence threshold.
- Clear pending SAM previews and prompts from the annotation view and SAM dock when changing models.
- Ignore stale inference requests and cancellation or shutdown notifications.
- Launch packaging-aware Oxen and inference workers, preserving protocol
  channels and using the Windows bundled console interpreter.
- Render themed toolbar icons from SVG at the display resolution for sharper high-DPI icons.

## 0.1.2

### Changed

- Configured a disposable Oxen test identity for GitHub Actions.
- Switched development setup to uv, Ruff, and Pyright and added GitHub Actions checks.
- Raised the minimum Python version to 3.12.
- Documented Briefcase builds and application icon refresh.

### Fixed

- Fixed COCO export failing when assigning annotation IDs.
- Fixed Oxen user setup on fresh installations with no existing user configuration.
- Fixed Oxen discard reconciliation to rebuild class counts from typed annotations, including captions without class IDs.
- Fixed the macOS application icon background and ensured the Dock uses the bundled icon.

## 0.1.1

### Added

- Added SAM3 support and multi-mask SAM2/SAM3 review with selectable previews, sortable results, visibility controls, and score-threshold filtering.
- Added Oxen project version control with a commit graph, branch checkout and deletion, staging and unstaging, discard actions, detached-HEAD indicators, and merge-conflict guardrails.
- Added automatic working-tree status refresh and persistent Oxen tab layout.
- Added project and media queries, full-text search of imported COCO annotation classes, and project summary statistics.
- Added an application settings dialog, system-aware theming, and persistent dock layout and visibility.
- Added Colorcet class palettes, palette previews, and bulk class-color remapping.
- Added configurable bounding-box border width, dashed bounding boxes, and NumPy-based segmentation-mask borders.
- Added undoable media deletion and annotation visibility toggling with the space bar in select mode.
- Added an extension host and public APIs for UI actions, application state, services, signals, diagnostics, and background jobs.
- Added structured logging, crash capture, and diagnostic report export.
- Added a rounded gradient backdrop to generated macOS icons while retaining freeform Linux, Windows, and Qt icons.

### Changed

- Moved inference to a background process to keep the application responsive, with an adapter-based inference architecture.
- Moved Oxen repository operations into a managed background process and consolidated threaded work under the runtime-jobs service.
- Migrated the project index to DuckDB, with managed media storage, JSONL annotations, and project-index archiving and rehydration.
- Introduced typed annotation contracts and shared annotation codecs, plus swappable workspace dataset providers and writers.
- Split annotation tools, application services, and UI controllers into focused modules with signal-based coordination.
- Standardized user-facing terminology on "class" instead of "category" and refreshed toolbar icons and selection highlighting.

### Fixed

- Preserved unsaved annotations after save failures and added Save, Discard, and Cancel safeguards when closing the application.
- Fixed brush-stroke undo recording on mouse release and brush/eraser edits being lost when switching annotations.
- Fixed annotation decoding for images with non-square aspect ratios and removed the unwanted `images/` prefix from COCO export filenames.
- Avoided unnecessary class rewrites during project activation and improved import progress feedback.
- Fixed empty-project checkout, refreshed the Oxen graph after checkout, and protected project metadata from manual repository changes.
- Improved cleanup of annotation images, background jobs, Oxen worker locks, and SAM resources when closing projects, switching models, or exiting.

## 0.1.0

- Initial release
