# Changelog

## Unreleased

### Fixed

- Select packaging-aware Oxen and inference worker executables instead of launching another application window; preserve child protocol channels and inference session metadata.
- Retain the Windows bundled console interpreter for background workers and add opt-in packaged project/SAM smoke tests.

## Unreleased

### Changed

- Use the available CoreML ONNX Runtime provider for SAM2 and SAM3 on macOS, with CPU fallback.
- Configured CoreML to use MLProgram with static input shapes for SAM3 (CPU and GPU for the image encoder, CPU only for the language encoder) and NeuralNetwork for SAM2, with execution inside ONNX control-flow subgraphs disabled.
- Increased model loading timeout to five minutes and limited SAM loading logs to failures.
- Reset SAM3 text and pending inference with Escape; retain and display up to 20 positive or negative box prompts while preserving SAM2's single-box behavior.
- Show asynchronous SAM inference errors in a popup dialog instead of only a temporary status-bar message; ignore stale requests, cancellation, and shutdown notifications.
- Select packaging-aware Oxen and inference worker executables instead of launching another application window; preserve child protocol channels and inference session metadata.
- Retain the Windows bundled console interpreter for background workers and add opt-in packaged project/SAM smoke tests.

### Added

- Added persistent CoreML model compilation caching alongside downloaded model data
  and a macOS SAM3 first-load compilation notice.
- Inference worker failure diagnostics now use the shared JSON logger over stderr.

### Fixed

- Clear pending SAM previews and prompts from the annotation view and SAM dock when changing models.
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
