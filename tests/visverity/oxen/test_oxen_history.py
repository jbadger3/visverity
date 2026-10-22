from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from visverity.oxen.oxen_exceptions import OxenRepoNotSetError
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
    assert manager.log(limit=1)[0].message == "second"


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
