"""Exercise the release workflow's cross-platform asset naming step."""

import hashlib
from importlib.metadata import distribution
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import textwrap
import tomllib

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"
ROOT = WORKFLOW.parents[2]


def test_briefcase_bundles_existing_license_notices() -> None:
    root = WORKFLOW.parents[2]
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    briefcase = config["tool"]["briefcase"]
    assert briefcase["license"] == config["project"]["license"] == "MIT"
    notices = {root / name for name in briefcase["license_files"]}
    assert notices == {root / "LICENSE", *(root / "src/visverity/licensing").iterdir()}
    assert all(notice.is_file() for notice in notices)
    assert "LICENSE" in briefcase["app"]["visverity"]["sources"]


def test_release_manifest_matches_bundled_notice_files() -> None:
    root = WORKFLOW.parents[2]
    manifest = tomllib.loads((root / "scripts/qt_source_manifest.toml").read_text())
    for relative, expected in manifest["notices"].items():
        notice = root / relative if relative == "LICENSE" else root / "src" / relative
        assert hashlib.sha256(notice.read_bytes()).hexdigest() == expected


def test_hotcoco_bundled_notice_matches_runtime_license_files() -> None:
    hotcoco = distribution("hotcoco")
    assert hotcoco.version == "1.6.1"
    files = {str(file): file for file in hotcoco.files or ()}
    mit_path = next(
        file
        for name, file in files.items()
        if name.endswith(".dist-info/licenses/LICENSE")
    )
    font_path = next(
        file
        for name, file in files.items()
        if name.endswith("_fonts/LICENSE-IBMPlexSans.txt")
    )
    bundled = (ROOT / "src/visverity/licensing/hotcoco_license.txt").read_text(
        encoding="utf-8"
    )

    def normalized(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.splitlines())

    normalized_bundled = normalized(bundled)
    assert (
        normalized(hotcoco.locate_file(mit_path).read_text(encoding="utf-8"))
        in normalized_bundled
    )
    assert (
        normalized(hotcoco.locate_file(font_path).read_text(encoding="utf-8"))
        in normalized_bundled
    )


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
        (
            "icu_license.txt",
            "f3005e195ff74d8812cc1f182a1c446fab678d70a10e3dada497585befee5416",
        ),
    ],
)
def test_qt_license_texts_match_upstream(name: str, expected: str) -> None:
    root = WORKFLOW.parents[2]
    content = (root / "src/visverity/licensing" / name).read_bytes()
    assert hashlib.sha256(content).hexdigest() == expected


# Bundled versions that intentionally differ from uv.lock, with the reason.
LOCK_EXCEPTIONS = {
    # 2.x declares Requires-Python <3.12; uv ignores that bound, pip does not.
    "pyqtdarktheme": ("2.1.0", "0.1.7"),
}


def _build_constraints() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in (ROOT / "build-constraints.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, separator, version = line.partition("==")
        assert separator and name and version, f"constraint must be exact: {line}"
        key = canonicalize_name(name)
        assert key not in pins, f"duplicate constraint: {name}"
        pins[key] = version
    return pins


def test_briefcase_installs_with_build_constraints() -> None:
    briefcase = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"][
        "briefcase"
    ]
    app = briefcase["app"]["visverity"]
    assert app["requirement_installer_args"] == [
        "--constraint",
        "./build-constraints.txt",
    ]
    # Platform settings replace, rather than extend, installer arguments.
    for platform, settings in app.items():
        if isinstance(settings, dict):
            assert "requirement_installer_args" not in settings, platform


def test_build_constraints_pin_every_bundled_requirement() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    app = config["tool"]["briefcase"]["app"]["visverity"]
    requirements = [
        *config["project"]["dependencies"],
        *app["requires"],
        *app["macOS"]["requires"],
        *app["linux"]["requires"],
    ]
    pins = _build_constraints()
    for text in requirements:
        requirement = Requirement(text)
        if requirement.marker and "win32" in str(requirement.marker):
            continue  # Windows builds are not released.
        name = canonicalize_name(requirement.name)
        assert name in pins, f"{requirement.name} is bundled but not pinned"
        assert requirement.specifier.contains(pins[name], prereleases=True), (
            f"pinned {name}=={pins[name]} does not satisfy {text}"
        )


