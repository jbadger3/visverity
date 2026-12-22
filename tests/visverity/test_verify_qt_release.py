"""Exercise Qt release artifact and source drift checks."""

import csv
import hashlib
from io import BytesIO
import json
from pathlib import Path
import runpy
import struct
import subprocess
import tarfile
import tomllib
from typing import Any
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/verify_qt_release.py"


@pytest.fixture
def verifier() -> dict[str, Any]:
    return runpy.run_path(str(SCRIPT))


@pytest.fixture(params=["linux", "macos"])
def artifact_case(
    tmp_path: Path, request: pytest.FixtureRequest, verifier: dict[str, Any]
) -> tuple[Path, str, dict[str, Any], Path]:
    platform = request.param
    artifact = tmp_path / ("VisVerity.app" if platform == "macos" else "linux")
    launcher_path = (
        "Contents/MacOS/VisVerity" if platform == "macos" else "usr/bin/visverity"
    )
    launcher = artifact / launcher_path
    launcher.parent.mkdir(parents=True)
    if platform == "macos":
        launcher.write_bytes(struct.pack("<II", 0xFEEDFACF, 0x0100000C) + b"\x00" * 24)
    else:
        launcher.write_bytes(
            b"\x7fELF\x02\x01\x01" + b"\x00" * 11 + struct.pack("<H", 62) + b"\x00" * 44
        )
    root = (
        artifact / "Contents/Resources"
        if platform == "macos"
        else artifact / "usr/lib/visverity"
    )
    app = root / "app"
    packages = root / "app_packages"
    pyside = packages / "PySide6"
    (pyside / "Qt/lib").mkdir(parents=True)
    (pyside / "Qt/lib/libQt6Core.so.6").write_bytes(b"qt core")
    (pyside / "QtCore.abi3.so").write_bytes(b"binding")
    (packages / "shiboken6").mkdir()
    (packages / "shiboken6/Shiboken.abi3.so").write_bytes(b"shiboken")
    (app / "visverity/licensing").mkdir(parents=True)
    (app / "visverity/app.py").write_text("from PySide6 import QtWidgets\n")
    (app / "LICENSE").write_bytes(b"application license")
    (app / "visverity/licensing/qt_pyside_notice.txt").write_bytes(b"qt notice")
    tag = "cp310-abi3-example"
    wheel = f"Wheel-Version: 1.0\nTag: {tag}\n".encode()
    settings: dict[str, Any] = {
        "launcher_path": launcher_path,
        "launcher_architectures": ["arm64" if platform == "macos" else "x86_64"],
        "wheel_tag": tag,
        "wheel_metadata_sha256": hashlib.sha256(wheel).hexdigest(),
        "required_paths": ["PySide6/QtCore.abi3.so", "shiboken6/Shiboken.abi3.so"],
        "forbidden_paths": ["designer*", "Qt/lib/libQt6Quick*.so*"],
    }
    for key, stem, prefix in (
        ("pyside", "pyside6_essentials", "PySide6/"),
        ("shiboken", "shiboken6", "shiboken6/"),
    ):
        dist = packages / f"{stem}-6.12.0.dist-info"
        dist.mkdir()
        metadata = f"Name: {stem}\nVersion: 6.12.0\n".encode()
        (dist / "METADATA").write_bytes(metadata)
        (dist / "WHEEL").write_bytes(wheel)
        with (dist / "RECORD").open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerow([prefix + "file", "sha256=example", "10"])
        settings[key] = {
            "metadata_sha256": hashlib.sha256(metadata).hexdigest(),
            "record_sha256": verifier["record_fingerprint"](dist / "RECORD", prefix),
        }
    other_dist = packages / "numpy-2.5.5.dist-info"
    other_dist.mkdir()
    (other_dist / "METADATA").write_text("Name: numpy\nVersion: 2.5.5\nLicense: BSD\n")
    (other_dist / "licenses").mkdir()
    (other_dist / "licenses/LICENSE.txt").write_text("numpy license")
    settings["license_trees"] = {
        "numpy-2.5.5.dist-info/licenses": verifier["license_tree_fingerprint"](
            other_dist / "licenses"
        )
    }
    entries, digest = verifier["distribution_metadata_inventory"](packages)
    settings["distribution_count"] = len(entries)
    settings["distribution_metadata_sha256"] = digest
    paths = verifier["qt_native_paths"](pyside)
    settings["qt_native_count"] = len(paths)
    settings["qt_native_paths_sha256"] = verifier["native_fingerprint"](paths)
    if platform == "linux":
        settings["qt_native_bytes_sha256"] = verifier["native_content_fingerprint"](
            pyside, paths
        )
        settings["required_hashes"] = {
            "shiboken6/Shiboken.abi3.so": hashlib.sha256(b"shiboken").hexdigest()
        }
    manifest = {
        "pyside_version": "6.12.0",
        "shiboken_version": "6.12.0",
        "forbidden_qt_imports": ["PySide6.QtQuick"],
        "platforms": {platform: settings},
        "notices": {
            "LICENSE": hashlib.sha256(b"application license").hexdigest(),
            "visverity/licensing/qt_pyside_notice.txt": hashlib.sha256(
                b"qt notice"
            ).hexdigest(),
        },
    }
    return artifact, platform, manifest, packages


