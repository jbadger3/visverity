from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from visverity.app_support import paths
from visverity.app_support.runtime import onnx_runtime, runtime_management
from visverity.app_support.runtime.install_python_packages import InstallCanceled


@pytest.fixture
def linux_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(onnx_runtime.platform, "system", lambda: "Linux")
    monkeypatch.setattr(onnx_runtime.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(paths, "get_app_data_dir", lambda: tmp_path)
    monkeypatch.setattr(onnx_runtime, "detect_linux_cuda_major_version", lambda: 12)


def test_onnx_profile_preserves_packages_and_bootstrap_target(linux_runtime) -> None:
    profile = onnx_runtime.onnx_runtime_profile()
    assert profile.backend == "onnx"
    assert profile.build == "cu12" and profile.device == "cuda"
    assert profile.packages == (
        "onnxruntime-gpu==1.21.0",
        "nvidia_cuda_runtime_cu12",
        "nvidia_cudnn_cu12",
    )
    assert profile.versions == (("onnxruntime-gpu", "1.21.0"),)
    assert profile.index_url == "https://pypi.org/simple"
    assert profile.profile_id.startswith("onnx-linux-x86-64-")
    assert len(profile.profile_id.rsplit("-", 1)[-1]) == 12
    assert (
        paths.get_runtime_profile_dir("onnx", profile=profile.profile_id).name
        == profile.profile_id
    )
    assert (
        paths.get_runtime_packages_dir("onnx", profile=profile.profile_id).name
        == "packages"
    )


def test_onnx_install_uses_shared_staging_manifest_and_offline_reuse(
    linux_runtime, monkeypatch
) -> None:
    installs, statuses, output = [], [], []
    original_import_path = list(sys.path)

    def install(target, packages, **kwargs):
        installs.append((target, packages, kwargs))
        (target / "installed.txt").write_text("installed")
        kwargs["on_output_line"]("stdout", "pip output")

    monkeypatch.setattr(
        runtime_management, "install_python_packages_to_target", install
    )
    target = onnx_runtime.prepare_onnx_runtime(
        on_status=statuses.append,
        on_output_line=lambda *args: output.append(args),
    )
    profile = onnx_runtime.onnx_runtime_profile()
    assert target == paths.get_runtime_profile_dir("onnx", profile=profile.profile_id)
    assert (target / "packages" / "installed.txt").is_file()
    assert installs[0][0] != target
    assert installs[0][1] == list(onnx_runtime.onnx_runtime_profile().packages)
    assert installs[0][2]["only_binary"] is True
    assert (
        json.loads((target / "runtime.json").read_text())["profile"]
        == onnx_runtime.onnx_runtime_profile().to_dict()
    )
    assert not (target / ".sam2_linux_cuda_deps_installed").exists()
    assert output == [("stdout", "pip output")]
    assert "Detecting CUDA version..." in statuses
    assert onnx_runtime.prepare_onnx_runtime() == target
    assert len(installs) == 1
    assert sys.path == original_import_path


@pytest.mark.parametrize("cuda", [None, 11])
def test_onnx_rejects_missing_or_older_cuda_before_install(
    linux_runtime, monkeypatch, cuda
) -> None:
    monkeypatch.setattr(onnx_runtime, "detect_linux_cuda_major_version", lambda: cuda)
    monkeypatch.setattr(
        onnx_runtime,
        "prepare_runtime",
        lambda *args, **kwargs: pytest.fail("Must not install"),
    )
    with pytest.raises(RuntimeError, match="CUDA 12 or later"):
        onnx_runtime.prepare_onnx_runtime()


@pytest.mark.parametrize("system", ["Windows", "Darwin"])
def test_non_linux_onnx_does_not_install(monkeypatch, system) -> None:
    monkeypatch.setattr(onnx_runtime.platform, "system", lambda: system)
    monkeypatch.setattr(
        onnx_runtime,
        "prepare_runtime",
        lambda *args, **kwargs: pytest.fail("Must not install"),
    )
    monkeypatch.setattr(
        onnx_runtime,
        "detect_linux_cuda_major_version",
        lambda: pytest.fail("Must not probe CUDA"),
    )
    assert onnx_runtime.prepare_onnx_runtime() is None


def test_onnx_cancellation_prevents_probe_and_install(
    linux_runtime, monkeypatch
) -> None:
    monkeypatch.setattr(
        onnx_runtime,
        "detect_linux_cuda_major_version",
        lambda: pytest.fail("Must not probe CUDA"),
    )
    with pytest.raises(InstallCanceled):
        onnx_runtime.prepare_onnx_runtime(should_cancel=lambda: True)


def test_onnx_marker_only_install_is_not_migrated(linux_runtime, monkeypatch) -> None:
    profile = onnx_runtime.onnx_runtime_profile()
    target = paths.get_runtime_profile_dir("onnx", profile=profile.profile_id)
    marker = target / ".sam2_linux_cuda_deps_installed"
    marker.write_text("ok\n")
    monkeypatch.setattr(
        runtime_management,
        "install_python_packages_to_target",
        lambda *args, **kwargs: pytest.fail("Must not overwrite"),
    )
    with pytest.raises(RuntimeError, match="Incomplete runtime installation"):
        onnx_runtime.prepare_onnx_runtime()
    assert marker.read_text() == "ok\n"
    assert not (target / "runtime.json").exists()


@pytest.mark.parametrize(
    "error", [RuntimeError("pip failed"), InstallCanceled("cancelled")]
)
def test_onnx_failed_or_cancelled_install_is_not_published(
    linux_runtime, monkeypatch, error
) -> None:
    def install(*args, **kwargs):
        raise error

    monkeypatch.setattr(
        runtime_management, "install_python_packages_to_target", install
    )
    with pytest.raises(type(error)):
        onnx_runtime.prepare_onnx_runtime()
    profile = onnx_runtime.onnx_runtime_profile()
    assert not list(
        paths.get_runtime_profile_dir("onnx", profile=profile.profile_id).iterdir()
    )


def test_cuda_preloading_uses_selected_runtime_not_default(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    monkeypatch.setattr(
        paths,
        "get_runtime_profile_dir",
        lambda *args, **kwargs: pytest.fail("Must not look up a default runtime"),
    )
    preload = Mock()
    selected = tmp_path / "selected-runtime"
    onnx_runtime.preload_onnx_runtime_libraries(
        SimpleNamespace(preload_dlls=preload), selected
    )
    assert preload.call_args_list == [
        call(
            cuda=True,
            cudnn=False,
            msvc=False,
            directory=str(selected / "packages" / "nvidia" / "cuda_runtime" / "lib"),
        ),
        call(
            cuda=False,
            cudnn=True,
            msvc=False,
            directory=str(selected / "packages" / "nvidia" / "cudnn" / "lib"),
        ),
    ]


@pytest.mark.parametrize("system", ["win32", "darwin"])
def test_non_linux_preloading_keeps_native_library_resolution(
    monkeypatch, system
) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", system)
    preload = Mock()
    onnx_runtime.preload_onnx_runtime_libraries(
        SimpleNamespace(preload_dlls=preload), None
    )
    preload.assert_called_once_with()


def test_linux_preloading_requires_explicit_runtime(monkeypatch) -> None:
    monkeypatch.setattr(onnx_runtime.sys, "platform", "linux")
    preload = Mock()
    with pytest.raises(RuntimeError, match="selected runtime path"):
        onnx_runtime.preload_onnx_runtime_libraries(
            SimpleNamespace(preload_dlls=preload), None
        )
    preload.assert_not_called()
