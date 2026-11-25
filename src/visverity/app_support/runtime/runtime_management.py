from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Callable

from PySide6.QtCore import QLockFile

from visverity.app_support import paths
from visverity.app_support.runtime.install_python_packages import (
    InstallCanceled,
    install_python_packages_to_target,
)
from visverity.inference.backend_ids import BackendId


def build_runtime_profile_id(
    *,
    backend: BackendId,
    system: str,
    machine: str,
    python_tag: str,
    build: str,
    device: str,
    packages: tuple[str, ...],
    versions: tuple[tuple[str, str], ...],
    index_url: str,
    extra_index_urls: tuple[str, ...] = (),
) -> str:
    """Build a readable environment/build ID plus a configuration fingerprint."""
    profile = {
        "schema": 1,
        "backend": backend,
        "system": system,
        "machine": machine,
        "python_tag": python_tag,
        "build": build,
        "device": device,
        "packages": sorted(packages),
        "versions": sorted(versions),
        "index_url": index_url,
        "extra_index_urls": sorted(extra_index_urls),
    }
    fingerprint = sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    components = (backend, system, machine, python_tag, build)
    prefix = "-".join(
        re.sub(r"[^a-z0-9]+", "-", component.lower()).strip("-") or "unknown"
        for component in components
    )
    return f"{prefix}-{fingerprint}"


@dataclass(frozen=True)
class RuntimeProfile:
    """Represents a runtime profile with its configuration and dependencies.

    Attributes:
        backend: The backend used by the runtime. ("onnx", "torch", etc.)
        profile_id: Readable platform/build key plus a fingerprint of package configuration.
        build: The runtime build flavor, such as ``cpu``, ``cu126``, or ``cu12``.
        device: The device type for the runtime. ("cuda", "cpu", "mps")
        packages: A tuple of package names required by the runtime.
        versions: A tuple of (package, version) pairs specifying exact versions.
        index_url: The primary index URL for package installation.
        extra_index_urls: Additional index URLs for package installation.
    """

    backend: BackendId
    profile_id: str
    build: str
    device: str
    packages: tuple[str, ...]
    versions: tuple[tuple[str, str], ...]
    index_url: str
    extra_index_urls: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        result = {
            "backend": self.backend,
            "profile_id": self.profile_id,
            "build": self.build,
            "device": self.device,
            "packages": list(self.packages),
            "versions": dict(self.versions),
            "index_url": self.index_url,
        }
        if self.extra_index_urls:
            result["extra_index_urls"] = list(self.extra_index_urls)
        return result


def _check_cancelled(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise InstallCanceled("Runtime preparation cancelled")


def prepare_runtime(
    profile: RuntimeProfile,
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_status: Callable[[str], None] | None = None,
    on_output_line: Callable[[str, str], None] | None = None,
    allow_install: bool = True,
) -> Path:
    _check_cancelled(should_cancel)
    profile_dir = paths.get_runtime_profile_dir(
        profile.backend, profile=profile.profile_id
    )
    packages_dir = paths.get_runtime_packages_dir(
        profile.backend, profile=profile.profile_id
    )
    lock = QLockFile(str(profile_dir.parent / f".{profile.profile_id}.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise RuntimeError("This runtime is already being prepared by another process")

    def status(message: str) -> None:
        if on_status is not None:
            on_status(message)

    try:
        manifest_path = profile_dir / "runtime.json"
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise RuntimeError(
                    f"Invalid runtime manifest. Remove {profile_dir} and retry."
                ) from exc
            saved_profile = (
                manifest.get("profile") if isinstance(manifest, dict) else None
            )
            if (
                not isinstance(manifest, dict)
                or manifest.get("schema") != 1
                or saved_profile != profile.to_dict()
            ):
                raise RuntimeError(
                    f"Runtime profile mismatch. Remove {profile_dir} and retry."
                )
            if not packages_dir.is_dir():
                raise RuntimeError(
                    f"Runtime packages are missing. Remove {profile_dir} and retry."
                )
            status("Using the installed runtime; it will be loaded by its worker")
            _check_cancelled(should_cancel)
            return profile_dir
        if any(profile_dir.iterdir()):
            raise RuntimeError(
                f"Incomplete runtime installation. Remove {profile_dir} and retry."
            )
        if not allow_install:
            raise RuntimeError(
                "This runtime has not been prepared. Run preparation without --check to install it."
            )
        staging_root = paths.get_runtime_dir(profile.backend).parent / "staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=f"{profile.backend}-", dir=staging_root
        ) as staging:
            packages = Path(staging) / "packages"
            packages.mkdir()
            status(f"Installing {', '.join(profile.packages)}")
            install_python_packages_to_target(
                packages,
                list(profile.packages),
                index_url=profile.index_url,
                extra_index_urls=list(profile.extra_index_urls),
                only_binary=True,
                should_cancel=should_cancel,
                on_output_line=on_output_line,
            )
            _check_cancelled(should_cancel)
            packages.replace(packages_dir)
            try:
                _check_cancelled(should_cancel)
                manifest_path.write_text(
                    json.dumps(
                        {
                            "schema": 1,
                            "profile": profile.to_dict(),
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except BaseException:
                shutil.rmtree(profile_dir)
                raise
        status("Runtime ready")
        return profile_dir
    finally:
        lock.unlock()
