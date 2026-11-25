from __future__ import annotations

import pytest

from visverity.app_support import paths


@pytest.fixture
def app_data(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "get_app_data_dir", lambda: tmp_path)
    return tmp_path


@pytest.mark.parametrize("backend", ["onnx", "torch"])
def test_backend_runtime_paths(app_data, backend) -> None:
    expected = app_data / "inference" / "runtimes" / backend
    assert paths.get_runtime_dir(backend) == expected
    assert expected.is_dir()


def test_runtime_profile_has_manifest_root_and_packages_child(app_data) -> None:
    profile = "onnx-linux-x86-64-cpython-312-cu12-deadbeef1234"
    expected = app_data / "inference" / "runtimes" / "onnx" / profile
    assert paths.get_runtime_profile_dir(profile=profile) == expected
    assert paths.get_runtime_packages_dir(profile=profile) == expected / "packages"
    assert expected.is_dir()
    assert not (app_data / "extra_packages").exists()


def test_runtime_library_profiles_are_separate_but_models_are_shared(app_data) -> None:
    cpu = paths.get_runtime_profile_dir("torch", profile="cpu")
    cuda = paths.get_runtime_profile_dir("torch", profile="cuda-test")
    assert cpu != cuda
    assert cpu.parent == cuda.parent == paths.get_runtime_dir("torch")
    assert paths.get_runtime_packages_dir("torch", profile="cpu") == cpu / "packages"
    assert paths.model_checkpoints_dir("sam2", backend="torch") == (
        app_data / "inference" / "runtimes" / "torch" / "models" / "sam" / "sam2"
    )


@pytest.mark.parametrize("family", ["sam2", "sam3"])
def test_model_artifacts_are_separated_by_backend(app_data, family) -> None:
    onnx = paths.model_checkpoints_dir(family)
    torch = paths.model_checkpoints_dir(family, backend="torch")
    assert (
        onnx == app_data / "inference" / "runtimes" / "onnx" / "models" / "sam" / family
    )
    assert (
        torch
        == app_data / "inference" / "runtimes" / "torch" / "models" / "sam" / family
    )
    assert onnx.is_dir() and torch.is_dir()
    assert not (app_data / family / "checkpoints").exists()


@pytest.mark.parametrize("backend", ["", "../onnx", "ONNX", "pytorch", "other"])
def test_invalid_backend_is_rejected(app_data, backend) -> None:
    with pytest.raises(ValueError, match="backend"):
        paths.get_runtime_profile_dir(backend, profile="test-runtime")


@pytest.mark.parametrize(
    "profile", ["", "..", "../outside", "/absolute", "with/slash", "with\\slash"]
)
def test_invalid_runtime_profile_is_rejected(app_data, profile) -> None:
    with pytest.raises(ValueError, match="profile"):
        paths.get_runtime_profile_dir(profile=profile)


def test_unsupported_sam_family_is_rejected(app_data) -> None:
    with pytest.raises(ValueError, match="model family"):
        paths.model_checkpoints_dir("../sam2")


def test_legacy_locations_are_neither_reused_nor_modified(app_data) -> None:
    old_libraries = app_data / "extra_packages"
    old_models = app_data / "sam2" / "checkpoints"
    old_libraries.mkdir()
    old_models.mkdir(parents=True)
    marker = old_libraries / "installed.txt"
    checkpoint = old_models / "encoder.onnx"
    marker.write_text("old runtime")
    checkpoint.write_bytes(b"old model")
    assert paths.get_runtime_profile_dir(profile="test-runtime") != old_libraries
    assert paths.model_checkpoints_dir("sam2") != old_models
    assert marker.read_text() == "old runtime"
    assert checkpoint.read_bytes() == b"old model"
