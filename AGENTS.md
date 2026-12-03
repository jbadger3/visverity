# VisVerity Contributor Guide

VisVerity is a cross-platform desktop computer-vision labeling tool built with Python 3.12+, PySide6, and ONNX Runtime.

## Project Map

- `src/visverity/` contains the application; features generally live in focused packages such as `annotation/`, `projects/`, `dataset/`, `importers/`, `exporters/`, and `services/`.
- `src/visverity/ui/` contains Qt UI sources and generated modules. Edit `.ui` and resource source files, not generated Python modules.
- `tests/` contains the pytest suite.

## Setup and Checks

- Install: `uv sync --locked --extra dev --python 3.12`
- Run: `uv run --no-sync visverity`
- Test: `uv run --no-sync python -m pytest`
- Lint: `uv run --no-sync ruff check`
- Format: `uv run --no-sync ruff format`
- Type-check: `uv run --no-sync pyright`

Run focused tests while iterating, then the full test suite for behavior changes.

## Architecture and Conventions

- Keep modules focused and UI controllers scoped to their feature. Prefer Qt signals and slots for cross-controller coordination.
- Keep Qt widget work on the main thread. Extensions must use the facades provided by `ExtensionContext`, not host window or widget internals.
- Oxen dataset tracking is optional. Project creation and use must not require an Oxen repository or Oxen user configuration unless the operation explicitly enables or uses tracking.
- Follow existing typing and Ruff conventions. Add or update tests for behavior changes.
- Regenerate generated UI/resources from their sources; do not hand-edit generated files. Commands are in `.github/copilot-instructions.md`.
- Record notable changes in `CHANGELOG.md`. Keep `README.md` focused on end-user setup and usage; update it only when requested.
