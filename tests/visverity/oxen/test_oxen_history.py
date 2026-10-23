from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from visverity.oxen.oxen_exceptions import OxenException, OxenRepoNotSetError
from visverity.oxen.oxen_manager import (
    OxenManager,
    is_commit_id_branch_name,
    parse_oxen_timestamp,
)


def _commit(manager: OxenManager, root: Path, name: str, content: str, message: str) -> None:
    (root / name).write_text(content)
    manager.repo.add(str(root / name))
    manager.repo.commit(message)


def test_parse_oxen_timestamp_reads_oxen_format() -> None:
    parsed = parse_oxen_timestamp("2026-10-22 19:09:14.22840876 +00:00:00")

    assert parsed is not None
    assert (parsed.year, parsed.month, parsed.day, parsed.hour, parsed.minute, parsed.second) == (2026, 10, 22, 19, 9, 14)
    assert parsed.microsecond == 228408
    assert parsed.utcoffset() == timedelta(0)


def test_parse_oxen_timestamp_handles_offset_and_missing_fraction() -> None:
    parsed = parse_oxen_timestamp("2026-01-02 03:04:05 -05:30:00")

    assert parsed is not None
    assert parsed.microsecond == 0
    assert parsed.utcoffset() == -timedelta(hours=5, minutes=30)


def test_parse_oxen_timestamp_returns_none_for_garbage() -> None:
    assert parse_oxen_timestamp("yesterday") is None


def test_is_commit_id_branch_name() -> None:
    assert is_commit_id_branch_name("762df6003660d857caade57e2226c4ec")
    assert is_commit_id_branch_name("627e443e740ad494201ef50867d920e")
    assert not is_commit_id_branch_name("main")
    assert not is_commit_id_branch_name("762df600")


def test_log_without_repo_raises() -> None:
    with pytest.raises(OxenRepoNotSetError):
        OxenManager().log()


def test_log_returns_newest_first_with_parents(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "first")
    _commit(manager, tmp_path, "a.txt", "2", "second")

    commits = manager.log()

    assert [commit.message for commit in commits] == ["second", "first"]
    assert commits[0].parent_ids == (commits[1].id,)
    assert commits[1].parent_ids == ()
    assert commits[0].timestamp is not None
    assert commits[0].short_id == commits[0].id[:7]


