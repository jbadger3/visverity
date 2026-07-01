"""Structural guard tests for architecture stability during refactors.

These tests are intentionally lightweight and non-behavioral. They guard
high-level structure constraints that can regress silently while functional
tests still pass.
"""

from __future__ import annotations

from pathlib import Path
import re


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src" / "visverity"


def _all_source_files() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


# -----------------------------------------------------------------------------
# Circular import workaround guard
# Keep local circular workaround imports from increasing over the recorded
# baseline while refactor slices are in progress.
# -----------------------------------------------------------------------------

def test_local_circular_workaround_count_does_not_increase() -> None:
    marker = "# local import to avoid circular dep"
    count = sum(path.read_text(encoding="utf-8").count(marker) for path in _all_source_files())
    assert count <= 16, f"Circular workaround count regressed: expected <= 16, got {count}"


# -----------------------------------------------------------------------------
# Composition root import guard
# Only the package entrypoint should import visverity.app directly.
# -----------------------------------------------------------------------------

def test_only_entrypoint_imports_visverity_app() -> None:
    disallowed_imports: list[str] = []
    pattern = re.compile(r"^\s*(from\s+visverity\.app\s+import\s+|import\s+visverity\.app\b)")

    for path in _all_source_files():
        if path == SRC_ROOT / "__main__.py":
            continue
        text = path.read_text(encoding="utf-8")
        if any(pattern.search(line) for line in text.splitlines()):
            disallowed_imports.append(str(path.relative_to(REPO_ROOT)))

    assert disallowed_imports == [], (
        "Only src/visverity/__main__.py should import visverity.app directly; "
        f"found in: {disallowed_imports}"
    )


# -----------------------------------------------------------------------------
# Window private-state containment guard
# Keep dynamic window._... runtime state from spreading while AppServices
# migration is underway.
# -----------------------------------------------------------------------------

def test_window_private_state_usage_is_contained() -> None:
    pattern = re.compile(r"\bwindow\._[A-Za-z0-9_]+")
    occurrences: list[str] = []

    for path in _all_source_files():
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                rel_path = path.relative_to(REPO_ROOT)
                occurrences.append(f"{rel_path}:{line_no}")

    assert occurrences == ["src/visverity/app.py:82"], (
        "window private-state usage changed; expected single known occurrence in "
        f"src/visverity/app.py:82, got: {occurrences}"
    )


# -----------------------------------------------------------------------------
# Toolbar wiring surface guard
# Keep a single canonical toolbar wiring module.
# -----------------------------------------------------------------------------

def test_toolbar_icons_surface_is_single_canonical_module() -> None:
    toolbar_dir = SRC_ROOT / "ui" / "main_window" / "toolbar"
    legacy_toolbar_module = toolbar_dir / "toolbar.py"
    typo_toolbar_controller_module = toolbar_dir / "toollbar_controller.py"
    assert not legacy_toolbar_module.exists(), (
        "Legacy toolbar module reintroduced. Use "
        "src/visverity/resources/toolbar_icons.py as canonical toolbar icon surface."
    )
    assert not typo_toolbar_controller_module.exists(), (
        "Typo toolbar controller module reintroduced. Use "
        "src/visverity/ui/main_window/toolbar_controller.py as canonical controller module."
    )

    disallowed_imports: list[str] = []
    pattern = re.compile(
        r"^\s*(from\s+visverity\.ui\.main_window\.toolbar\s+import\s+toolbar\b|"
        r"import\s+visverity\.ui\.main_window\.toolbar\.toolbar\b|"
        r"from\s+visverity\.ui\.main_window\.toolbar\s+import\s+toolbar_wiring\b|"
        r"import\s+visverity\.ui\.main_window\.toolbar\.toolbar_wiring\b|"
        r"from\s+visverity\.ui\.main_window\.toolbar\.toolbar_controller\s+import\s+|"
        r"import\s+visverity\.ui\.main_window\.toolbar\.toolbar_controller\b|"
        r"from\s+visverity\.ui\.main_window\.toolbar\.toollbar_controller\s+import\s+|"
        r"import\s+visverity\.ui\.main_window\.toolbar\.toollbar_controller\b)"
    )

    for path in _all_source_files():
        text = path.read_text(encoding="utf-8")
        if any(pattern.search(line) for line in text.splitlines()):
            disallowed_imports.append(str(path.relative_to(REPO_ROOT)))

    assert disallowed_imports == [], (
        "Disallowed imports of legacy toolbar module found; use "
        "visverity.resources.toolbar_icons instead. "
        f"Found in: {disallowed_imports}"
    )
