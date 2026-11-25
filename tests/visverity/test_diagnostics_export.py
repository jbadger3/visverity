from __future__ import annotations

import json
import logging
from zipfile import ZipFile

import pytest

from visverity.app_support.diagnostics_export import (
    export_diagnostics,
    sanitize_support_text,
)
from visverity.app_support.logging_runtime import (
    LoggingConfig,
    configure_logging,
    shutdown_logging,
)
from visverity.extensions.api.services import ServicesExtensionFacade
from types import SimpleNamespace
import visverity.app_support.diagnostics_export as export_module


@pytest.fixture
def runtime(tmp_path):
    runtime = configure_logging(LoggingConfig(tmp_path / "logs"))
    yield runtime
    shutdown_logging()


def test_support_bundle_is_allowlisted_sanitized_and_excludes_raw_crashes(
    runtime, tmp_path
):
    runtime.register_extension_version("visverity.pro", "1.2.3")
    runtime.register_provider(
        "visverity.pro",
        "runtime",
        lambda: {
            "version": "1.2.3",
            "prompt": "private",
            "project_path": "/private/project",
        },
    )
    logging.getLogger("visverity.test").warning(
        "Failed /private/projects/file.jpg user@example.com password='two words'",
        extra={
            "fields": {"job_id": "one", "annotations": "private"},
            "unapproved": "private",
        },
    )
    crash = runtime.config.log_dir / f"crash-123-{'a' * 32}.log"
    crash.write_text(
        'Fatal Python error: Aborted\n  File "/private/project/code.py", line 1 in run\nprivate prompt\n'
    )
    (runtime.config.log_dir / "image.png").write_bytes(b"private image")
    (runtime.config.log_dir / "unrelated.jsonl").write_text("private")
    result = export_diagnostics(runtime, tmp_path / "report.zip")
    with ZipFile(result) as archive:
        assert archive.namelist() == ["manifest.json", "logs/diagnostic-01.jsonl"]
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["extensions"] == {"visverity.pro": "1.2.3"}
        assert manifest["extension_diagnostics"] == {
            "visverity.pro": {"runtime": {"version": "1.2.3"}}
        }
        text = archive.read("logs/diagnostic-01.jsonl").decode()
        assert (
            "/private" not in text
            and "user@example.com" not in text
            and "two words" not in text
        )
        assert "annotations" not in text and "unapproved" not in text


def test_opt_in_crash_export_only_contains_sanitized_stack_lines(runtime, tmp_path):
    crash = runtime.config.log_dir / f"crash-123-{'a' * 32}.log"
    crash.write_text(
        'Fatal Python error: Aborted\n  File "C:\\Users\\Alice\\private.py", line 1 in run\nprivate prompt\n'
    )
    result = export_diagnostics(runtime, tmp_path / "report.zip", include_crashes=True)
    with ZipFile(result) as archive:
        text = "\n".join(archive.read(name).decode() for name in archive.namelist())
        assert "Fatal Python error" in text
        assert "Alice" not in text and "private prompt" not in text


@pytest.mark.parametrize(
    "text",
    [
        "/home/alice/project/file.jpg",
        "C:\\Users\\Alice\\file.jpg",
        "https://user:secret@host.test/path?token=secret",
        "user@example.com",
    ],
)
def test_support_sanitizer_removes_identifying_text(text):
    assert text not in sanitize_support_text(text)


def test_failed_provider_does_not_block_export_and_destination_stays_atomic(
    runtime, tmp_path
):
    runtime.register_provider("visverity.pro", "broken", lambda: 1 / 0)
    destination = tmp_path / "report.zip"
    destination.write_bytes(b"old")
    export_diagnostics(runtime, destination)
    with ZipFile(destination) as archive:
        assert json.loads(archive.read("manifest.json"))["extension_diagnostics"] == {}
    assert not list(tmp_path.glob(".visverity-diagnostics-*"))


def test_free_text_json_secrets_and_provider_content_are_removed(runtime, tmp_path):
    logging.getLogger("visverity.test").error(
        'operation failed {"token": "private token"}'
    )
    runtime.register_provider(
        "visverity.pro",
        "content",
        lambda: {"status": "private user prompt", "version": "1.0"},
    )
    result = export_diagnostics(runtime, tmp_path / "report.zip")
    with ZipFile(result) as archive:
        text = "\n".join(archive.read(name).decode() for name in archive.namelist())
        assert "private token" not in text and "private user prompt" not in text


def test_pro_facade_exports_version_and_bounded_contributions(runtime, tmp_path):
    facade = ServicesExtensionFacade(SimpleNamespace()).for_extension(
        "visverity.pro", version="2.3.4"
    )
    facade.diagnostics.register_provider(
        "engine", lambda: {"version": "2.3.4", "cache_count": 12}
    )
    result = facade.diagnostics.export_bundle(tmp_path / "pro.zip")
    with ZipFile(result) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["extensions"] == {"visverity.pro": "2.3.4"}
        assert manifest["extension_diagnostics"]["visverity.pro"]["engine"] == {
            "version": "2.3.4",
            "cache_count": 12,
        }


def test_export_failure_preserves_existing_destination(runtime, tmp_path, monkeypatch):
    destination = tmp_path / "report.zip"
    destination.write_bytes(b"old archive")

    def fail_replace(*args):
        raise OSError("destination unavailable")

    monkeypatch.setattr(export_module.os, "replace", fail_replace)
    with pytest.raises(OSError):
        export_diagnostics(runtime, destination)
    assert destination.read_bytes() == b"old archive"
    assert not list(tmp_path.glob(".visverity-diagnostics-*"))


def test_export_skips_malformed_and_symlink_files_and_bounds_output(
    runtime, tmp_path, monkeypatch
):
    unrelated = tmp_path / "private.jsonl"
    unrelated.write_text('{"message": "private image data"}\n')
    (runtime.config.log_dir / f"visverity-999-{'a' * 32}.jsonl").symlink_to(unrelated)
    for index in range(4):
        path = runtime.config.log_dir / f"visverity-123-{index:032x}.jsonl"
        path.write_text(
            "broken JSON\n"
            + json.dumps({"message": "recent event", "fields": {"prompt": "private"}})
            + "\n"
        )
    monkeypatch.setattr(export_module.defaults, "DIAGNOSTICS_EXPORT_FILES", 2)
    monkeypatch.setattr(export_module.defaults, "DIAGNOSTICS_EXPORT_BYTES", 1024)
    result = export_diagnostics(runtime, tmp_path / "bounded.zip")
    with ZipFile(result) as archive:
        assert len(archive.namelist()) <= 3
        payloads = [
            archive.read(name)
            for name in archive.namelist()
            if name.startswith("logs/")
        ]
        assert sum(map(len, payloads)) <= 1024
        assert all(
            b"private" not in payload and b"broken JSON" not in payload
            for payload in payloads
        )
