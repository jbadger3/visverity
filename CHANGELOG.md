# Changelog

## Unreleased

### Added

- Build Briefcase release packages on `v*` tags for Linux, macOS, and Windows,
  with OS/architecture asset names and generated GitHub release notes.
  Successful platform builds are published independently of Windows failures.
- Start a third-party notices inventory for release license reviews.
- Include the pycocotools license in application packaging.
- Include NumPy licensing and Colorcet attribution in application packaging.
- Include the ICU 73.2 license and bundled third-party notices.
- Include the MIT application license and Qt/PySide LGPLv3 and GPLv3 texts in
  application resources.
- Add a Qt/PySide release artifact and source-evidence verifier.
- Attach verified Qt and PySide source archives to releases and link them in
  the license viewer.
- Build macOS releases as drag-to-Applications DMGs, signed and notarized with
  the configured Developer ID certificate and Apple notarization credentials.

### Changed

- Show the application icon in About and rename the license button to Licenses.
- Make Oxen dataset versioning optional and allow it to be enabled later.
- Require a versioned `.visverity` project marker; legacy `.slproj` and
  Oxen-only project formats are no longer supported.
- Rebuild missing or unreadable project indexes in a cancelable background task
  when opening a project.
- License the public VisVerity core under MIT.
- Exclude unused Qt Wayland Compositor components from Linux packages while
  retaining Wayland client support.
- Exclude unused Qt developer tools from Linux and macOS packages.
- Trim unused Qt modules, remove bundled QML assets, and add a packaged Qt
  runtime smoke test.

### Fixed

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