def test_log_marks_merge_commits(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")
    manager.repo.checkout("feat", create=True)
    _commit(manager, tmp_path, "b.txt", "feat", "on feat")
    manager.repo.checkout("main")
    _commit(manager, tmp_path, "c.txt", "main", "on main")
    manager.repo.merge("feat")

    commits = manager.log()

    merge = commits[0]
    assert merge.is_merge
    assert len(merge.parent_ids) == 2
    assert {commit.message for commit in commits} >= {"base", "on feat", "on main"}


def test_list_branches_marks_current_and_hides_commit_id_branches(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")
    manager.repo.checkout("feat", create=True)
    manager.repo.checkout("main")
    base_id = manager.log()[0].id
    # Oxen raises while still creating a branch named after the commit id.
    with pytest.raises(ValueError):
        manager.repo.checkout(base_id)
    manager.repo.checkout("main")

    branches = manager.list_branches()

    assert {branch.name for branch in branches} == {"main", "feat"}
    assert [branch.name for branch in branches if branch.is_current] == ["main"]


def _root_id(manager: OxenManager) -> str:
    # Commits made within the same second can come back in either order, so find the root by parentage.
    return next(commit.id for commit in manager.log() if not commit.parent_ids)


def _manager_on_feature_branch(tmp_path: Path) -> OxenManager:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")
    manager.repo.checkout("feat", create=True)
    _commit(manager, tmp_path, "b.txt", "feat", "on feat")
    return manager


def test_checkout_branch_switches_when_clean(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    manager.checkout_branch("main")

    assert [branch.name for branch in manager.list_branches() if branch.is_current] == ["main"]
    assert not (tmp_path / "b.txt").exists()


@pytest.mark.parametrize("change", ["modified", "untracked", "added"])
def test_checkout_branch_refuses_pending_changes(tmp_path: Path, change: str) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    if change == "modified":
        (tmp_path / "a.txt").write_text("changed")
    elif change == "untracked":
        (tmp_path / "new.txt").write_text("x")
    else:
        (tmp_path / "new.txt").write_text("x")
        manager.repo.add(str(tmp_path / "new.txt"))

    with pytest.raises(OxenException) as excinfo:
        manager.checkout_branch("main")

    assert excinfo.value.title == "Oxen Pending Changes"
    assert [branch.name for branch in manager.list_branches() if branch.is_current] == ["feat"]


def test_checkout_unknown_branch_raises(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    with pytest.raises(OxenException):
        manager.checkout_branch("nope")


def test_create_branch_switches_to_new_branch(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    manager.create_branch("  topic ")

    assert [branch.name for branch in manager.list_branches() if branch.is_current] == ["topic"]


@pytest.mark.parametrize("name", ["", "   ", "762df6003660d857caade57e2226c4ec", "main"])
def test_create_branch_rejects_bad_names(tmp_path: Path, name: str) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    with pytest.raises(OxenException):
        manager.create_branch(name)

    assert [branch.name for branch in manager.list_branches() if branch.is_current] == ["feat"]


def test_create_branch_refuses_pending_changes(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    (tmp_path / "new.txt").write_text("x")

    with pytest.raises(OxenException) as excinfo:
        manager.create_branch("topic")

    assert excinfo.value.title == "Oxen Pending Changes"
    assert {branch.name for branch in manager.list_branches()} == {"main", "feat"}


def test_checkout_commit_detaches_then_returning_removes_the_temporary_branch(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    base_id = _root_id(manager)

    manager.checkout_commit(base_id)

    assert not (tmp_path / "b.txt").exists()
    assert [commit.message for commit in manager.log()] == ["base"]
    assert not any(branch.is_current for branch in manager.list_branches())

    manager.checkout_branch("feat")

    assert {branch.name for branch in manager.repo.branches()} == {"main", "feat"}
    assert (tmp_path / "b.txt").exists()


def test_checkout_commit_refuses_pending_changes(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    (tmp_path / "a.txt").write_text("changed")

    with pytest.raises(OxenException) as excinfo:
        manager.checkout_commit(_root_id(manager))

    assert excinfo.value.title == "Oxen Pending Changes"


def test_merge_branch_brings_in_other_branch_commits(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_branch("main")

    manager.merge_branch("feat")

    assert (tmp_path / "b.txt").exists()
    assert "on feat" in {commit.message for commit in manager.log()}


def test_merge_branch_rejects_self_pending_and_detached(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    with pytest.raises(OxenException):
        manager.merge_branch("feat")

    (tmp_path / "new.txt").write_text("x")
    with pytest.raises(OxenException) as excinfo:
        manager.merge_branch("main")
    assert excinfo.value.title == "Oxen Pending Changes"
    (tmp_path / "new.txt").unlink()

    manager.checkout_commit(_root_id(manager))
    with pytest.raises(OxenException):
        manager.merge_branch("feat")


def test_pending_changes_include_unstaged_edits_and_deletions(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")
    _commit(manager, tmp_path, "b.txt", "1", "second")
    (tmp_path / "a.txt").write_text("22")
    (tmp_path / "b.txt").unlink()
    (tmp_path / "c.txt").write_text("new")

    added, removed, modified, untracked = manager._read_pending_changes()

    assert (added, removed, modified, untracked) == ((), ("b.txt",), ("a.txt",), ("c.txt",))


def test_reopening_a_repo_releases_the_previous_handle(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")

    manager.open(tmp_path)
    manager.close()
    manager.open(tmp_path)

    assert [commit.message for commit in manager.log()] == ["base"]


def test_history_while_detached_keeps_commits_ahead_of_head(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    root = _root_id(manager)

    assert not manager.history().is_detached

    manager.checkout_commit(root)
    view = manager.history()

    assert view.is_detached
    assert view.head_id == root
    assert [commit.message for commit in view.commits] == ["on feat", "base"]
    assert manager.detached_origin() == "feat"

    manager.checkout_branch("feat")
    view = manager.history()

    assert not view.is_detached
    assert manager.detached_origin() is None
    assert view.head_id == view.commits[0].id


def test_stepping_forward_while_detached_keeps_the_remembered_history(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    tip_id = manager.log()[0].id
    manager.checkout_commit(_root_id(manager))

    manager.checkout_commit(tip_id)
    view = manager.history()

    assert view.is_detached
    assert view.head_id == tip_id
    assert [commit.message for commit in view.commits] == ["on feat", "base"]
    assert manager.detached_origin() == "feat"
    assert {branch.name for branch in manager.repo.branches()} == {"main", "feat", tip_id}


def test_creating_a_branch_from_a_detached_head_ends_the_detached_state(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_commit(_root_id(manager))

    manager.create_branch("topic")

    assert not manager.is_detached()
    assert manager.detached_origin() is None
    assert [branch.name for branch in manager.list_branches() if branch.is_current] == ["topic"]
    assert [commit.message for commit in manager.history().commits] == ["base"]


def test_detached_history_after_reopening_falls_back_to_commits_reachable_from_head(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    root = _root_id(manager)
    manager.checkout_commit(root)
    manager.close()

    reopened = OxenManager()
    reopened.open(tmp_path)
    view = reopened.history()

    assert view.is_detached
    assert view.head_id == root
    assert [commit.message for commit in view.commits] == ["base"]
    assert reopened.detached_origin() is None


def test_history_is_not_detached_on_a_branch(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    view = manager.history()

    assert not manager.is_detached()
    assert not view.is_detached
    assert [commit.message for commit in view.commits] == ["on feat", "base"]


def test_modified_paths_include_unstaged_and_staged_edits(tmp_path: Path) -> None:
    manager = OxenManager()
    manager.init(tmp_path)
    _commit(manager, tmp_path, "a.txt", "1", "base")
    _commit(manager, tmp_path, "b.txt", "1", "second")
    (tmp_path / "a.txt").write_text("22")
    (tmp_path / "b.txt").write_text("22")
    manager.repo.add(str(tmp_path / "b.txt"))

    assert set(manager.modified_paths()) == {"a.txt", "b.txt"}


def test_is_branch_merged_reflects_reachability_from_head(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_branch("main")

    assert not manager.is_branch_merged("feat")
    assert manager.is_branch_merged("main")

    manager.merge_branch("feat")

    assert manager.is_branch_merged("feat")


def test_is_branch_merged_unknown_branch_raises(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    with pytest.raises(OxenException):
        manager.is_branch_merged("nope")


def test_delete_branch_removes_a_merged_branch(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_branch("main")
    manager.merge_branch("feat")

    manager.delete_branch("feat")

    assert {branch.name for branch in manager.list_branches()} == {"main"}


def test_delete_branch_refuses_unmerged_branch(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_branch("main")

    with pytest.raises(OxenException):
        manager.delete_branch("feat")

    assert {branch.name for branch in manager.list_branches()} == {"main", "feat"}


def test_delete_branch_refuses_main_current_and_unknown(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)

    with pytest.raises(OxenException):  # current branch
        manager.delete_branch("feat")
    manager.checkout_branch("main")
    with pytest.raises(OxenException):  # protected and current
        manager.delete_branch("main")
    manager.checkout_branch("feat")
    with pytest.raises(OxenException):  # protected, not current
        manager.delete_branch("main")
    with pytest.raises(OxenException):
        manager.delete_branch("nope")

    assert {branch.name for branch in manager.list_branches()} == {"main", "feat"}


def test_is_branch_merged_while_detached_uses_the_detached_commit(tmp_path: Path) -> None:
    manager = _manager_on_feature_branch(tmp_path)
    manager.checkout_commit(_root_id(manager))

    assert manager.is_branch_merged("main")
    assert not manager.is_branch_merged("feat")
