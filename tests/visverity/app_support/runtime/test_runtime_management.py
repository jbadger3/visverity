from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import QLockFile

from visverity.app_support.runtime import runtime_management
from visverity.app_support.runtime.install_python_packages import InstallCanceled
from visverity.app_support.runtime.runtime_management import (
    RuntimeProfile,
    build_runtime_profile_id,
)


@pytest.fixture(params=["onnx", "torch"])
def setup_runtime(tmp_path, monkeypatch, request):
    monkeypatch.setattr(runtime_management.paths, "get_app_data_dir", lambda: tmp_path)
    profile = RuntimeProfile(
        backend=request.param,
        profile_id="test-runtime",
        build="cpu",
        device="cpu",
        packages=("test-runtime-package==1.0",),
        versions=(("test-runtime-package", "1.0"),),
        index_url="https://pypi.org/simple",
    )
    installs = []

    def install(target, packages, **kwargs):
        installs.append((target, packages, kwargs))
        (target / "installed.txt").write_text("installed")

    monkeypatch.setattr(
        runtime_management, "install_python_packages_to_target", install
    )
    return profile, installs


def test_runtime_profile_id_is_uniform_and_configuration_sensitive() -> None:
    values = {
        "backend": "torch",
        "system": "Linux",
        "machine": "x86_64",
        "python_tag": "cpython-312",
        "build": "cu126",
        "device": "cuda",
        "packages": ("torch==2.13.0+cu126", "transformers==5.22.2"),
        "versions": (("torch", "2.13.0+cu126"), ("transformers", "5.22.2")),
        "index_url": "https://download.pytorch.org/whl/cu126",
        "extra_index_urls": ("https://pypi.org/simple",),
    }
    profile_id = build_runtime_profile_id(**values)
    assert profile_id.startswith("torch-linux-x86-64-cpython-312-cu126-")
    fingerprint = profile_id.rsplit("-", 1)[-1]
    assert len(fingerprint) == 12
    assert all(character in "0123456789abcdef" for character in fingerprint)

    reordered = {
        **values,
        "packages": tuple(reversed(values["packages"])),
        "versions": tuple(reversed(values["versions"])),
        "extra_index_urls": tuple(reversed(values["extra_index_urls"])),
    }
    assert build_runtime_profile_id(**reordered) == profile_id

    changed = {**values, "packages": (*values["packages"], "new-package==1.0")}
    assert build_runtime_profile_id(**changed) != profile_id


def test_stages_and_reuses_runtime_without_probe_process(
    setup_runtime, monkeypatch
) -> None:
    profile, installs = setup_runtime

    def unexpected_process(*args, **kwargs):
        pytest.fail("Runtime preparation must not launch a probe process")

    monkeypatch.setattr(subprocess, "Popen", unexpected_process)
    target = runtime_management.prepare_runtime(profile)
    assert installs[0][0] != target
    assert installs[0][0] != runtime_management.paths.get_runtime_packages_dir(
        profile.backend, profile=profile.profile_id
    )
    assert installs[0][1] == list(profile.packages)
    assert (target / "packages" / "installed.txt").is_file()
    assert installs[0][2]["only_binary"] is True
    assert installs[0][2]["index_url"] == profile.index_url
    manifest = json.loads((target / "runtime.json").read_text())
    assert manifest["profile"] == profile.to_dict()
    assert "validation" not in manifest
    assert runtime_management.prepare_runtime(profile) == target
    assert len(installs) == 1
    assert not list((target.parents[1] / "staging").glob(f"{profile.backend}-*"))


@pytest.mark.parametrize(
    "error", [RuntimeError("pip failed"), InstallCanceled("cancelled")]
)
def test_failed_install_is_not_published_and_can_be_retried(
    setup_runtime, monkeypatch, error
) -> None:
    profile, installs = setup_runtime
    original = runtime_management.install_python_packages_to_target

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(runtime_management, "install_python_packages_to_target", fail)
    with pytest.raises(type(error)):
        runtime_management.prepare_runtime(profile)
    target = runtime_management.paths.get_runtime_profile_dir(
        profile.backend, profile=profile.profile_id
    )
    assert not (target / "runtime.json").exists()
    assert not list(target.iterdir())
    monkeypatch.setattr(
        runtime_management, "install_python_packages_to_target", original
    )
    assert (runtime_management.prepare_runtime(profile) / "runtime.json").exists()


