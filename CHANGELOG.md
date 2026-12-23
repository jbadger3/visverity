# Changelog

## Unreleased

### Added

- Add additional support for Ubuntu 24.04 ARM64 as well as Ubuntu 26.04 x86-64 and ARM64
- Add model input preprocessing specifications, serializable model manifests,
  and worker-side model inspection APIs for inference extensions.
- Allow extensions to add top-level menus to the application.

### Changed

### Fixed

- Avoid annotation cache callbacks after their Qt objects have been destroyed.
- Detect VisVerity Pro bundles when launching packaged background workers.
- Make image wheel zoom proportional to scroll movement and correct its
  direction for macOS natural scrolling.

## 0.4.0

### Added

- Create and manage colored file tags from the Files tab or context menu,
  with searchable choices, automatic assignment saving, and undo/redo.
- Open recently used datasets from the Open toolbar dropdown.
- Filter files by annotation type, class, tags, split, and deletion state using
  searchable, removable filter rows. All conditions must match, with each
  class/type pair matching the same annotation.
- Show matching and total file counts; views including deleted files show
  only the matching count.
- Browse and restore deleted files without losing their annotations.
- Import raw images and COCO datasets as linked or copied files, choose a
  dataset split, and relink moved image folders.

### Changed

- Rename the core collection, index, state, and lifecycle controller types to
  dataset terminology and move the model, index, and controller into the
  existing dataset package.
- Rename collection UI, APIs, worker payloads, and the local index to dataset
  terminology. Recent datasets use a new settings key; old entries are not
  migrated or deleted.
- Break compatibility with project formats 1–3. New folders use dataset format
  4; older project folders and their earlier Oxen revisions are not opened or
  migrated. Preserve a full backup, including SQLite, before changing versions.
- Make file browsing and filtering more responsive, with clearer controls,
  color-coded class/tag choices, and consistent toolbar spacing.
- Improve COCO import speed, progress reporting, and validation. Support
  combined segmentation/keypoints, uncompressed masks, and boxes without
  segmentation while preserving compatible keypoint definitions.
- Reimport files as separate samples without changing existing or deleted
  samples. Deleted files remain restorable and are excluded from active counts
  and exports.
- Hide archived-class annotations by default, with an option to show them.
  Exclude archived classes from filters, class-name search, and exports.
- Export a single COCO task from all active files or the current filtered view,
  optionally omit unannotated images, derive boxes from segmentation, and copy
  linked images. Show export progress and a final summary.
- Show inference model preparation, loading, and activity in the status bar.
- Make release downloads easier to identify by version and platform.
- Earlier development projects using schema-3 indexes or archives, or the
  previous per-sample import layout, are incompatible with this version.

### Fixed

- Keep background workers alive until their run methods return, avoiding
  premature Qt object destruction.
- Update Linux and macOS release verification inventories for Hotcoco.
- Keep copied-media annotations in their import directories when image paths
  cannot yet be resolved, including during Windows imports.
- Retry temporarily locked inference output cleanup and report persistent
  cleanup failures.
- Preserve tag undo/redo history after invalid edits and when deleting and
  recreating tags with the same name.
- Protect unreadable annotation files from accidental overwrites, show clear
  warnings for unavailable images, and improve missing/legacy annotation recovery.
- Preserve annotation counts and later class edits when archiving classes or
  undoing archive changes.
- Prevent annotation undo/redo from affecting the wrong image and save active
  brush edits before closing or switching datasets.
- Fix Windows dataset export/recovery, background processing failures, settings
  dialog sizing, and the macOS About menu.

## 0.3.0

### Added

- Browse Oxen history read-only. Checking out an individual commit, or opening a
  project that is already on one, rebuilds the local index from that commit's
  metadata without changing tracked files. Switch to a branch to resume editing.
- Show an amber read-only banner above the annotation workspace explaining why
  editing is unavailable. All edits are blocked while read-only; viewing,
  export, and select mode (without geometry changes) remain available.
- Introduce project format 2 with recoverable incremental CSV archives and
  JSONL-validated index restoration. Older projects open read-only until you
  accept the update, using the banner's "Update Project…" button or the prompt
  shown when opening.
- Automate signed macOS releases with artifact verification and
  packaged Qt runtime smoke tests.
- Bundle and show application and third-party license notices, and publish
  matching Qt and PySide source archives with each release.

### Changed

- Commit and discard Oxen changes for the whole project, including index-only
  metadata changes. Pending changes must be resolved before switching revisions.
- Check out branch tips selected in Oxen history as named branches.
- Temporarily disable Oxen branch merging until conflict resolution is
  supported (#54).
- Save annotations atomically and offer Retry or Close Project when a save fails.
- Make Oxen versioning optional, require `.visverity` project descriptors, and
  rebuild missing indexes in a cancelable background task.
- Default COCO exports to the home directory, outside the project folder.
- Refuse to modify projects created by newer VisVerity versions.
- License the public VisVerity core under MIT.
- Reduce package size by removing unused Qt components.
- Pin every bundled dependency for reproducible release builds, matching the
  development lockfile, and build Linux packages on Ubuntu 24.04.

### Fixed

- Prevent revision-switch confirmation button labels from being clipped.
- Preserve dock visibility when the main window is hidden.
- Dock visibility bug that would occasionally lead to a blank window on app launch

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
