"""Exercise the release workflow's cross-platform asset naming step."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import tomllib

import pytest


WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"


def test_briefcase_bundles_existing_license_notices() -> None:
    root = WORKFLOW.parents[2]
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    briefcase = config["tool"]["briefcase"]
    assert briefcase["license"] == config["project"]["license"] == "MIT"
    notices = {root / name for name in briefcase["license_files"]}
    assert notices == {root / "LICENSE", *(root / "src/visverity/licensing").iterdir()}
    assert all(notice.is_file() for notice in notices)
    assert "LICENSE" in briefcase["app"]["visverity"]["sources"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "LGPL-3.0-only.txt",
            "da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768",
        ),
        (
            "GPL-3.0-only.txt",
            "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
        ),
    ],
)
def test_qt_license_texts_match_upstream(name: str, expected: str) -> None:
    root = WORKFLOW.parents[2]
    content = (root / "src/visverity/licensing" / name).read_bytes()
    assert hashlib.sha256(content).hexdigest() == expected


def test_linux_cleanup_preserves_wayland_client(tmp_path: Path) -> None:
    root = WORKFLOW.parents[2]
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    cleanup_paths = config["tool"]["briefcase"]["app"]["visverity"]["linux"][
        "cleanup_paths"
    ]
    app = type("App", (), {"app_name": "visverity", "version": "0.2.0"})()
    qt = tmp_path / "visverity-0.2.0/usr/lib/visverity/app_packages/PySide6/Qt"
    removed = [
        qt / "lib/libQt6WaylandCompositor.so.6",
        qt / "lib/libQt6WaylandEglCompositorHwIntegration.so.6",
        qt / "plugins/wayland-graphics-integration-server",
        qt / "qml/QtWayland/Compositor",
    ]
    preserved = [
        qt / "lib/libQt6WaylandClient.so.6",
        qt / "plugins/platforms/libqwayland.so",
        qt / "plugins/wayland-graphics-integration-client",
        qt / "qml/QtWayland/Client",
    ]
    for item in removed + preserved:
        item.parent.mkdir(parents=True, exist_ok=True)
        item.touch()
    matched = {
        item
        for pattern in cleanup_paths
        for item in tmp_path.glob(pattern.format(app=app))
    }
    assert matched == set(removed)
    assert not matched.intersection(preserved)


@pytest.mark.parametrize(
    ("platform", "package_path", "applications"),
    [
        (
            "linux",
            "visverity-0.2.0/usr/lib/visverity/app_packages/PySide6",
            ("assistant", "designer", "linguist"),
        ),
        (
            "macOS",
            "VisVerity.app/Contents/Resources/app_packages/PySide6",
            ("Assistant.app", "Designer.app", "Linguist.app"),
        ),
    ],
)
def test_cleanup_removes_qt_tools_without_runtime(
    tmp_path: Path, platform: str, package_path: str, applications: tuple[str, ...]
) -> None:
    root = WORKFLOW.parents[2]
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    cleanup_paths = config["tool"]["briefcase"]["app"]["visverity"][platform][
        "cleanup_paths"
    ]
    app = type(
        "App",
        (),
        {"app_name": "visverity", "formal_name": "VisVerity", "version": "0.2.0"},
    )()
    package = tmp_path / package_path
    package.mkdir(parents=True)
    removed = {package / name for name in applications}
    removed.update(
        package / name
        for name in ("lrelease", "lupdate", "qmlformat", "qmllint", "qmlls", "svgtoqml")
    )
    removed.update(
        package / "Qt/libexec" / name
        for name in (
            "qmlcachegen",
            "qmlimportscanner",
            "qmltyperegistrar",
            "rcc",
            "uic",
        )
    )
    for item in removed:
        item.parent.mkdir(parents=True, exist_ok=True)
        if item.suffix == ".app":
            item.mkdir()
        else:
            item.touch()
    runtime = package / "QtCore.abi3.so"
    runtime.touch()
    matched = {
        item
        for pattern in cleanup_paths
        for item in tmp_path.glob(pattern.format(app=app))
    }
    assert matched == removed
    assert runtime not in matched


@pytest.fixture
def asset_script() -> str:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    script = workflow.split("        shell: python\n        run: |\n", 1)[1]
    return textwrap.dedent(script.split("      - name:", 1)[0])


@pytest.mark.parametrize(
    ("runner_os", "runner_arch", "extension", "expected"),
    [
        ("Linux", "X64", ".deb", "visverity-linux-x64.deb"),
        ("Windows", "X64", ".zip", "visverity-windows-x64.zip"),
        ("macOS", "ARM64", ".zip", "visverity-macos-arm64.zip"),
        ("macOS", "X64", ".zip", "visverity-macos-x64.zip"),
    ],
)
def test_release_asset_name(
    asset_script: str,
    tmp_path: Path,
    runner_os: str,
    runner_arch: str,
    extension: str,
    expected: str,
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / f"VisVerity-0.2.0{extension}").write_bytes(b"packaged application")
    result = subprocess.run(
        [sys.executable, "-c", asset_script],
        cwd=tmp_path,
        env={**os.environ, "RUNNER_OS": runner_os, "RUNNER_ARCH": runner_arch},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assets = list((tmp_path / "release").iterdir())
    assert [asset.name for asset in assets] == [expected]
    assert assets[0].read_bytes() == b"packaged application"


@pytest.mark.parametrize("package_count", [0, 2])
def test_release_asset_requires_exactly_one_package(
    asset_script: str, tmp_path: Path, package_count: int
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    for index in range(package_count):
        (dist / f"VisVerity-{index}.zip").write_bytes(b"package")
    result = subprocess.run(
        [sys.executable, "-c", asset_script],
        cwd=tmp_path,
        env={**os.environ, "RUNNER_OS": "macOS", "RUNNER_ARCH": "ARM64"},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "Expected one .zip package" in result.stderr
    assert not (tmp_path / "release").exists()


def test_public_release_waits_for_build_verification() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    build_job = workflow.split("  build:\n", 1)[1].split("\n  release:\n", 1)[0]
    release_job = workflow.split("  release:\n", 1)[1]

    assert "needs: build" in release_job
    assert "Create release after verification" in release_job
    assert "Verify Qt release artifact" in build_job
    assert "continue-on-error: ${{ matrix.os == 'windows-latest' }}" in workflow
    assert build_job.index("Verify Qt release artifact") < build_job.index(
        "Upload candidate package"
    )
    assert "if: runner.os != 'Windows'" in build_job
