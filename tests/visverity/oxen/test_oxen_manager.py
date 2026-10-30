import pytest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from visverity.oxen.oxen_manager import OxenManager, OxenStatusSnapshot


def test_shared_types_import_without_qt_or_native_oxen():
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-c", "\n".join([
            "import sys",
            "from visverity.oxen.oxen_types import OxenStatusSnapshot",
            "assert 'oxen' not in sys.modules",
            "assert not any(name.startswith('PySide6') for name in sys.modules)",
            "assert OxenStatusSnapshot().is_repo_clean",
        ])],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_local_configuration_methods_remain_synchronous(monkeypatch):
    from types import SimpleNamespace
    from visverity.oxen import oxen_manager as module

    monkeypatch.setattr(module.oxen, "is_configured", lambda: True)
    monkeypatch.setattr(module, "current_user", lambda: SimpleNamespace(name="User", email="user@example.com"))
    configured = []
    monkeypatch.setattr(module, "config_user", lambda name, email: configured.append((name, email)))
    manager = OxenManager()
    assert manager.oxen_configured() is True
    assert manager.get_current_user().email == "user@example.com"
    assert manager.set_user_config("New User", "new@example.com") is None
    assert configured == [("New User", "new@example.com")]
    assert not manager.worker_running
    assert not hasattr(manager, "repo")


def test_missing_local_user_raises_without_starting_worker(monkeypatch):
    from visverity.oxen import oxen_manager as module
    from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError

    def missing():
        raise RuntimeError("not configured")

    monkeypatch.setattr(module, "current_user", missing)
    manager = OxenManager()
    with pytest.raises(OxenNoUserConfiguredError):
        manager.get_current_user()
    assert not manager.worker_running
