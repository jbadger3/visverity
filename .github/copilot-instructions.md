# Copilot Instructions for VisVerity

VisVerity is a cross-platform desktop computer vision labeling tool (Python >= 3.12, PySide6, ONNX Runtime, pycocotools, polars, orjson).

## Layout

- `src/visverity/` – application code (`src` layout)
  - `annotation/` – annotation views, workflow controller, `shared/` helpers, `tool_handlers/` (bbox, brush, eraser, pan/zoom, polygon, SAM, select)
  - `app_support/` – logging, crash capture, paths, GPU runtime, diagnostics
  - `dataset/` – dataset providers/writers and protocols
  - `exporters/` – export controller/wizard and formats (e.g. COCO)
  - `extensions/api/` – public extension API
  - `services/` – focused app services (split out of `AppServices`)
  - `ui/` – Qt Designer `.ui` files and generated modules
  - `resources/` – `.qrc`, icons, generated `resources_rc.py`
- `tests/` – pytest suite

## Commands

- Install (editable): `uv sync --locked --extra dev --python 3.12`
- Run: `uv run --no-sync visverity` (add `--debug-trace` or `VISVERITY_DEBUG_TRACE=1` for trace logging)
- Test: `uv run --no-sync python -m pytest`
- Lint: `uv run --no-sync ruff check`
- Format: `uv run --no-sync ruff format`
- Type-check: `uv run --no-sync pyright`
- Regenerate resources after editing `resources.qrc` or icons:
  `uv run --no-sync pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py`
- Regenerate main window after editing the `.ui`:
  `uv run --no-sync pyside6-uic src/visverity/ui/main_window/main_window.ui -o src/visverity/ui/main_window/ui_main_window.py`

Do not hand-edit generated files (`resources_rc.py`, `ui_main_window.py`); change the source and regenerate.

## Code style

- Format with Ruff.
- Type hints on all function signatures, attributes, and non-obvious variables. Code is type-checked in VS Code (pydantic-aware); keep it clean under pyright (tests are excluded).
- Google-style docstrings (`Args:`, `Returns:`, `Raises:`) for public modules, classes, and functions.
- Prefer `orjson` for JSON and `polars` for tabular data, consistent with existing dependencies.

## Architecture rules

- **Prefer Qt signals/slots over passing callables around.** Define `Signal`s on `QObject` subclasses and connect to them instead of injecting callback functions.
- Extensions must use only the facades on `ExtensionContext` (`context.ui`, `context.state`, `context.services`). Never depend on `QMainWindow` or Qt widget internals from extension code; the host binds the Qt implementation and passes protocol-shaped facades.
- Keep modules focused and avoid circular imports; don't add import-order workarounds.
- Keep Qt UI work on the main thread.
- Icons come from Phosphor Icons; add new ones to `resources.qrc`.

## Testing

- Add or update pytest tests in `tests/` for behavior changes.
- Run `uv run --no-sync python -m pytest` before finishing.

## Housekeeping

- Add notable changes under "Unreleased" in `CHANGELOG.md`.
- Keep README.md concise and focused on GitHub visitors: what VisVerity
  does, installation, and getting started.
- Do not update README.md unless explicitly requested.
- Record notable changes in CHANGELOG.md. Put detailed technical or
  operational documentation in docs/ when appropriate.
- Packaging uses Briefcase (`[tool.briefcase]` in `pyproject.toml`); platform-specific ONNX runtime packages differ per OS (macOS `onnxruntime`, Windows `onnxruntime-directml`; Linux GPU runtime is managed separately). Keep dependency lists in `project.dependencies` and `tool.briefcase` in sync where appropriate.
