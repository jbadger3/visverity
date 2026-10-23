import pytest
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from visverity.oxen.oxen_manager import OxenManager, OxenStatusSnapshot


def _ensure_qcoreapplication() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def test_init_creates_repo(tmp_path):
    oxen = OxenManager()
    result = oxen.init(tmp_path)
    assert oxen.repo is not None

def test_add_file_when_repo_not_set_raises_error(tmp_path):
    oxen = OxenManager()
    from visverity.oxen.oxen_exceptions import OxenRepoNotSetError
    with pytest.raises(OxenRepoNotSetError):
        oxen.add(tmp_path)

def test_add_file_adds_successfully(tmp_path):
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    test_file = tmp_path / "test.txt"
    test_file.write_text("Hello, Oxen!")
    oxen_manager.add(test_file)

    repo = oxen_manager.repo
    status = repo.status()
    assert len(status.added_files()) > 0

def test_remove_file_when_repo_not_set_raises_error(tmp_path):
    oxen = OxenManager()
    from visverity.oxen.oxen_exceptions import OxenRepoNotSetError
    with pytest.raises(OxenRepoNotSetError):
        oxen.remove(tmp_path)

def test_remove_file_when_file_tracked_removes_successfully(tmp_path):
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    test_file = tmp_path / "test.txt"
    test_file.write_text("Hello, Oxen!")
    oxen_manager.add(test_file)
    status = oxen_manager.repo.status()
    assert len(status.added_files()) > 0
    oxen_manager.repo.commit('Add test file')
    oxen_manager.remove(test_file)

    repo = oxen_manager.repo
    status = repo.status()
    assert len(status.unstaged_removed_files()) > 0

def test_remove_file_when_file_staged_removes_successfully(tmp_path):
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    test_file = tmp_path / "test.txt"
    test_file.write_text("Hello, Oxen!")
    oxen_manager.add(test_file)
    status = oxen_manager.repo.status()
    assert len(status.added_files()) > 0
    oxen_manager.remove(test_file, staged=True)

    repo = oxen_manager.repo
    status = repo.status()
    assert len(status.added_files()) == 0


def _capture_snapshots(oxen_manager: OxenManager) -> list[OxenStatusSnapshot]:
    captured: list[OxenStatusSnapshot] = []
    oxen_manager.oxenSnapshotChanged.connect(captured.append)
    return captured


def _make_initial_commit(oxen_manager: OxenManager, tmp_path: Path) -> None:
    """Oxen repos have no current_branch until the first commit exists."""
    seed_file = tmp_path / "seed.txt"
    seed_file.write_text("seed")
    oxen_manager.repo.add(str(seed_file))
    oxen_manager.repo.commit("Initial commit")


def test_refresh_oxen_snapshot_when_repo_not_set_emits_placeholder_snapshot():
    _ensure_qcoreapplication()
    oxen_manager = OxenManager()
    captured = _capture_snapshots(oxen_manager)

    oxen_manager.refresh_oxen_snapshot()

    assert len(captured) == 1
    snapshot = captured[0]
    assert snapshot.branch_name == "No repo set"
    assert snapshot.is_repo_clean is True
    assert snapshot.current_user is None


def test_refresh_oxen_snapshot_before_any_commit_raises_oxen_exception(tmp_path):
    """Regression test: current_branch is None until the first commit exists."""
    _ensure_qcoreapplication()
    from visverity.oxen.oxen_exceptions import OxenException

    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    captured = _capture_snapshots(oxen_manager)

    with pytest.raises(OxenException):
        oxen_manager.refresh_oxen_snapshot()

    assert captured == []


def test_refresh_oxen_snapshot_when_repo_clean_reports_clean_snapshot(tmp_path, monkeypatch):
    _ensure_qcoreapplication()
    monkeypatch.setattr("visverity.oxen.oxen_manager.oxen.is_configured", lambda: False)
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    captured = _capture_snapshots(oxen_manager)

    oxen_manager.refresh_oxen_snapshot()

    assert len(captured) == 1
    snapshot = captured[0]
    assert snapshot.branch_name == "main"
    assert snapshot.commit_id
    assert snapshot.is_repo_clean is True
    assert snapshot.added == ()
    assert snapshot.removed == ()
    assert snapshot.modified == ()
    assert snapshot.untracked == ()
    assert any(name == "main" for name, _commit_id in snapshot.branches)


def test_refresh_oxen_snapshot_with_untracked_file_reports_dirty_snapshot(tmp_path, monkeypatch):
    _ensure_qcoreapplication()
    monkeypatch.setattr("visverity.oxen.oxen_manager.oxen.is_configured", lambda: False)
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    test_file = tmp_path / "untracked.txt"
    test_file.write_text("not tracked yet")
    captured = _capture_snapshots(oxen_manager)

    oxen_manager.refresh_oxen_snapshot()

    snapshot = captured[0]
    assert snapshot.is_repo_clean is False
    assert "untracked.txt" in snapshot.untracked


def test_refresh_oxen_snapshot_with_staged_file_reports_added_and_dirty(tmp_path, monkeypatch):
    _ensure_qcoreapplication()
    monkeypatch.setattr("visverity.oxen.oxen_manager.oxen.is_configured", lambda: False)
    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    test_file = tmp_path / "staged.txt"
    test_file.write_text("staged content")
    oxen_manager.add(test_file)
    captured = _capture_snapshots(oxen_manager)

    oxen_manager.refresh_oxen_snapshot()

    snapshot = captured[0]
    assert snapshot.is_repo_clean is False
    assert len(snapshot.added) > 0


def test_refresh_oxen_snapshot_includes_current_user_when_configured(tmp_path, monkeypatch):
    _ensure_qcoreapplication()
    from visverity.oxen import oxen_manager as oxen_manager_module

    class _FakeOxenUser:
        name = "test-user"
        email = "test-user@example.com"

    monkeypatch.setattr(oxen_manager_module.oxen, "is_configured", lambda: True)
    monkeypatch.setattr(oxen_manager_module, "current_user", lambda: _FakeOxenUser())

    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    captured = _capture_snapshots(oxen_manager)

    oxen_manager.refresh_oxen_snapshot()

    snapshot = captured[0]
    assert snapshot.current_user is not None
    assert snapshot.current_user.name == "test-user"
    assert snapshot.current_user.email == "test-user@example.com"


def test_refresh_oxen_snapshot_raises_oxen_exception_on_failure(tmp_path, monkeypatch):
    _ensure_qcoreapplication()
    from visverity.oxen.oxen_exceptions import OxenException

    oxen_manager = OxenManager()
    oxen_manager.init(tmp_path)
    _make_initial_commit(oxen_manager, tmp_path)
    monkeypatch.setattr(
        oxen_manager.repo,
        "status",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    captured = _capture_snapshots(oxen_manager)

    with pytest.raises(OxenException):
        oxen_manager.refresh_oxen_snapshot()

    assert captured == []