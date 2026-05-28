# visverity

Cross platform computer vision labeling tool.

## Development setup

Install in editable mode so the CLI command is available:

```bash
python -m pip install -e .
```

## Regenerate Qt resources

Rebuild the generated Qt resource module after changing `src/visverity/resources/resources.qrc`
or any referenced icon files:

```bash
pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

This compiles the `.qrc` manifest into Python so Qt can resolve bundled paths like
`:/icons/undo.svg` at runtime.

## Run

Start the desktop app:

```bash
visverity
```

## Build a standalone executable (PyInstaller)

Build from the project root after installing dependencies:

```bash
python -m PyInstaller \
	--noconfirm \
	--clean \
	--windowed \
	--onefolder \
	--name VisVerity \
	--collect-data visverity \
	src/visverity/__main__.py
```

Output files are written to:

- `dist/visverity` (Linux/macOS)
- `dist/visverity.exe` (Windows)

Optional: for easier debugging during packaging, remove `--onefile` to produce a folder-based build in `dist/`.

### Debug Tracing

Enable trace logging for development with a CLI flag:

```bash
python -m visverity --debug-trace
```

You can also control this with an environment variable:

```bash
VISVERITY_DEBUG_TRACE=1 python -m visverity
```

## Current status

- Loads the main application window from `src/visverity/ui/main_window.ui`
- Package entry point is wired to `visverity.app:main`

## Refactor status

The refactor roadmap through Phase 6 is complete. Key structure changes:

- `AnnotationView` is now a thinner UI shell.
- Overlay rendering is handled by `src/visverity/ui/annotation_overlay_renderer.py`.
- Overlay item classes/helpers live in `src/visverity/ui/annotation_view_overlays.py`.
- Mode-specific input handling lives in `src/visverity/ui/annotation_view_modes.py`.
- Transient interaction state lives in `src/visverity/ui/annotation_interaction_context.py`.
- Brush/eraser/mask interaction workflows are coordinated by `src/visverity/ui/annotation_interaction_coordinator.py`.
- `AppServices` has been split with focused services under `src/visverity/services/`.

See `REFACTOR_ROADMAP.md` for metrics and phase logs.

## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```