def test_artifact_baseline_matches(
    artifact_case: tuple[Path, str, dict[str, Any], Path],
    verifier: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact, platform, manifest, _ = artifact_case
    if platform == "macos":
        monkeypatch.setitem(
            verifier["verify_artifact"].__globals__,
            "verify_macos_signature",
            lambda _: None,
        )
    assert verifier["verify_artifact"](artifact, platform, manifest) == []


@pytest.mark.parametrize(
    "source",
    [
        "import PySide6.QtQuick\n",
        "from PySide6.QtQuick import QQuickView\n",
        "from PySide6 import QtQuick\n",
    ],
)
def test_removed_qt_module_import_is_rejected(
    artifact_case: tuple[Path, str, dict[str, Any], Path],
    verifier: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    artifact, platform, manifest, _packages = artifact_case
    app, _ = verifier["artifact_paths"](artifact, platform)
    (app / "visverity/app.py").write_text(source, encoding="utf-8")
    if platform == "macos":
        monkeypatch.setitem(
            verifier["verify_artifact"].__globals__,
            "verify_macos_signature",
            lambda _: None,
        )

    errors = verifier["verify_artifact"](artifact, platform, manifest)
    assert any(
        "application imports removed Qt module PySide6.QtQuick" in error
        for error in errors
    )


def test_record_fingerprint_ignores_generated_entries(
    tmp_path: Path, verifier: dict[str, Any]
) -> None:
    record = tmp_path / "RECORD"
    record.write_text("PySide6/module.py,sha256=stable,10\n")
    baseline = verifier["record_fingerprint"](record, "PySide6/")
    record.write_text(
        "PySide6/module.py,sha256=stable,10\n"
        "PySide6/__pycache__/module.cpython-312.pyc,,\n"
        "../../bin/pyside6-uic,sha256=build-specific,20\n"
    )
    assert verifier["record_fingerprint"](record, "PySide6/") == baseline


def test_license_tree_rejects_symlink(tmp_path: Path, verifier: dict[str, Any]) -> None:
    tree = tmp_path / "licenses"
    tree.mkdir()
    (tree / "LICENSE").symlink_to(tmp_path / "outside")
    with pytest.raises(verifier["VerificationError"], match="unexpected symlink"):
        verifier["license_tree_fingerprint"](tree)


def test_macos_zip_requires_ditto_and_one_app(
    tmp_path: Path, verifier: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "application.zip"
    archive.touch()
    unpack = verifier["unpack_artifact"]
    monkeypatch.setattr(verifier["shutil"], "which", lambda name: None)
    with pytest.raises(verifier["VerificationError"], match="requires ditto"):
        with unpack(archive, "macos"):
            pass
    monkeypatch.setattr(verifier["shutil"], "which", lambda name: "/usr/bin/ditto")

    def fake_extract(command: list[str], **kwargs: Any) -> None:
        (Path(command[-1]) / "VisVerity.app").mkdir()

    monkeypatch.setattr(verifier["subprocess"], "run", fake_extract)
    with unpack(archive, "macos") as app:
        assert app.name == "VisVerity.app"
        assert app.is_dir()


def test_macos_dmg_is_mounted_and_detached(
    tmp_path: Path, verifier: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "application.dmg"
    image.touch()
    commands: list[list[str]] = []
    monkeypatch.setattr(verifier["shutil"], "which", lambda _: "/usr/bin/hdiutil")

    def fake_hdiutil(command: list[str], **kwargs: Any) -> None:
        commands.append(command)
        if command[1] == "attach":
            (Path(command[command.index("-mountpoint") + 1]) / "VisVerity.app").mkdir()

    monkeypatch.setattr(verifier["subprocess"], "run", fake_hdiutil)
    with verifier["unpack_artifact"](image, "macos") as app:
        assert app.name == "VisVerity.app"
        assert app.is_dir()

    assert commands[0][:3] == ["hdiutil", "attach", "-nobrowse"]
    assert commands[1] == ["hdiutil", "detach", str(app.parent), "-force"]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("notice", "missing or changed notice"),
        ("tool", "forbidden Qt component"),
        ("forbidden-glob", "forbidden Qt component"),
        ("module", "Qt native inventory changed"),
        ("metadata", "missing or changed pyside6_essentials METADATA"),
        ("record", "missing or changed pyside6_essentials package RECORD"),
        ("runtime", "missing runtime path"),
        ("architecture", "unsupported executable format"),
        ("dependency", "bundled distribution metadata changed"),
        ("license-tree", "license tree missing or changed"),
        ("libexec", "unexpected Qt libexec file"),
        ("executable", "unexpected Qt executable"),
        ("application", "unexpected Qt application bundle"),
    ],
)
def test_artifact_drift_is_rejected(
    artifact_case: tuple[Path, str, dict[str, Any], Path],
    verifier: dict[str, Any],
    change: str,
    expected: str,
) -> None:
    artifact, platform, manifest, packages = artifact_case
    app, _ = verifier["artifact_paths"](artifact, platform)
    if change == "notice":
        (app / "LICENSE").write_bytes(b"changed")
    elif change == "tool":
        (packages / "PySide6/designer").touch()
    elif change == "forbidden-glob":
        (packages / "PySide6/Qt/lib/libQt6QuickControls2.so.6").touch()
    elif change == "module":
        (packages / "PySide6/Qt/lib/libQt6Extra.so.6").touch()
    elif change == "metadata":
        (packages / "pyside6_essentials-6.12.0.dist-info/METADATA").write_text(
            "Name: pyside6_essentials\nVersion: 6.12.0\nLicense: changed\n"
        )
    elif change == "record":
        (packages / "pyside6_essentials-6.12.0.dist-info/RECORD").write_text("changed")
    elif change == "runtime":
        (packages / "shiboken6/Shiboken.abi3.so").unlink()
    elif change == "architecture":
        (artifact / manifest["platforms"][platform]["launcher_path"]).write_bytes(
            b"invalid"
        )
    elif change == "dependency":
        (packages / "numpy-2.5.5.dist-info/METADATA").write_text(
            "Name: numpy\nVersion: 2.5.5\nLicense: changed\n"
        )
    elif change == "license-tree":
        (packages / "numpy-2.5.5.dist-info/licenses/LICENSE.txt").write_text("changed")
    elif change == "libexec":
        target = packages / "PySide6/Qt/libexec/new-tool"
        target.parent.mkdir(parents=True)
        target.touch()
    elif change == "executable":
        target = packages / "PySide6/new-tool"
        target.touch(mode=0o755)
    elif change == "application":
        (packages / "PySide6/NewTool.app").mkdir()
    errors = verifier["verify_artifact"](artifact, platform, manifest)
    assert any(expected in error for error in errors)


def test_linux_binary_changes_are_rejected(
    artifact_case: tuple[Path, str, dict[str, Any], Path], verifier: dict[str, Any]
) -> None:
    artifact, platform, manifest, packages = artifact_case
    if platform != "linux":
        pytest.skip("macOS binaries require a signing-aware comparison")
    (packages / "PySide6/Qt/lib/libQt6Core.so.6").write_bytes(b"modified qt")
    errors = verifier["verify_artifact"](artifact, platform, manifest)
    assert any("Qt native binary contents changed" in error for error in errors)


def test_lockfile_wheel_drift_is_rejected(
    tmp_path: Path, verifier: dict[str, Any]
) -> None:
    manifest = tomllib.loads((ROOT / "scripts/qt_source_manifest.toml").read_text())
    assert verifier["verify_lock"](manifest, "linux", ROOT / "uv.lock") == []
    assert verifier["verify_lock"](manifest, "linux", ROOT / "uv.lock", "arm64") == []
    assert verifier["verify_lock"](manifest, "macos", ROOT / "uv.lock", "arm64") == []
    original = manifest["platforms"]["linux"]["pyside"]["wheel_sha256"]
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text((ROOT / "uv.lock").read_text().replace(original, "0" * 64))
    assert "locked wheel identity changed: pyside6-essentials" in verifier[
        "verify_lock"
    ](manifest, "linux", lockfile)


def test_packaged_release_source_links_match_build(
    artifact_case: tuple[Path, str, dict[str, Any], Path],
    verifier: dict[str, Any],
    tmp_path: Path,
) -> None:
    artifact, platform, _manifest, _packages = artifact_case
    app, _packages = verifier["artifact_paths"](artifact, platform)
    bundled = app / "visverity/licensing/qt_release_sources.json"
    bundled.parent.mkdir(parents=True, exist_ok=True)
    expected = tmp_path / "release_links.json"
    expected.write_text('{"qt-everywhere": "https://example.com"}')
    check = verifier["verify_release_source_links"]
    assert check(artifact, platform, expected) == [
        "missing release-specific source links"
    ]
    bundled.write_bytes(expected.read_bytes())
    assert check(artifact, platform, expected) == []
    bundled.write_text("{}")
    assert check(artifact, platform, expected) == [
        "packaged release-specific source links differ from build"
    ]


def test_source_archive_hash_and_build_paths(
    tmp_path: Path, verifier: dict[str, Any]
) -> None:
    archive = tmp_path / "source.tar.xz"
    with tarfile.open(archive, "w:xz") as tar:
        for name in ("source/setup.py", "source/build/tool.py"):
            content = b"source"
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            tar.addfile(entry, BytesIO(content))
    source = {
        "name": "example",
        "url": "https://example.invalid/source.tar.xz",
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "archive_root": "source",
        "required_paths": ["setup.py", "build/tool.py"],
        "required_text": {"setup.py": ["source"]},
        "required_file_sha256": {
            "build/tool.py": hashlib.sha256(b"source").hexdigest()
        },
    }
    manifest = {"sources": [source]}
    assert verifier["verify_sources"](manifest, tmp_path) == []
    source["required_file_sha256"]["build/tool.py"] = "0" * 64
    assert any(
        "source file checksum changed" in error
        for error in verifier["verify_sources"](manifest, tmp_path)
    )
    source["required_text"]["setup.py"] = ["changed revision"]
    assert any(
        "source content changed" in error
        for error in verifier["verify_sources"](manifest, tmp_path)
    )
    source["required_paths"].append("missing.patch")
    assert any(
        "missing.patch" in error
        for error in verifier["verify_sources"](manifest, tmp_path)
    )
    archive.write_bytes(b"changed")
    assert any(
        "checksum changed" in error
        for error in verifier["verify_sources"](manifest, tmp_path)
    )


def test_source_fetch_preserves_existing_files(
    tmp_path: Path, verifier: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"source archive"
    source = {
        "name": "example",
        "url": "https://example.invalid/source.tar.xz",
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    monkeypatch.setitem(
        verifier["fetch_archive"].__globals__,
        "urlopen",
        lambda *args, **kwargs: BytesIO(payload),
    )
    target = verifier["fetch_archive"](source, tmp_path)
    assert target.read_bytes() == payload
    target.write_bytes(b"existing user file")
    assert verifier["fetch_archive"](source, tmp_path) == target
    assert target.read_bytes() == b"existing user file"


def test_wheel_archive_hashes_and_records(
    artifact_case: tuple[Path, str, dict[str, Any], Path],
    verifier: dict[str, Any],
    tmp_path: Path,
) -> None:
    _, platform, manifest, packages = artifact_case
    settings = manifest["platforms"][platform]
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    for key, stem in (("pyside", "pyside6_essentials"), ("shiboken", "shiboken6")):
        metadata_dir = f"{stem}-6.12.0.dist-info"
        archive = wheel_dir / f"{stem}.whl"
        with zipfile.ZipFile(archive, "w") as wheel:
            for name in ("METADATA", "WHEEL", "RECORD"):
                wheel.writestr(
                    f"{metadata_dir}/{name}",
                    (packages / metadata_dir / name).read_bytes(),
                )
        settings[key]["wheel_url"] = f"https://example.invalid/{archive.name}"
        settings[key]["wheel_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert verifier["verify_wheels"](manifest, platform, wheel_dir) == []
    pyside_archive = wheel_dir / "pyside6_essentials.whl"
    metadata_dir = "pyside6_essentials-6.12.0.dist-info"
    with zipfile.ZipFile(pyside_archive, "w") as wheel:
        for name in ("METADATA", "WHEEL"):
            wheel.writestr(
                f"{metadata_dir}/{name}", (packages / metadata_dir / name).read_bytes()
            )
        wheel.writestr(f"{metadata_dir}/RECORD", "PySide6/file,sha256=changed,10\n")
    settings["pyside"]["wheel_sha256"] = hashlib.sha256(
        pyside_archive.read_bytes()
    ).hexdigest()
    assert any(
        "RECORD differs" in error
        for error in verifier["verify_wheels"](manifest, platform, wheel_dir)
    )
    (wheel_dir / "shiboken6.whl").write_bytes(b"changed")
    assert any(
        "wheel archive checksum changed" in error
        for error in verifier["verify_wheels"](manifest, platform, wheel_dir)
    )


def test_binary_architectures_reject_unknown_and_truncated_headers(
    tmp_path: Path, verifier: dict[str, Any]
) -> None:
    binary = tmp_path / "launcher"
    binary.write_bytes(
        b"\x7fELF\x02\x01\x01" + b"\x00" * 11 + struct.pack("<H", 183) + b"\x00" * 44
    )
    assert verifier["binary_architectures"](binary) == {"arm64"}
    binary.write_bytes(
        b"\xca\xfe\xba\xbe"
        + struct.pack(">I", 2)
        + struct.pack(">IIIII", 0x01000007, 0, 0, 0, 0)
        + struct.pack(">IIIII", 0x0100000C, 0, 0, 0, 0)
    )
    assert verifier["binary_architectures"](binary) == {"x86_64", "arm64"}
    binary.write_bytes(b"\xca\xfe\xba\xbe" + struct.pack(">I", 2))
    with pytest.raises(verifier["VerificationError"], match="invalid Mach-O"):
        verifier["binary_architectures"](binary)


def test_unverified_source_fails_closed(
    tmp_path: Path,
    verifier: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    main = verifier["main"]
    monkeypatch.setitem(main.__globals__, "verify_lock", lambda *args: [])
    monkeypatch.setitem(main.__globals__, "verify_artifact", lambda *args: [])
    manifest_path = tmp_path / "unverified-manifest.toml"
    manifest_text = (ROOT / "scripts/qt_source_manifest.toml").read_text(
        encoding="utf-8"
    )
    manifest_path.write_text(
        manifest_text.replace(
            'corresponding_source_status = "verified"',
            'corresponding_source_status = "unverified"',
        ),
        encoding="utf-8",
    )
    args = [
        "--platform",
        "linux",
        "--artifact",
        str(tmp_path),
        "--manifest",
        str(manifest_path),
    ]
    assert main(args) == 1
    assert (
        "corresponding source and wheel build provenance remain unverified"
        in capsys.readouterr().err
    )
    assert main([*args, "--allow-unverified-source"]) == 0
    assert "source archives were not checked" in capsys.readouterr().err
    monkeypatch.setitem(
        main.__globals__,
        "verify_sources",
        lambda *args: ["source archive checksum changed"],
    )
    assert (
        main([*args, "--source-dir", str(tmp_path), "--allow-unverified-source"]) == 1
    )
    assert "source archive checksum changed" in capsys.readouterr().err
    assert main([*args, "--sbom-output", str(tmp_path / "inside.json")]) == 1
    assert "SBOM output must not modify the artifact" in capsys.readouterr().err


def test_macos_signature_verification_passes(
    tmp_path: Path,
    verifier: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(verifier["shutil"], "which", lambda _: "/usr/bin/codesign")
    monkeypatch.setattr(verifier["subprocess"], "run", run)

    assert verifier["verify_macos_signature"](tmp_path / "VisVerity.app") is None
    assert commands == [
        [
            "/usr/bin/codesign",
            "--verify",
            "--deep",
            "--strict",
            "--verbose=2",
            str(tmp_path / "VisVerity.app"),
        ]
    ]


def test_macos_signature_verification_fails_closed(
    tmp_path: Path,
    verifier: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, command, stderr="invalid signature")

    monkeypatch.setattr(verifier["shutil"], "which", lambda _: "/usr/bin/codesign")
    monkeypatch.setattr(verifier["subprocess"], "run", run)

    result = verifier["verify_macos_signature"](tmp_path / "VisVerity.app")
    assert result is not None
    assert "invalid signature" in result


def test_sbom_mismatch_does_not_create_report(
    tmp_path: Path, verifier: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    packages = tmp_path / "packages"
    metadata = packages / "demo-1.0.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n"
    )
    output = tmp_path / "sbom.json"

    def fake_run(command: list[str], **kwargs: Any) -> None:
        Path(command[-1]).write_text(json.dumps({"components": []}))

    monkeypatch.setattr(verifier["subprocess"], "run", fake_run)
    with pytest.raises(verifier["VerificationError"], match="SBOM mismatch"):
        verifier["generate_sbom"](packages, output, ROOT / "pyproject.toml")
    assert not output.exists()
    output.write_text("existing report")
    with pytest.raises(
        verifier["VerificationError"], match="SBOM output already exists"
    ):
        verifier["generate_sbom"](packages, output, ROOT / "pyproject.toml")
    assert output.read_text() == "existing report"
