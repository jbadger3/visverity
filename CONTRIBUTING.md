# Contributing to VisVerity

Thanks for helping improve VisVerity! The dev stack is as follows:

- Python 3.12+
- uv for dependency and environment management
- PySide6 for the GUI
- Briefcase for packaging and deployment

## Community

Treat everyone with kindness and courtesy. Keep discussions respectful and feedback constructive, focusing on ideas and code rather than people.

## Get Started

Install the development dependencies with [uv](https://docs.astral.sh/uv/):

```sh
uv sync --locked --extra dev --python 3.12
```

Run the application with `uv run --no-sync visverity`. See [AGENTS.md](AGENTS.md) for the project layout, architecture conventions, and complete development commands.

## Development Workflow

- Keep changes focused and follow the patterns used by the surrounding code.
- Add or update tests for behavior changes. Run focused tests while iterating, then the full suite with `uv run --no-sync python -m pytest` before submitting.
- For Python changes, run `uv run --no-sync ruff check` and `uv run --no-sync pyright`; format with `uv run --no-sync ruff format`.
- For Qt UI or resource changes, edit the source files and regenerate their generated Python modules. Do not edit generated files by hand.
- Add notable user-facing changes to the `Unreleased` section of `CHANGELOG.md`.

## Pull Requests

Describe the change and its user impact, list the checks you ran, and call out any known gaps. Keep documentation changes focused on the behavior or workflow being changed.
