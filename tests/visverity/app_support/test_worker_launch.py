import os
from importlib.metadata import PackageNotFoundError
from pathlib import Path
import plistlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from visverity.app_support import worker_launch as launch


MODULE = "visverity.oxen.oxen_process_worker"


def bundle(monkeypatch, tmp_path, platform):
    root = tmp_path / "bundle with spaces"
    app = root / "app"
    packages = root / "app_packages"
    packages.mkdir(parents=True)
    app.mkdir()
    monkeypatch.setattr(
        launch, "__file__", str(app / "visverity/app_support/worker_launch.py")
    )
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "executable", "")
    monkeypatch.setattr(
        launch,
        "distribution",
        lambda name: SimpleNamespace(read_text=lambda filename: "briefcase\n"),
    )
    return root, app, packages


def test_development_command_and_child_only_environment(monkeypatch):
    monkeypatch.setenv("BRIEFCASE_MAIN_MODULE", "tests")
    monkeypatch.setenv("BRIEFCASE_DEBUG", "1")
    monkeypatch.setenv("VISVERITY_INFERENCE_PROCESS_TOKEN", "existing-token")
    executable, arguments, environment = launch.build_worker_launch_config(MODULE)
    assert executable == sys.executable
    assert arguments == ("-u", "-m", MODULE)
    assert not environment.contains("BRIEFCASE_MAIN_MODULE")
    assert not environment.contains("BRIEFCASE_DEBUG")
    assert environment.value("PYTHONUNBUFFERED") == "1"
    assert environment.value("VISVERITY_INFERENCE_PROCESS_TOKEN") == "existing-token"
    assert os.environ["BRIEFCASE_MAIN_MODULE"] == "tests"
    assert os.environ["BRIEFCASE_DEBUG"] == "1"


def test_macos_uses_bundle_launcher_not_sys_executable(monkeypatch, tmp_path):
    root, _, _ = bundle(monkeypatch, tmp_path, "darwin")
    # app and app_packages reside in Contents/Resources on macOS.
    contents = root.parent
    expected_executable = contents / "MacOS" / "VisVerity"
    expected_executable.parent.mkdir()
    expected_executable.touch()
    (contents / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleExecutable": "VisVerity"})
    )
    executable, arguments, environment = launch.build_worker_launch_config(MODULE)
    assert executable == str(expected_executable)
    assert arguments == ()
    assert environment.value("BRIEFCASE_MAIN_MODULE") == MODULE


def test_pro_bundle_uses_its_distribution_metadata(monkeypatch, tmp_path):
    root, _, _ = bundle(monkeypatch, tmp_path, "win32")
    expected_executable = root / "python.exe"
    expected_executable.touch()

    def pro_distribution(name):
        if name == "visverity":
            raise PackageNotFoundError(name)
        assert name == "visverity-pro"
        return SimpleNamespace(read_text=lambda filename: "briefcase\n")

    monkeypatch.setattr(launch, "distribution", pro_distribution)
    executable, arguments, _ = launch.build_worker_launch_config(MODULE)
    assert executable == str(expected_executable)
    assert arguments[:3] == ("-I", "-u", "-c")


def test_windows_uses_console_interpreter_and_explicit_import_paths(
    monkeypatch, tmp_path
):
    root, app, packages = bundle(monkeypatch, tmp_path, "win32")
    expected_executable = root / "python.exe"
    expected_executable.touch()
    executable, arguments, environment = launch.build_worker_launch_config(MODULE)
    assert executable == str(expected_executable)
    assert arguments == (
        "-I",
        "-u",
        "-c",
        launch._BOOTSTRAP,
        str(app),
        str(packages),
        MODULE,
    )
    assert not environment.contains("BRIEFCASE_MAIN_MODULE")


@pytest.mark.parametrize("name", ["visverity", "python3.12"])
def test_linux_distinguishes_native_and_appimage_interpreter(
    monkeypatch, tmp_path, name
):
    _, app, packages = bundle(monkeypatch, tmp_path, "linux")
    expected_executable = tmp_path / name
    expected_executable.touch()
    resolve = Path.resolve

    def resolve_executable(path, *args, **kwargs):
        if path == Path("/proc/self/exe"):
            return expected_executable
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve_executable)
    executable, arguments, environment = launch.build_worker_launch_config(MODULE)
    assert executable == str(expected_executable)
    if name == "visverity":
        assert arguments == ()
        assert environment.value("BRIEFCASE_MAIN_MODULE") == MODULE
    else:
        assert arguments == (
            "-I",
            "-u",
            "-c",
            launch._BOOTSTRAP,
            str(app),
            str(packages),
            MODULE,
        )
        assert not environment.contains("BRIEFCASE_MAIN_MODULE")


@pytest.mark.parametrize("platform", ["darwin", "win32", "unsupported"])
def test_missing_or_unsupported_bundle_fails_explicitly(
    monkeypatch, tmp_path, platform
):
    bundle(monkeypatch, tmp_path, platform)
    with pytest.raises(RuntimeError):
        launch.build_worker_launch_config(MODULE)


@pytest.mark.parametrize("frozen, executable", [(False, ""), (True, "/fake/python")])
def test_unavailable_interpreter_or_frozen_package_fails(
    monkeypatch, frozen, executable
):
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(sys, "executable", executable)
    with pytest.raises(RuntimeError, match="package format"):
        launch.build_worker_launch_config(MODULE)


def test_missing_distribution_metadata_keeps_development_launch(monkeypatch):
    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(launch, "distribution", missing)
    executable, arguments, _ = launch.build_worker_launch_config(MODULE)
    assert (executable, arguments) == (sys.executable, ("-u", "-m", MODULE))


def test_interpreter_bootstrap_restores_package_paths_and_protocol(tmp_path):
    app = tmp_path / "app"
    packages = tmp_path / "app_packages"
    dependency = tmp_path / "extra dependency"
    for directory in (app, packages, dependency):
        directory.mkdir()
    (dependency / "dependency.py").write_text("VALUE = 'ready'\n")
    (packages / "dependency.pth").write_text(str(dependency) + "\n")
    (tmp_path / "runpy.py").write_text("raise AssertionError('Imported from cwd')\n")
    (app / "worker.py").write_text(
        "import dependency,json,sys\n"
        "print(json.dumps({'type': dependency.VALUE}),flush=True)\n"
        "for line in sys.stdin:\n"
        "    print('diagnostic',file=sys.stderr,flush=True)\n"
        "    print(line.strip(),flush=True)\n"
    )
    process = subprocess.run(
        [
            sys.executable,
            "-I",
            "-u",
            "-c",
            launch._BOOTSTRAP,
            str(app),
            str(packages),
            "worker",
        ],
        input='{"id":1}\n',
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        cwd=tmp_path,
    )
    assert process.returncode == 0
    assert process.stdout == '{"type": "ready"}\n{"id":1}\n'
    assert process.stderr == "diagnostic\n"
