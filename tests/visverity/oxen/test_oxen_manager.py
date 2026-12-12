import pytest


from visverity.oxen.oxen_manager import OxenManager


@pytest.mark.parametrize("hour", ["1", "01", "12"])
def test_parse_oxen_timestamp_accepts_single_and_double_digit_hours(hour):
    from datetime import datetime, timezone

    from visverity.oxen.oxen_types import parse_oxen_timestamp

    timestamp = f"2026-11-26 {hour}:39:02.354997659 +00:00:00"
    assert parse_oxen_timestamp(timestamp) == datetime(
        2026, 11, 26, int(hour), 39, 2, 354997, tzinfo=timezone.utc
    )


def test_shared_types_import_without_qt_or_native_oxen():
    import subprocess
    import sys

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "\n".join(
                [
                    "import sys",
                    "from visverity.oxen.oxen_types import OxenStatusSnapshot",
                    "assert 'oxen' not in sys.modules",
                    "assert not any(name.startswith('PySide6') for name in sys.modules)",
                    "assert OxenStatusSnapshot().is_repo_clean",
                ]
            ),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("detached", [None, 0, "false"])
def test_snapshot_decoder_rejects_invalid_checkout_state(detached):
    from dataclasses import asdict

    from visverity.oxen.oxen_types import OxenStatusSnapshot, snapshot_from_dict

    payload = asdict(OxenStatusSnapshot())
    payload["is_detached"] = detached
    with pytest.raises(ValueError, match="is_detached"):
        snapshot_from_dict(payload)


def test_snapshot_decoder_requires_explicit_checkout_state():
    from dataclasses import asdict

    from visverity.oxen.oxen_types import OxenStatusSnapshot, snapshot_from_dict

    payload = asdict(OxenStatusSnapshot())
    payload.pop("is_detached", None)
    with pytest.raises(ValueError, match="is_detached"):
        snapshot_from_dict(payload)


def test_local_configuration_methods_remain_synchronous(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from visverity.oxen import oxen_manager as module

    (tmp_path / "user_config.toml").write_text("configured")
    monkeypatch.setattr(module.oxen.util, "get_oxen_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(module.oxen, "is_configured", lambda: True)
    monkeypatch.setattr(
        module,
        "current_user",
        lambda: SimpleNamespace(name="User", email="user@example.com"),
    )
    configured = []
    monkeypatch.setattr(
        module, "config_user", lambda name, email: configured.append((name, email))
    )
    manager = OxenManager()
    assert manager.oxen_configured() is True
    assert manager.get_current_user().email == "user@example.com"
    assert manager.set_user_config("New User", "new@example.com") is None
    assert configured == [("New User", "new@example.com")]
    assert not manager.worker_running
    assert not hasattr(manager, "repo")


def test_missing_local_user_raises_without_starting_worker(monkeypatch, tmp_path):
    from visverity.oxen import oxen_manager as module
    from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError

    monkeypatch.setattr(module.oxen.util, "get_oxen_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(
        module,
        "current_user",
        lambda: pytest.fail("Missing config must not reach native Oxen"),
    )
    manager = OxenManager()
    with pytest.raises(OxenNoUserConfiguredError):
        manager.get_current_user()
    assert not manager.worker_running


def test_existing_user_configuration_errors_are_not_treated_as_missing(
    monkeypatch, tmp_path
):
    from visverity.oxen import oxen_manager as module

    (tmp_path / "user_config.toml").write_text("configured")
    monkeypatch.setattr(module.oxen.util, "get_oxen_config_dir", lambda: str(tmp_path))

    def broken():
        raise RuntimeError("invalid configuration")

    monkeypatch.setattr(module, "current_user", broken)
    with pytest.raises(RuntimeError, match="invalid configuration"):
        OxenManager().get_current_user()


def test_first_run_prompts_and_creates_real_oxen_user_config(tmp_path):
    import os
    import subprocess
    import sys

    script = """
import sys
from pathlib import Path
from types import SimpleNamespace
from oxen import util
from PySide6.QtWidgets import QDialog
from visverity.oxen.oxen_manager import OxenManager
from visverity.projects import project_controller as module

assert Path(util.get_oxen_config_dir()).resolve().is_relative_to(Path(sys.argv[1]).resolve())

class CancelDialog:
    def __init__(self, *, parent=None):
        pass
    def exec(self):
        return QDialog.DialogCode.Rejected

class Dialog:
    calls = 0
    def __init__(self, *, parent=None):
        Dialog.calls += 1
    def exec(self):
        return QDialog.DialogCode.Accepted
    def get_data(self):
        return 'Test User', 'test@example.com'

manager = OxenManager()
controller = module.ProjectController(SimpleNamespace(oxen_manager=manager, window=None))
module.OxenUserConfigInputDialog = CancelDialog
assert not controller.require_oxen_user_configured()
assert not (Path(util.get_oxen_config_dir()) / 'user_config.toml').exists()
module.OxenUserConfigInputDialog = Dialog
assert controller.require_oxen_user_configured()
assert manager.get_current_user().email == 'test@example.com'
assert not (Path(util.get_oxen_config_dir()) / 'auth_config.toml').exists()
assert controller.require_oxen_user_configured()
assert Dialog.calls == 1
"""
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        USERPROFILE=str(tmp_path),
        XDG_CONFIG_HOME=str(tmp_path / ".config"),
        OXEN_CONFIG_DIR=str(tmp_path / "oxen"),
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "panicked" not in result.stderr
