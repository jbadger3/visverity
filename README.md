# visverity

Cross platform computer vision labeling tool.

## Development setup

Install in editable mode so the CLI command is available:

```bash
python -m pip install -e .
```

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

## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```