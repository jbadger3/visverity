"""Exercise the release workflow's cross-platform asset naming step."""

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
    notices = {root / name for name in briefcase["license-files"]}
    assert notices == set((root / "src/visverity/licensing").iterdir())
    assert all(notice.is_file() for notice in notices)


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