def test_obsolete_profile_fields_are_not_silently_ignored(setup_runtime) -> None:
    profile, installs = setup_runtime
    target = runtime_management.prepare_runtime(profile)
    manifest_path = target / "runtime.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["profile"]["validation_module"] = "removed.runtime_probe"
    manifest["validation"] = {"versions": dict(profile.versions)}
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match="profile mismatch"):
        runtime_management.prepare_runtime(profile, allow_install=False)
    assert len(installs) == 1
    assert json.loads(manifest_path.read_text()) == manifest


def test_lock_prevents_concurrent_install(setup_runtime) -> None:
    profile, installs = setup_runtime
    target = runtime_management.paths.get_runtime_profile_dir(
        profile.backend, profile=profile.profile_id
    )
    _packages_target = target / "packages"
    lock = QLockFile(str(target.parent / f".{profile.profile_id}.lock"))
    assert lock.tryLock(0)
    try:
        with pytest.raises(RuntimeError, match="another process"):
            runtime_management.prepare_runtime(profile)
        assert installs == []
    finally:
        lock.unlock()


def test_cancellation_prevents_install(setup_runtime) -> None:
    profile, installs = setup_runtime
    with pytest.raises(InstallCanceled):
        runtime_management.prepare_runtime(profile, should_cancel=lambda: True)
    assert installs == []


def test_mismatched_manifest_does_not_overwrite_runtime(setup_runtime) -> None:
    profile, installs = setup_runtime
    target = runtime_management.prepare_runtime(profile)
    (target / "runtime.json").write_text('{"schema":1,"profile":{}}')
    with pytest.raises(RuntimeError, match="mismatch"):
        runtime_management.prepare_runtime(profile)
    assert len(installs) == 1


def test_check_missing_runtime_never_installs(setup_runtime) -> None:
    profile, installs = setup_runtime
    with pytest.raises(RuntimeError, match="not been prepared"):
        runtime_management.prepare_runtime(profile, allow_install=False)
    assert installs == []


def test_manifest_write_failure_removes_unready_runtime(
    setup_runtime, monkeypatch
) -> None:
    profile, installs = setup_runtime
    original = Path.write_text

    def write(path, *args, **kwargs):
        if path.name == "runtime.json":
            raise OSError("manifest write failed")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write)
    with pytest.raises(OSError, match="manifest write"):
        runtime_management.prepare_runtime(profile)
    target = runtime_management.paths.get_runtime_profile_dir(
        profile.backend, profile=profile.profile_id
    )
    assert not list(target.iterdir())


@pytest.mark.parametrize("phase", ["after_install", "after_publish"])
def test_cancellation_never_leaves_a_ready_installation(
    setup_runtime, monkeypatch, phase
) -> None:
    profile, installs = setup_runtime
    target = runtime_management.paths.get_runtime_profile_dir(
        profile.backend, profile=profile.profile_id
    )
    packages_target = target / "packages"
    cancelled = False
    original_install = runtime_management.install_python_packages_to_target
    original_replace = Path.replace

    def install(*args, **kwargs):
        nonlocal cancelled
        original_install(*args, **kwargs)
        if phase == "after_install":
            cancelled = True

    def replace(path, destination):
        nonlocal cancelled
        result = original_replace(path, destination)
        if destination == packages_target and phase == "after_publish":
            cancelled = True
        return result

    monkeypatch.setattr(
        runtime_management, "install_python_packages_to_target", install
    )
    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(InstallCanceled):
        runtime_management.prepare_runtime(profile, should_cancel=lambda: cancelled)
    assert len(installs) == 1
    assert not (target / "runtime.json").exists()
    assert not list(
        runtime_management.paths.get_runtime_profile_dir(
            profile.backend, profile=profile.profile_id
        ).iterdir()
    )
    assert not list((target.parents[1] / "staging").glob(f"{profile.backend}-*"))