def test_build_constraints_match_uv_lock() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    locked = {
        canonicalize_name(package["name"]): package["version"]
        for package in lock["package"]
    }
    for name, version in _build_constraints().items():
        if name in LOCK_EXCEPTIONS:
            assert (locked.get(name), version) == LOCK_EXCEPTIONS[name], (
                f"update or remove the {name} lock exception"
            )
            continue
        assert locked.get(name) == version, (
            f"{name}: uv.lock has {locked.get(name)}, build-constraints.txt "
            f"pins {version}"
        )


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
        qt / "qml",
    ]
    preserved = [
        qt / "lib/libQt6WaylandClient.so.6",
        qt / "plugins/platforms/libqwayland.so",
        qt / "plugins/wayland-graphics-integration-client",
    ]
    for item in removed[:-1] + preserved:
        item.parent.mkdir(parents=True, exist_ok=True)
        item.touch()
    qml_tree = qt / "qml"
    (qml_tree / "QtCore").mkdir(parents=True)
    (qml_tree / "QtCore/qmldir").touch()
    (qml_tree / "QtWayland/Client").mkdir(parents=True)
    (qml_tree / "QtWayland/Client/qmldir").touch()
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
    ("runner_os", "runner_arch", "ubuntu_version", "extension", "expected"),
    [
        ("Linux", "X64", "24.04", ".deb", "visverity-0.3.0-ubuntu24.04-amd64.deb"),
        ("Linux", "ARM64", "24.04", ".deb", "visverity-0.3.0-ubuntu24.04-arm64.deb"),
        ("Linux", "X64", "26.04", ".deb", "visverity-0.3.0-ubuntu26.04-amd64.deb"),
        ("Linux", "ARM64", "26.04", ".deb", "visverity-0.3.0-ubuntu26.04-arm64.deb"),
        ("Windows", "X64", "26.04", ".zip", "visverity-0.3.0-windows-x64.zip"),
        ("macOS", "ARM64", "26.04", ".dmg", "visverity-0.3.0-macos-arm64.dmg"),
        ("macOS", "X64", "26.04", ".dmg", "visverity-0.3.0-macos-x64.dmg"),
    ],
)
def test_release_asset_name(
    asset_script: str,
    tmp_path: Path,
    runner_os: str,
    runner_arch: str,
    ubuntu_version: str,
    extension: str,
    expected: str,
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / f"VisVerity-0.2.0{extension}").write_bytes(b"packaged application")
    os_release = tmp_path / "os-release"
    os_release.write_text(f'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="{ubuntu_version}"\n')
    result = subprocess.run(
        [sys.executable, "-c", asset_script],
        cwd=tmp_path,
        env={
            **os.environ,
            "RUNNER_OS": runner_os,
            "RUNNER_ARCH": runner_arch,
            "GITHUB_REF_NAME": "v0.3.0",
            "OS_RELEASE_FILE": str(os_release),
        },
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
        (dist / f"VisVerity-{index}.dmg").write_bytes(b"package")
    result = subprocess.run(
        [sys.executable, "-c", asset_script],
        cwd=tmp_path,
        env={
            **os.environ,
            "RUNNER_OS": "macOS",
            "RUNNER_ARCH": "ARM64",
            "GITHUB_REF_NAME": "v0.3.0",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "Expected one .dmg package" in result.stderr
    assert not (tmp_path / "release").exists()


def _write_release_notes(
    tmp_path: Path, assets: list[str]
) -> subprocess.CompletedProcess[str]:
    directory = tmp_path / "release-assets"
    directory.mkdir()
    for name in assets:
        (directory / name).write_bytes(b"asset")
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/write_release_notes.py"),
            "--directory",
            str(directory),
            "--repository",
            "jbadger3/visverity",
            "--tag",
            "v0.3.0",
            "--output",
            str(tmp_path / "notes.md"),
        ],
        capture_output=True,
        text=True,
    )


def test_release_notes_group_installers_before_third_party_sources(
    tmp_path: Path,
) -> None:
    result = _write_release_notes(
        tmp_path,
        [
            "pyside-setup-everywhere-src-6.12.0.tar.xz",
            "qt-everywhere-src-6.12.0.tar.xz",
            "visverity-0.3.0-macos-arm64.dmg",
            "visverity-0.3.0-ubuntu24.04-amd64.deb",
            "visverity-0.3.0-ubuntu24.04-arm64.deb",
            "visverity-0.3.0-ubuntu26.04-amd64.deb",
            "visverity-0.3.0-ubuntu26.04-arm64.deb",
        ],
    )

    assert result.returncode == 0, result.stderr
    notes = (tmp_path / "notes.md").read_text(encoding="utf-8")
    installers, sources = notes.split("### Third-party source code", 1)
    base = "https://github.com/jbadger3/visverity/releases/download/v0.3.0"
    assert (
        "| macOS (Apple Silicon) | [`visverity-0.3.0-macos-arm64.dmg`]"
        f"({base}/visverity-0.3.0-macos-arm64.dmg) |"
    ) in installers
    for version in ("24.04", "26.04"):
        assert (
            f"| Ubuntu {version} (x86-64) | "
            f"[`visverity-0.3.0-ubuntu{version}-amd64.deb`]"
        ) in installers
        assert (
            f"| Ubuntu {version} (ARM64) | "
            f"[`visverity-0.3.0-ubuntu{version}-arm64.deb`]"
        ) in installers
    assert "| Ubuntu 26.04 (x86-64) | [`visverity-0.3.0-ubuntu26.04-amd64.deb`]" in (
        installers
    )
    assert "| Ubuntu 26.04 (ARM64) | [`visverity-0.3.0-ubuntu26.04-arm64.deb`]" in (
        installers
    )
    assert "| Qt | [`qt-everywhere-src-6.12.0.tar.xz`]" in sources
    assert "| PySide6 / Shiboken6 | [`pyside-setup-everywhere-src-6.12.0" in sources
    assert ".tar.xz" not in installers


@pytest.mark.parametrize(
    ("asset", "error"),
    [
        ("visverity-0.2.0-macos-arm64.dmg", "does not match release tag v0.3.0"),
        ("visverity-linux-x64.deb", "unrecognised release asset"),
        ("evidence.cdx.json", "unrecognised release asset"),
    ],
)
def test_release_notes_reject_unexpected_assets(
    tmp_path: Path, asset: str, error: str
) -> None:
    result = _write_release_notes(
        tmp_path, ["visverity-0.3.0-ubuntu24.04-amd64.deb", asset]
    )

    assert result.returncode == 1
    assert error in result.stderr
    assert not (tmp_path / "notes.md").exists()


def test_public_release_waits_for_build_verification() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    build_job = workflow.split("  build:\n", 1)[1].split("\n  release:\n", 1)[0]
    release_job = workflow.split("  release:\n", 1)[1]

    assert "needs: build" in release_job
    assert "Prepare verified Qt source archives" in release_job
    assert (
        "prepare_qt_release_sources.py --directory release-assets --fetch"
        in release_job
    )
    assert (
        release_job.index("Prepare verified Qt source archives")
        < release_job.index("Write release download notes")
        < release_job.index("Upload release assets to draft")
        < release_job.index("Publish release after asset upload")
    )
    assert "body_path: ${{ runner.temp }}/release-downloads.md" in release_job
    assert "draft: true" in release_job
    assert "Verify Qt release artifact" in build_job
    assert "Smoke-test packaged Qt runtime" in build_job
    assert "/usr/bin/python3 scripts/smoke_test_qt_deb.py" in build_job
    assert "continue-on-error: ${{ matrix.os == 'windows-latest' }}" in workflow
    # Linux system packages need runners matching each target system Python.
    assert "- os: ubuntu-24.04" in build_job
    assert "- os: ubuntu-24.04-arm" in build_job
    assert "- os: ubuntu-26.04" in build_job
    assert "- os: ubuntu-26.04-arm" in build_job
    assert build_job.count("python: '3.12'") == 4
    assert build_job.count("python: '3.14'") == 2
    assert build_job.index("Smoke-test packaged Qt runtime") < build_job.index(
        "Verify Qt release artifact"
    )
    assert '--architecture "$architecture"' in build_job
    assert build_job.index("Verify Qt release artifact") < build_job.index(
        "Upload candidate package"
    )
    package_upload = build_job.split("- name: Upload candidate package", 1)[1].split(
        "- name:", 1
    )[0]
    assert "if: always() && runner.os != 'Windows'" in package_upload
    assert "name: package-${{ matrix.os }}-${{ runner.arch }}" in build_job
    assert "name: evidence-${{ matrix.os }}-${{ runner.arch }}" in build_job
    assert "if: runner.os != 'Windows'" in build_job
    assert build_job.index("Embed release-specific Qt source links") < build_job.index(
        "Create application"
    )


def test_release_workflow_signs_and_notarizes_macos() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    build_job = workflow.split("  build:\n", 1)[1].split("\n  release:\n", 1)[0]

    for secret in (
        "MACOS_CERT_P12_BASE64",
        "MACOS_CERT_PASSWORD",
        "MACOS_KEYCHAIN_PASSWORD",
        "APPLE_ID",
        "APPLE_APP_SPECIFIC_PASSWORD",
        "APPLE_TEAM_ID",
        "MACOS_SIGNING_IDENTITY",
    ):
        assert f"secrets.{secret}" in build_job

    assert "package-options: -p dmg" in build_job
    assert "package-options: -p zip --adhoc-sign --no-notarize" not in build_job
    assert 'xcrun notarytool store-credentials "$profile"' in build_job
    assert '--identity "$MACOS_SIGNING_IDENTITY"' in build_job
    assert "xcrun stapler validate" in build_job
    assert "spctl --assess --type execute" in build_job
    assert "security delete-keychain" in build_job
    assert build_job.index("Configure macOS signing credentials") < build_job.index(
        "Sign and notarize macOS application"
    )
    assert build_job.index("Sign and notarize macOS application") < build_job.index(
        "Verify macOS signing and notarization"
    )


@pytest.mark.parametrize("failure", [None, "missing", "modified", "unreviewed"])
def test_prepare_release_sources(tmp_path: Path, failure: str | None) -> None:
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    source_entries = []
    for name in ("qt-everywhere", "pyside-setup"):
        archive = archive_dir / f"{name}.tar.xz"
        with tarfile.open(archive, "w:xz") as tar:
            content = b"verified source"
            entry = tarfile.TarInfo(f"{name}/source.txt")
            entry.size = len(content)
            tar.addfile(entry, BytesIO(content))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        source_entries.append(
            f'[[sources]]\nname = "{name}"\n'
            f'url = "https://example.invalid/{archive.name}"\n'
            f'sha256 = "{digest}"\narchive_root = "{name}"\n'
            'required_paths = ["source.txt"]\n'
        )
        if name == "qt-everywhere" and failure == "missing":
            archive.unlink()
        elif name == "qt-everywhere" and failure == "modified":
            archive.write_bytes(b"modified")
    manifest = tmp_path / "manifest.toml"
    source_status = "unverified" if failure == "unreviewed" else "verified"
    manifest.write_text(
        f'schema_version = 1\ncorresponding_source_status = "{source_status}"\n'
        + "\n".join(source_entries),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            str(WORKFLOW.parents[2] / "scripts/prepare_qt_release_sources.py"),
            "--directory",
            str(archive_dir),
            "--manifest",
            str(manifest),
        ],
        capture_output=True,
        text=True,
    )
    if failure is None:
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("Verified release source:") == 2
    else:
        assert result.returncode != 0
        assert "ERROR:" in result.stderr


def test_generate_release_source_links(tmp_path: Path) -> None:
    output = tmp_path / "qt_release_sources.json"
    command = [
        sys.executable,
        str(WORKFLOW.parents[2] / "scripts/prepare_qt_release_sources.py"),
        "--links-output",
        str(output),
        "--repository",
        "example/visverity",
        "--tag",
        "v0.2.0",
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    links = json.loads(output.read_text(encoding="utf-8"))
    assert links == {
        "pyside-setup": "https://github.com/example/visverity/releases/download/v0.2.0/pyside-setup-everywhere-src-6.12.0.tar.xz",
        "qt-everywhere": "https://github.com/example/visverity/releases/download/v0.2.0/qt-everywhere-src-6.12.0.tar.xz",
    }
    assert subprocess.run(command, capture_output=True).returncode != 0
