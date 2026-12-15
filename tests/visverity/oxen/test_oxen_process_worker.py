from io import StringIO
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
import pytest

from visverity.oxen.oxen_process_worker import OxenProcessWorker

pytestmark = pytest.mark.usefixtures("oxen_test_user")


def test_worker_correlates_responses_and_closes_on_eof(tmp_path):
    (tmp_path / ".oxen").mkdir()
    opened = []

    def repo_factory(path):
        opened.append(path)
        return object()

    output = StringIO()
    input_stream = StringIO(
        json.dumps({"id": 1, "action": "open", "data": {"path": str(tmp_path)}}) + "\n"
    )
    worker = OxenProcessWorker(input_stream, output, repo_factory=repo_factory)
    worker.run()
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[0] == {"type": "ready", "protocol_version": 1}
    assert len(responses) == 2
    assert responses[1]["id"] == 1
    assert responses[1]["type"] == "result"
    assert responses[1]["result"] == {}
    assert opened == [str(tmp_path)]
    assert worker._repo is None


def _worker_request(worker, output, action, data=None):
    output.seek(0)
    output.truncate()
    worker.handle_request(
        {"id": 1, "action": action, "data": {} if data is None else data}
    )
    return json.loads(output.getvalue())


def test_complete_checkout_restores_only_missing_project_directories(tmp_path):
    existing = tmp_path / "annotations"
    existing.mkdir()
    (existing / "keep.jsonl").write_text("unchanged")
    restored = []
    worker = OxenProcessWorker(StringIO(), StringIO())
    worker._repo = SimpleNamespace(
        path=str(tmp_path),
        status=lambda: SimpleNamespace(
            unstaged_removed_files=lambda: ["media", "annotations", "notes.txt"]
        ),
        restore=restored.append,
    )

    assert worker._complete_checkout({}) == {}
    assert restored == [str(tmp_path / "media")]
    assert (existing / "keep.jsonl").read_text() == "unchanged"


@pytest.fixture(scope="module")
def shared_worker_session(oxen_test_user):
    from tempfile import TemporaryFile

    with (
        TemporaryFile() as diagnostics,
        subprocess.Popen(
            [sys.executable, "-u", "-m", "visverity.oxen.oxen_process_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=diagnostics,
            text=True,
            encoding="utf-8",
            bufsize=1,
        ) as process,
    ):
        assert process.stdin is not None and process.stdout is not None
        lines: Queue[str | None] = Queue()

        def read_stdout():
            try:
                for line in process.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        reader = Thread(target=read_stdout, daemon=True)
        reader.start()

        def read_response(timeout, description):
            try:
                line = lines.get(timeout=timeout)
            except Empty:
                pytest.fail(f"{description} timed out")
            assert line is not None, f"Worker exited before {description}"
            return json.loads(line)

        try:
            assert read_response(15, "Worker startup") == {
                "type": "ready",
                "protocol_version": 1,
            }
            request_id = 0

            def request(action, data=None, *, expect_error=False):
                nonlocal request_id
                request_id += 1
                process.stdin.write(
                    json.dumps(
                        {
                            "id": request_id,
                            "action": action,
                            "data": {} if data is None else data,
                        }
                    )
                    + "\n"
                )
                process.stdin.flush()
                response = read_response(30, f"Worker request {action}")
                assert response["id"] == request_id
                assert response["type"] == ("error" if expect_error else "result"), (
                    response
                )
                return response["error"] if expect_error else response["result"]

            yield request
        finally:
            try:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            finally:
                reader.join(timeout=15)
                assert not reader.is_alive(), "Worker stdout reader did not stop"


@pytest.fixture
def worker_session(shared_worker_session):
    worker = shared_worker_session
    assert worker("read_oxen_snapshot")["snapshot"]["branch_name"] == "No repo set"
    assert worker("detached_origin")["origin"] is None
    try:
        yield worker
    finally:
        assert worker("close") == {}


def _commit_file(worker, root, filename, content, message):
    target = root / filename
    target.write_text(content)
    worker("stage", {"paths": [filename]})
    worker("commit", {"message": message})
    return next(
        commit["id"]
        for commit in worker("log")["commits"]
        if commit["message"] == message
    )


def test_native_staging_excludes_temporary_recovery_files(worker_session, tmp_path):
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "project")
    recovery = project.path / ".visverity-recovery"
    for relative in (
        "upgrade/index.sqlite",
        "archive-metadata/journal.json",
        "archive-metadata/new/classes.csv",
        "rebuild-abandoned/index.sqlite",
    ):
        path = recovery / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"temporary")
    worker_session("init", {"path": str(project.path)})
    worker_session("stage_all")

    snapshot = worker_session("read_oxen_snapshot")["snapshot"]

    paths = [path for path, _status in snapshot["staged"] + snapshot["unstaged"]]
    assert any("manifest.jsonl" in path for path in paths)
    assert not any(path.startswith(".visverity-recovery") for path in paths)
    assert not any(path.startswith("project_index.sqlite") for path in paths)


def test_native_checkout_initial_empty_project_rebuilds_index(worker_session, tmp_path):
    from visverity.projects.project import Project
    from visverity.projects.schema import TABLE_NAMES

    project = Project.create(tmp_path / "project")
    worker = worker_session
    worker("init", {"path": str(project.path)})
    for path in (
        project.project_descriptor_path,
        project.oxenignore_path,
        project.metadata_dir,
        project.annotations_dir,
        project.media_dir,
    ):
        worker("add", {"path": str(path)})
    worker("commit", {"message": "Initial project commit."})
    initial = worker("log")["commits"][0]["id"]

    (project.media_dir / "a.png").write_bytes(b"image")
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="car", color="#ff0000")
        index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    project.archive_project_index()
    worker("stage_all")
    worker("commit", {"message": "Add media"})

    worker("checkout_commit", {"commit_id": initial})

    assert not (project.media_dir / "a.png").exists()
    assert {path.stem for path in project.metadata_dir.glob("*.csv")} == set(
        TABLE_NAMES
    )
    project.rehydrate_project_index()
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
        connection = index._get_connection()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT COUNT(*) FROM media_fts").fetchone()[0] == 0
    finally:
        index.close()
    snapshot = worker("read_oxen_snapshot")["snapshot"]
    assert snapshot["is_repo_clean"], snapshot


def test_native_branch_checkout_merge_delete_and_detached_history(
    worker_session, tmp_path
):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    base = _commit_file(worker, tmp_path, "base.txt", "base", "base")
    worker("create_branch", {"name": "  feature  "})
    tip = _commit_file(worker, tmp_path, "feature.txt", "feature", "feature")
    worker("checkout_branch", {"name": "main"})
    assert not (tmp_path / "feature.txt").exists()
    assert not worker("is_branch_merged", {"name": "feature"})["value"]
    assert (
        worker("delete_branch", {"name": "feature"}, expect_error=True)["title"]
        == "Oxen Delete Branch Failed"
    )
    worker("merge_branch", {"name": "feature"})
    assert (tmp_path / "feature.txt").read_text() == "feature"
    assert worker("is_branch_merged", {"name": "feature"})["value"]
    worker("delete_branch", {"name": "feature"})
    assert [branch["name"] for branch in worker("list_branches")["branches"]] == [
        "main"
    ]

    worker("checkout_commit", {"commit_id": base})
    assert not (tmp_path / "feature.txt").exists()
    assert worker("is_detached")["value"]
    assert worker("detached_origin")["origin"] == "main"
    history = worker("history")["history"]
    assert history["head_id"] == base
    assert [commit["message"] for commit in history["commits"]] == ["feature", "base"]
    assert len(worker("log")["commits"]) == 1
    refreshed = worker("refresh", {"include_history": True})
    assert refreshed["history"] == history
    assert refreshed["detached_origin"] == "main"
    worker("checkout_commit", {"commit_id": tip})
    assert worker("detached_origin")["origin"] == "main"
    assert len(worker("history")["history"]["commits"]) == 2
    worker("create_branch", {"name": "topic"})
    assert not worker("is_detached")["value"]
    assert worker("detached_origin")["origin"] is None
    assert {
        name for name, commit_id in worker("read_oxen_snapshot")["snapshot"]["branches"]
    } == {"main", "topic"}
    assert (
        worker("delete_branch", {"name": "main"}, expect_error=True)["title"]
        == "Oxen Delete Branch Failed"
    )
    assert (
        worker("delete_branch", {"name": "topic"}, expect_error=True)["title"]
        == "Oxen Delete Branch Failed"
    )
    worker("checkout_commit", {"commit_id": base})
    assert len(worker("history")["history"]["commits"]) == 2
    worker("close")
    assert worker("detached_origin")["origin"] is None
    worker("open", {"path": str(tmp_path)})
    assert worker("is_detached")["value"]
    assert worker("detached_origin")["origin"] is None
    assert len(worker("history")["history"]["commits"]) == 1


def test_native_snapshot_identifies_commit_checkouts_after_reopen(
    worker_session, tmp_path
):
    from visverity.oxen.oxen_types import snapshot_from_dict

    worker = worker_session

    def snapshot():
        return snapshot_from_dict(worker("read_oxen_snapshot")["snapshot"])

    worker("init", {"path": str(tmp_path)})
    base = _commit_file(worker, tmp_path, "base.txt", "base", "base")
    assert not snapshot().is_detached

    worker("checkout_commit", {"commit_id": base})
    detached = snapshot()
    assert detached.is_detached
    assert detached.commit_id == base
    assert detached.is_repo_clean
    assert worker("refresh", {"include_history": False})["snapshot"]["is_detached"]

    worker("close")
    worker("open", {"path": str(tmp_path)})
    reopened = snapshot()
    assert reopened.is_detached
    assert reopened.commit_id == base
    assert worker("detached_origin")["origin"] is None

    worker("create_branch", {"name": "experiment"})
    branch = snapshot()
    assert not branch.is_detached
    assert branch.branch_name == "experiment"
    assert branch.commit_id == base
    _commit_file(worker, tmp_path, "experiment.txt", "experiment", "experiment")

    worker("checkout_branch", {"name": "main"})
    older_branch = snapshot()
    assert not older_branch.is_detached
    assert older_branch.branch_name == "main"
    assert older_branch.commit_id == base
    assert older_branch.is_repo_clean
    assert (tmp_path / "base.txt").read_text() == "base"
    assert not (tmp_path / "experiment.txt").exists()


def test_native_historical_rehydrate_round_trip_leaves_tracked_files_clean(
    worker_session, tmp_path, legacy_archive
):
    from visverity.projects.project import Project
    from visverity.projects.project_index import ProjectIndex

    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 7, "name": "historical"}])
    (project.media_dir / "sample.png").write_bytes(b"sample")
    project.archive_project_index()
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    project.oxenignore_path.write_bytes(
        b"project_index.sqlite\nproject_index.sqlite-*\n"
    )
    worker = worker_session
    worker("init", {"path": str(project.path)})
    worker("stage_all")
    worker("commit", {"message": "legacy"})
    historical_id = worker("log")["commits"][0]["id"]

    current = Project.open(project.path, allow_upgrade=True)
    current.save_classes([{"id": 7, "name": "current"}])
    current.archive_project_index()
    worker("stage_all")
    worker("commit", {"message": "current"})

    for target, detached, expected in (
        (historical_id, True, "historical"),
        ("main", False, "current"),
    ):
        worker(
            "checkout_commit" if detached else "checkout_branch",
            {"commit_id" if detached else "name": target},
        )
        before = {
            path.relative_to(project.path).as_posix(): path.read_bytes()
            for path in project.path.rglob("*")
            if path.is_file()
            and ".oxen" not in path.relative_to(project.path).parts
            and not path.name.startswith(project.index_path.name)
        }

        project.rehydrate_project_index(historical=True)

        index = ProjectIndex(project.index_path)
        try:
            assert index.list_classes()[0].name == expected
        finally:
            index.close()
        assert all(
            (project.path / relative).read_bytes() == contents
            for relative, contents in before.items()
        )
        snapshot = worker("read_oxen_snapshot")["snapshot"]
        assert snapshot["is_repo_clean"], snapshot
        assert snapshot["is_detached"] is detached


@pytest.mark.parametrize("change", ["modified", "untracked", "staged"])
def test_native_revision_changes_refuse_dirty_tree(worker_session, tmp_path, change):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    base = _commit_file(worker, tmp_path, "base.txt", "base", "base")
    if change == "modified":
        (tmp_path / "base.txt").write_text("modified")
    else:
        (tmp_path / "new.txt").write_text("new")
        if change == "staged":
            worker("stage", {"paths": ["new.txt"]})
    for action, data in (
        ("create_branch", {"name": "topic"}),
        ("checkout_branch", {"name": "missing"}),
        ("checkout_commit", {"commit_id": base}),
        ("merge_branch", {"name": "main"}),
        ("ensure_clean", {"action": "testing"}),
    ):
        assert (
            worker(action, data, expect_error=True)["title"] == "Oxen Pending Changes"
        )
    assert worker("read_oxen_snapshot")["snapshot"]["branch_name"] == "main"


def test_native_divergent_merge_preserves_both_parents(worker_session, tmp_path):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    _commit_file(worker, tmp_path, "base.txt", "base", "base")
    worker("create_branch", {"name": "feature"})
    feature = _commit_file(worker, tmp_path, "feature.txt", "feature", "feature")
    worker("checkout_branch", {"name": "main"})
    main = _commit_file(worker, tmp_path, "main.txt", "main", "main")
    worker("merge_branch", {"name": "feature"})
    assert set(worker("log")["commits"][0]["parent_ids"]) == {feature, main}
    assert worker("is_branch_merged", {"name": "feature"})["value"]
    assert worker("read_oxen_snapshot")["snapshot"]["is_repo_clean"]


def test_native_merge_rejects_self_and_detached_state(worker_session, tmp_path):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    base = _commit_file(worker, tmp_path, "base.txt", "base", "base")
    assert (
        worker("merge_branch", {"name": "main"}, expect_error=True)["title"]
        == "Oxen Merge Failed"
    )
    worker("checkout_commit", {"commit_id": base})
    assert (
        worker("merge_branch", {"name": "main"}, expect_error=True)["title"]
        == "Oxen Merge Failed"
    )
    assert worker("is_detached")["value"]


def test_pending_merge_blocks_commit_and_revision_changes(worker_session, tmp_path):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    base = _commit_file(worker, tmp_path, "base.txt", "base", "base")
    (tmp_path / ".oxen" / "MERGE_HEAD").write_text(base)
    assert worker("merge_in_progress")["value"]
    for action, data in (
        ("commit", {"message": "no accidental merge commit"}),
        ("ensure_no_merge", {"action": "testing"}),
        ("ensure_clean", {"action": "testing"}),
        ("create_branch", {"name": "topic"}),
        ("checkout_branch", {"name": "main"}),
        ("checkout_commit", {"commit_id": base}),
        ("merge_branch", {"name": "main"}),
    ):
        assert (
            worker(action, data, expect_error=True)["title"] == "Oxen Merge In Progress"
        )
    assert len(worker("log")["commits"]) == 1


def test_native_single_discard_and_remove(worker_session, tmp_path):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    _commit_file(worker, tmp_path, "tracked.txt", "original", "base")
    (tmp_path / "tracked.txt").write_text("modified")
    assert worker("discard_changes", {"rel_path": "tracked.txt", "letter": "M"}) == {
        "item": {"rel_path": "tracked.txt", "letter": "M"},
    }
    assert (tmp_path / "tracked.txt").read_text() == "original"
    worker("remove", {"path": str(tmp_path / "tracked.txt"), "staged": False})
    assert worker("read_oxen_snapshot")["snapshot"]["unstaged"] == [
        ["tracked.txt", "D"]
    ]
    worker("discard_changes", {"rel_path": "tracked.txt", "letter": "D"})
    worker("remove", {"path": str(tmp_path / "tracked.txt"), "staged": True})
    assert (tmp_path / "tracked.txt").read_text() == "original"
    directory = tmp_path / "untracked-directory"
    directory.mkdir()
    (directory / "new.txt").write_text("new")
    worker("remove", {"path": str(directory), "staged": False})
    assert not directory.exists()


def test_native_conflicting_merge_rolls_back(worker_session, tmp_path):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    _commit_file(worker, tmp_path, "shared.txt", "base\n", "base")
    worker("create_branch", {"name": "feature"})
    _commit_file(worker, tmp_path, "shared.txt", "feature\n", "feature")
    worker("checkout_branch", {"name": "main"})
    _commit_file(worker, tmp_path, "shared.txt", "main\n", "main")
    error = worker("merge_branch", {"name": "feature"}, expect_error=True)
    assert error["title"] == "Oxen Merge Conflicts"
    assert (tmp_path / "shared.txt").read_text() == "main\n"
    assert not worker("merge_in_progress")["value"]
    assert worker("read_oxen_snapshot")["snapshot"]["is_repo_clean"]
    assert worker("abort_merge") == {}


def test_native_stage_deleted_file_and_unstage_preserve_working_tree(
    worker_session, tmp_path
):
    worker = worker_session
    worker("init", {"path": str(tmp_path)})
    _commit_file(worker, tmp_path, "deleted.txt", "original", "base")
    (tmp_path / "deleted.txt").unlink()
    worker("stage", {"paths": ["deleted.txt"]})
    assert worker("read_oxen_snapshot")["snapshot"]["staged"] == [["deleted.txt", "D"]]
    worker("unstage_all")
    snapshot = worker("read_oxen_snapshot")["snapshot"]
    assert snapshot["staged"] == []
    assert snapshot["unstaged"] == [["deleted.txt", "D"]]
    assert not (tmp_path / "deleted.txt").exists()


def test_abort_merge_restores_and_cleans_without_implicit_refresh(tmp_path):
    metadata = tmp_path / ".oxen"
    metadata.mkdir()
    (metadata / "MERGE_HEAD").write_text("pending")
    (metadata / "merge").mkdir()
    calls = []
    repo = SimpleNamespace(
        path=str(tmp_path),
        status=lambda: SimpleNamespace(
            added_files=lambda: ["added.txt"],
            modified_files=lambda: [],
            removed_files=lambda: [],
            unstaged_modified_files=lambda: ["modified.txt"],
            unstaged_removed_files=lambda: [],
        ),
        restore=lambda path, **kwargs: calls.append(("restore", path, kwargs)),
        clean=lambda **kwargs: calls.append(("clean", kwargs)),
    )
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker._repo = repo
    assert _worker_request(worker, output, "abort_merge")["type"] == "result"
    assert calls == [
        ("restore", str(tmp_path / "added.txt"), {"staged": True}),
        ("restore", str(tmp_path / "added.txt"), {}),
        ("restore", str(tmp_path / "modified.txt"), {}),
        ("clean", {"force": True}),
    ]
    assert not (metadata / "MERGE_HEAD").exists()
    assert not (metadata / "merge").exists()


@pytest.mark.parametrize(
    "action, data",
    [
        ("checkout_branch", {"name": "main"}),
        ("checkout_commit", {"commit_id": "a" * 32}),
        ("create_branch", {"name": "topic"}),
        ("delete_branch", {"name": "topic"}),
        ("merge_branch", {"name": "topic"}),
        ("abort_merge", {}),
        ("ensure_clean", {"action": "testing"}),
        ("is_branch_merged", {"name": "topic"}),
    ],
)
def test_revision_operations_require_repository(action, data):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    assert (
        _worker_request(worker, output, action, data)["error"]["code"]
        == "repository_not_open"
    )


def test_revision_queries_without_repository():
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    for action in ("is_detached", "merge_in_progress"):
        assert _worker_request(worker, output, action)["result"] == {"value": False}
    assert _worker_request(worker, output, "detached_origin")["result"] == {
        "origin": None
    }
    assert (
        _worker_request(worker, output, "ensure_no_merge", {"action": "testing"})[
            "type"
        ]
        == "result"
    )


@pytest.mark.parametrize(
    "action, data",
    [
        ("create_branch", {"name": " "}),
        ("create_branch", {"name": "a" * 32}),
        ("delete_branch", {"name": None}),
        ("checkout_commit", {"commit_id": "not-a-commit"}),
        ("ensure_clean", {"action": 1}),
        ("merge_branch", {"name": "bad\0name"}),
    ],
)
def test_revision_arguments_are_validated(action, data):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    assert (
        _worker_request(worker, output, action, data)["error"]["code"]
        == "invalid_request"
    )


def test_discard_batch_uses_restore_then_clean_and_returns_items(tmp_path):
    calls = []
    repo = SimpleNamespace(
        path=str(tmp_path),
        restore=lambda path, **kwargs: calls.append(("restore", path, kwargs)),
        clean=lambda paths, force: calls.append(("clean", paths, force)),
    )
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker._repo = repo
    items = [
        ["added.txt", "A"],
        ["untracked.txt", "U"],
        ["changed.txt", "M"],
        ["deleted.txt", "D"],
    ]
    response = _worker_request(worker, output, "discard_many", {"items": items})
    assert response["result"]["items"] == [
        {"rel_path": path, "letter": letter} for path, letter in items
    ]
    assert calls == [
        ("restore", str(tmp_path / "added.txt"), {"staged": True}),
        ("clean", [str(tmp_path / "added.txt"), str(tmp_path / "untracked.txt")], True),
        ("restore", str(tmp_path / "changed.txt"), {}),
        ("restore", str(tmp_path / "deleted.txt"), {}),
    ]


@pytest.mark.parametrize(
    "items",
    [None, "path", [["file"]], [["file", "X"]], [["../escape", "U"]], [[".oxen", "U"]]],
)
def test_invalid_discard_batch_is_rejected_before_execution(items):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    assert (
        _worker_request(worker, output, "discard_many", {"items": items})["error"][
            "code"
        ]
        == "invalid_request"
    )


@pytest.mark.parametrize(
    "action, data",
    [
        ("discard_changes", {"rel_path": "image.txt", "letter": "M"}),
        ("discard_many", {"items": [["image.txt", "M"]]}),
        ("modified_paths", {}),
        ("remove", {"path": str(Path.cwd() / "image.txt"), "staged": False}),
    ],
)
def test_discard_and_remove_require_repository(action, data):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    assert (
        _worker_request(worker, output, action, data)["error"]["code"]
        == "repository_not_open"
    )


def test_subprocess_discard_restores_tracked_files_and_deletes_added_files(
    worker_session, tmp_path
):
    tracked = tmp_path / "tracked.txt"
    deleted = tmp_path / "deleted.txt"
    tracked.write_text("original")
    deleted.write_text("restore me")
    worker_session("init", {"path": str(tmp_path)})
    worker_session("stage_all")
    worker_session("commit", {"message": "base"})
    worker_session("close")
    tracked.write_text("modified")
    deleted.unlink()
    (tmp_path / "added.txt").write_text("added")
    (tmp_path / "untracked.txt").write_text("untracked")
    worker_session("open", {"path": str(tmp_path)})
    worker_session("stage", {"paths": ["added.txt"]})
    assert worker_session("modified_paths")["paths"] == ["tracked.txt"]
    result = worker_session(
        "discard_many",
        {
            "items": [
                ["tracked.txt", "M"],
                ["deleted.txt", "D"],
                ["added.txt", "A"],
                ["untracked.txt", "U"],
            ]
        },
    )
    assert len(result["items"]) == 4
    assert worker_session("read_oxen_snapshot")["snapshot"]["is_repo_clean"]
    assert tracked.read_text() == "original"
    assert deleted.read_text() == "restore me"
    assert not (tmp_path / "added.txt").exists()
    assert not (tmp_path / "untracked.txt").exists()


def test_remove_refuses_repository_metadata_and_outside_targets(tmp_path):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    worker._repo = SimpleNamespace(path=str(tmp_path))
    for path in (tmp_path, tmp_path / ".oxen", tmp_path.parent / "outside"):
        response = _worker_request(
            worker, output, "remove", {"path": str(path), "staged": False}
        )
        assert response["type"] == "error"
    assert tmp_path.exists()


@pytest.mark.parametrize("action", ["stage", "unstage", "stage_all", "unstage_all"])
def test_staging_requires_repository(action):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    data = {"paths": ["image.txt"]} if action in ("stage", "unstage") else {}
    response = _worker_request(worker, output, action, data)
    assert response["error"]["code"] == "repository_not_open"


@pytest.mark.parametrize(
    "path",
    [
        "../outside",
        "nested\\..\\outside",
        "/absolute",
        "\\rooted",
        "C:\\outside",
        "C:relative",
        "\\\\server\\share\\file",
        ".oxen/config",
        ".OXEN\\config",
        ".",
        "",
        1,
    ],
)
def test_staging_rejects_unsafe_paths_before_execution(path):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    response = _worker_request(worker, output, "stage", {"paths": ["valid.txt", path]})
    assert response["error"]["code"] == "invalid_request"


def test_staging_uses_correct_native_calls_without_refresh(tmp_path):
    calls = []
    existing = tmp_path / "existing.txt"
    existing.write_text("existing")
    repo = SimpleNamespace(
        path=str(tmp_path),
        add=lambda path: calls.append(("add", path)),
        rm=lambda path, staged: calls.append(("rm", path, staged)),
        restore=lambda path, staged: calls.append(("restore", path, staged)),
    )
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker._repo = repo
    for action, data in (
        ("stage", {"paths": ["existing.txt", "removed.txt"]}),
        ("unstage", {"paths": ["existing.txt", "removed.txt"]}),
        ("stage_all", {}),
        ("unstage_all", {}),
    ):
        assert _worker_request(worker, output, action, data)["type"] == "result"
    assert calls == [
        ("add", str(existing)),
        ("rm", str(tmp_path / "removed.txt"), True),
        ("restore", str(existing), True),
        ("restore", str(tmp_path / "removed.txt"), True),
        ("add", str(tmp_path)),
        ("restore", str(tmp_path), True),
    ]


def test_staging_validates_all_symlink_targets_before_mutating(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "repo"
    root.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    (root / "valid.txt").write_text("valid")
    calls = []
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    worker._repo = SimpleNamespace(path=str(root), add=lambda path: calls.append(path))
    response = _worker_request(
        worker, output, "stage", {"paths": ["valid.txt", "escape/file"]}
    )
    assert response["type"] == "error"
    assert calls == []


def test_subprocess_stage_and_unstage_round_trip(worker_session, tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("changes")
    actions = [
        ("init", {"path": str(tmp_path)}),
        ("stage", {"paths": ["file.txt"]}),
        ("read_oxen_snapshot", {}),
        ("unstage", {"paths": ["file.txt"]}),
        ("read_oxen_snapshot", {}),
        ("stage_all", {}),
        ("read_oxen_snapshot", {}),
        ("unstage_all", {}),
        ("read_oxen_snapshot", {}),
    ]
    results = [worker_session(action, data) for action, data in actions]
    for number in (3, 7):
        assert results[number - 1]["snapshot"]["staged"] == [["file.txt", "A"]]
    for number in (5, 9):
        assert results[number - 1]["snapshot"]["staged"] == []
        assert results[number - 1]["snapshot"]["untracked"] == ["file.txt"]
    assert target.read_text() == "changes"


@pytest.mark.parametrize(
    "payload, expected_id, code",
    [
        ([], None, "invalid_request"),
        ({"id": True, "action": "close", "data": {}}, None, "invalid_request"),
        ({"id": 0, "action": "close", "data": {}}, None, "invalid_request"),
        ({"id": 1, "action": "close", "data": {}, "extra": 1}, 1, "invalid_request"),
        (
            {"id": 2, "action": "open", "data": {"path": "relative"}},
            2,
            "invalid_request",
        ),
        ({"id": 3, "action": "open", "data": {"path": 1}}, 3, "invalid_request"),
        ({"id": 4, "action": "close", "data": {"extra": 1}}, 4, "invalid_request"),
        ({"id": 5, "action": "__dict__", "data": {}}, 5, "unknown_action"),
        ({"id": "6", "action": "close", "data": {}}, None, "invalid_request"),
        ({"id": 7, "action": "close"}, 7, "invalid_request"),
        ({"id": 8, "action": "close", "data": []}, 8, "invalid_request"),
        ({"id": 9, "action": [], "data": {}}, 9, "invalid_request"),
        ({"id": 10, "action": "open", "data": {}}, 10, "invalid_request"),
        ({"id": 11, "action": "not_supported", "data": {}}, 11, "unknown_action"),
        (
            {"id": 12, "action": "init", "data": {"path": "relative"}},
            12,
            "invalid_request",
        ),
        ({"id": 13, "action": "init", "data": {}}, 13, "invalid_request"),
        ({"id": 14, "action": "init", "data": {"path": 1}}, 14, "invalid_request"),
        (
            {"id": 15, "action": "add", "data": {"path": "relative"}},
            15,
            "invalid_request",
        ),
        ({"id": 16, "action": "add", "data": {"path": 1}}, 16, "invalid_request"),
        ({"id": 17, "action": "add", "data": {}}, 17, "invalid_request"),
        ({"id": 18, "action": "commit", "data": {}}, 18, "invalid_request"),
        ({"id": 19, "action": "commit", "data": {"message": 1}}, 19, "invalid_request"),
        (
            {"id": 20, "action": "commit", "data": {"message": " \n"}},
            20,
            "invalid_request",
        ),
        (
            {"id": 21, "action": "commit", "data": {"message": "bad\0message"}},
            21,
            "invalid_request",
        ),
        (
            {
                "id": 22,
                "action": "commit",
                "data": {"message": "commit", "refresh": True},
            },
            22,
            "invalid_request",
        ),
        ({"id": 23, "action": "refresh", "data": {}}, 23, "invalid_request"),
        (
            {"id": 24, "action": "refresh", "data": {"include_history": 1}},
            24,
            "invalid_request",
        ),
        (
            {"id": 25, "action": "read_oxen_snapshot", "data": {"extra": 1}},
            25,
            "invalid_request",
        ),
        ({"id": 26, "action": "history", "data": {"extra": 1}}, 26, "invalid_request"),
    ],
)
def test_invalid_requests_never_execute_operations(payload, expected_id, code):
    output = StringIO()
    worker = OxenProcessWorker(
        StringIO(),
        output,
        repo_factory=lambda path: pytest.fail("Unexpected repository access"),
    )
    worker.handle_request(payload)
    responses = output.getvalue().splitlines()
    assert len(responses) == 1
    response = json.loads(responses[0])
    assert response["id"] == expected_id
    assert response["type"] == "error"
    assert response["error"]["code"] == code


def test_worker_correlates_open_errors_and_continues(tmp_path):
    (tmp_path / ".oxen").mkdir()

    def fail(path):
        raise RuntimeError("failed open")

    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=fail)
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": "close", "data": {}})
    failed, succeeded = [json.loads(line) for line in output.getvalue().splitlines()]
    assert failed["id"] == 1
    assert failed["error"]["code"] == "repository_initialization_failed"
    assert failed["error"]["title"] == "Oxen Repository Initialization Failed"
    assert failed["error"]["details"] == "failed open"
    assert succeeded == {"id": 2, "type": "result", "result": {}}


def test_init_initializes_and_selects_repository(tmp_path):
    calls = []

    class RepositoryHandle:
        def __init__(self, path):
            calls.append(("create", path))

        def init(self):
            calls.append(("init",))

    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=RepositoryHandle)
    worker.handle_request({"id": 1, "action": "init", "data": {"path": str(tmp_path)}})
    assert calls == [("create", str(tmp_path)), ("init",)]
    assert isinstance(worker._repo, RepositoryHandle)
    assert json.loads(output.getvalue()) == {"id": 1, "type": "result", "result": {}}


def test_add_and_commit_execute_in_order_without_refresh(tmp_path):
    calls = []

    class RepositoryHandle:
        def __init__(self, path):
            self.path = path

        def init(self):
            calls.append(("init",))

        def add(self, path):
            calls.append(("add", path))

        def commit(self, message):
            calls.append(("commit", message))

    target = tmp_path / "file.txt"
    requests = [
        {"id": 1, "action": "init", "data": {"path": str(tmp_path)}},
        {"id": 2, "action": "add", "data": {"path": str(target)}},
        {"id": 3, "action": "commit", "data": {"message": "first\ncommit"}},
    ]
    output = StringIO()
    worker = OxenProcessWorker(
        StringIO("\n".join(json.dumps(payload) for payload in requests) + "\n"),
        output,
        repo_factory=RepositoryHandle,
    )
    worker.run()
    assert calls == [("init",), ("add", str(target)), ("commit", "first\ncommit")]
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[1:] == [
        {"id": request_id, "type": "result", "result": {}} for request_id in (1, 2, 3)
    ]


@pytest.mark.parametrize("action", ["add", "commit"])
def test_mutations_require_repository_and_continue_after_errors(tmp_path, action):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    data = (
        {"path": str(tmp_path / "file.txt")}
        if action == "add"
        else {"message": "commit"}
    )
    worker.handle_request({"id": 1, "action": action, "data": data})
    worker.handle_request({"id": 2, "action": "close", "data": {}})
    worker.handle_request({"id": 3, "action": action, "data": data})
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[0]["id"] == 1
    assert responses[0]["error"]["code"] == "repository_not_open"
    assert responses[1] == {"id": 2, "type": "result", "result": {}}
    assert responses[2]["id"] == 3
    assert responses[2]["error"]["code"] == "repository_not_open"


@pytest.mark.parametrize("action", ["add", "commit"])
def test_mutation_failure_returns_correlated_error_without_dropping_repository(
    tmp_path, action
):
    class RepositoryHandle:
        def __init__(self, path):
            self.path = path

        def init(self):
            pass

        def add(self, path):
            raise RuntimeError("could not add")

        def commit(self, message):
            raise RuntimeError("could not commit")

    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=RepositoryHandle)
    worker.handle_request({"id": 1, "action": "init", "data": {"path": str(tmp_path)}})
    selected = worker._repo
    data = (
        {"path": str(tmp_path / "file.txt")}
        if action == "add"
        else {"message": "commit"}
    )
    worker.handle_request({"id": 2, "action": action, "data": data})
    assert worker._repo is selected
    worker.handle_request({"id": 3, "action": "close", "data": {}})
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[1]["id"] == 2
    assert responses[1]["error"]["code"] == "operation_failed"
    assert responses[1]["error"]["title"] == f"Oxen {action.title()} Failed"
    assert responses[1]["error"]["message"] == f"could not {action}"
    assert responses[2] == {"id": 3, "type": "result", "result": {}}


def test_commit_refuses_pending_merge_before_native_call(tmp_path):
    class RepositoryHandle:
        def __init__(self, path):
            self.path = path

        def init(self):
            pass

        def commit(self, message):
            pytest.fail("Commit must not run while a merge is pending")

    metadata = tmp_path / ".oxen"
    metadata.mkdir()
    (metadata / "MERGE_HEAD").write_text("pending merge")
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=RepositoryHandle)
    worker.handle_request({"id": 1, "action": "init", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": "commit", "data": {"message": "commit"}})
    response = json.loads(output.getvalue().splitlines()[1])
    assert response["id"] == 2
    assert response["error"]["title"] == "Oxen Merge In Progress"
    assert (metadata / "MERGE_HEAD").exists()


@pytest.mark.parametrize("fail_during_creation", [True, False])
def test_failed_init_clears_repository_and_worker_continues(
    tmp_path, fail_during_creation
):
    class FailingRepository:
        def __init__(self, path):
            if fail_during_creation:
                raise RuntimeError("could not create handle")

        def init(self):
            raise RuntimeError("could not initialize repository")

    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=FailingRepository)
    worker._repo = object()
    worker.handle_request({"id": 1, "action": "init", "data": {"path": str(tmp_path)}})
    assert worker._repo is None
    worker.handle_request({"id": 2, "action": "close", "data": {}})
    failed, succeeded = [json.loads(line) for line in output.getvalue().splitlines()]
    assert failed["id"] == 1
    assert failed["error"]["code"] == "repository_initialization_failed"
    assert failed["error"]["details"] == (
        "could not create handle"
        if fail_during_creation
        else "could not initialize repository"
    )
    assert succeeded == {"id": 2, "type": "result", "result": {}}


def test_repository_is_released_before_switch_and_close(tmp_path):
    import weakref

    class RepositoryHandle:
        pass

    references = []

    def repo_factory(path):
        assert all(reference() is None for reference in references)
        repository = RepositoryHandle()
        references.append(weakref.ref(repository))
        return repository

    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (first, second):
        (root / ".oxen").mkdir(parents=True)
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=repo_factory)
    assert references == []
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(first)}})
    assert references[0]() is not None
    worker.handle_request({"id": 2, "action": "open", "data": {"path": str(second)}})
    assert references[0]() is None
    assert references[1]() is not None
    worker.handle_request({"id": 3, "action": "close", "data": {}})
    assert references[1]() is None
    assert [json.loads(line)["type"] for line in output.getvalue().splitlines()] == [
        "result"
    ] * 3


def test_invalid_arguments_preserve_repository_but_failed_open_clears_it(tmp_path):
    (tmp_path / ".oxen").mkdir()
    handle = object()
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: handle)
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": "open", "data": {"path": "relative"}})
    assert worker._repo is handle
    worker.handle_request(
        {"id": 3, "action": "open", "data": {"path": str(tmp_path / "missing")}}
    )
    assert worker._repo is None
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[1]["error"]["code"] == "invalid_request"
    assert responses[2]["error"]["code"] == "repository_initialization_failed"


def test_repository_is_released_on_broken_response_channel(tmp_path):
    (tmp_path / ".oxen").mkdir()

    class BrokenResponseStream(StringIO):
        def write(self, text):
            raise BrokenPipeError("parent exited")

    worker = OxenProcessWorker(
        StringIO(), StringIO(), repo_factory=lambda path: object()
    )
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    assert worker._repo is not None
    worker._output_stream = BrokenResponseStream()
    with pytest.raises(BrokenPipeError):
        worker.run()
    assert worker._repo is None


def _run_worker(lines: list[str]) -> tuple[list[dict], str]:
    result = subprocess.run(
        [sys.executable, "-u", "-m", "visverity.oxen.oxen_process_worker"],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return [json.loads(line) for line in result.stdout.splitlines()], result.stderr


def test_snapshot_without_repository_and_optional_history(worker_session):
    snapshot = worker_session("read_oxen_snapshot")
    without_history = worker_session("refresh", {"include_history": False})
    with_history = worker_session("refresh", {"include_history": True})
    assert snapshot["snapshot"]["branch_name"] == "No repo set"
    assert snapshot["snapshot"]["is_detached"] is False
    assert set(without_history) == {"snapshot"}
    assert with_history["history"] == {
        "commits": [],
        "head_id": None,
        "is_detached": False,
    }
    assert with_history["branches"] == []
    assert with_history["detached_origin"] is None


@pytest.mark.parametrize("action", ["log", "list_branches", "history"])
def test_history_reads_require_repository(action):
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: object())
    worker.handle_request({"id": 1, "action": action, "data": {}})
    response = json.loads(output.getvalue())
    assert response["id"] == 1
    assert response["error"]["code"] == "repository_not_open"


def test_snapshot_preserves_staged_and_unstaged_changes_and_expands_directories(
    tmp_path,
):
    nested = tmp_path / "media" / "nested"
    nested.mkdir(parents=True)
    (nested / "new.txt").write_text("untracked")
    (tmp_path / ".oxen").mkdir()
    (tmp_path / ".oxen" / "MERGE_HEAD").write_text("merge")
    repo = SimpleNamespace(
        path=str(tmp_path),
        current_branch=SimpleNamespace(name="main", commit_id="abc"),
        status=lambda: SimpleNamespace(
            added_files=lambda: ["added.txt"],
            modified_files=lambda: ["both.txt"],
            removed_files=lambda: ["removed.txt"],
            unstaged_modified_files=lambda: ["both.txt", "modified.txt"],
            unstaged_removed_files=lambda: ["removed.txt", "deleted.txt"],
        ),
        clean=lambda: SimpleNamespace(files=["untracked.txt"], dirs=["media"]),
        branches=lambda: [SimpleNamespace(name="main", commit_id="abc")],
    )
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": "read_oxen_snapshot", "data": {}})
    snapshot = json.loads(output.getvalue().splitlines()[1])["result"]["snapshot"]
    assert snapshot["added"] == ["added.txt"]
    assert snapshot["modified"] == ["both.txt", "modified.txt"]
    assert snapshot["removed"] == ["removed.txt", "deleted.txt"]
    assert snapshot["untracked"] == ["untracked.txt", "media/nested/new.txt"]
    assert snapshot["staged"] == [
        ["added.txt", "A"],
        ["both.txt", "M"],
        ["removed.txt", "D"],
    ]
    assert snapshot["unstaged"] == [
        ["both.txt", "M"],
        ["modified.txt", "M"],
        ["removed.txt", "D"],
        ["deleted.txt", "D"],
        ["untracked.txt", "U"],
        ["media/nested/new.txt", "U"],
    ]
    assert snapshot["merge_in_progress"]
    assert not snapshot["is_repo_clean"]
    assert snapshot["current_user"] is None


@pytest.mark.parametrize(
    "action, title",
    [
        ("read_oxen_snapshot", "Oxen Refresh Status Failed"),
        ("log", "Oxen Log Failed"),
        ("list_branches", "Oxen List Branches Failed"),
        ("history", "Oxen Log Failed"),
    ],
)
def test_read_errors_are_correlated_and_leave_repository_selected(
    tmp_path, action, title
):
    class BrokenRepository:
        @property
        def current_branch(self):
            raise RuntimeError("could not read repository")

    (tmp_path / ".oxen").mkdir()
    repo = BrokenRepository()
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": action, "data": {}})
    assert worker._repo is repo
    worker.handle_request({"id": 3, "action": "close", "data": {}})
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[1]["id"] == 2
    assert responses[1]["error"]["code"] == "operation_failed"
    assert responses[1]["error"]["title"] == title
    assert responses[1]["error"]["message"] == "could not read repository"
    assert responses[2] == {"id": 3, "type": "result", "result": {}}


def test_detached_history_filters_checkout_artifact_branches(tmp_path):
    commit_id = "a" * 32
    (tmp_path / ".oxen").mkdir()
    repo = SimpleNamespace(
        current_branch=SimpleNamespace(name=commit_id, commit_id=commit_id),
        branches=lambda: [
            SimpleNamespace(name="main", commit_id="b" * 32),
            SimpleNamespace(name=commit_id, commit_id=commit_id),
        ],
        log=lambda: [
            SimpleNamespace(
                id=commit_id,
                parent_ids=[],
                message="detached",
                author="author",
                email="author@example.com",
                timestamp="2026-10-28 12:00:00 +00:00:00",
            )
        ],
    )
    output = StringIO()
    worker = OxenProcessWorker(StringIO(), output, repo_factory=lambda path: repo)
    worker.handle_request({"id": 1, "action": "open", "data": {"path": str(tmp_path)}})
    worker.handle_request({"id": 2, "action": "history", "data": {}})
    worker.handle_request({"id": 3, "action": "list_branches", "data": {}})
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[1]["result"]["history"]["is_detached"]
    assert responses[1]["result"]["history"]["head_id"] == commit_id
    assert responses[2]["result"]["branches"] == [
        {"name": "main", "commit_id": "b" * 32, "is_current": False}
    ]


def test_subprocess_reads_empty_repository_and_nested_untracked_files(tmp_path):
    nested = tmp_path / "media" / "nested"
    nested.mkdir(parents=True)
    (nested / "new.txt").write_text("new")
    responses, diagnostics = _run_worker(
        [
            json.dumps({"id": 1, "action": "init", "data": {"path": str(tmp_path)}}),
            json.dumps(
                {"id": 2, "action": "refresh", "data": {"include_history": True}}
            ),
            json.dumps({"id": 3, "action": "log", "data": {}}),
            json.dumps({"id": 4, "action": "list_branches", "data": {}}),
            json.dumps({"id": 5, "action": "history", "data": {}}),
        ]
    )
    result = responses[2]["result"]
    assert result["snapshot"]["branch_name"] == "No commits"
    assert result["snapshot"]["is_detached"] is False
    assert result["snapshot"]["untracked"] == ["media/nested/new.txt"]
    assert not result["snapshot"]["is_repo_clean"]
    assert result["history"] == {"commits": [], "head_id": None, "is_detached": False}
    assert result["branches"] == []
    assert responses[3]["result"] == {"commits": []}
    assert responses[4]["result"] == {"branches": []}
    assert responses[5]["result"] == {"history": result["history"]}
    assert "Would remove" in diagnostics


def test_subprocess_reads_committed_history_with_iso_timestamps(
    worker_session, tmp_path
):
    from datetime import datetime

    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first")
    second.write_text("second")
    requests = [
        {"id": 1, "action": "init", "data": {"path": str(tmp_path)}},
        {"id": 2, "action": "add", "data": {"path": str(first)}},
        {"id": 3, "action": "commit", "data": {"message": "first\nmessage"}},
        {"id": 4, "action": "add", "data": {"path": str(second)}},
        {"id": 5, "action": "commit", "data": {"message": "second"}},
        {"id": 6, "action": "refresh", "data": {"include_history": True}},
        {"id": 7, "action": "read_oxen_snapshot", "data": {}},
        {"id": 8, "action": "log", "data": {}},
        {"id": 9, "action": "list_branches", "data": {}},
        {"id": 10, "action": "history", "data": {}},
    ]
    results = [
        worker_session(request["action"], request["data"]) for request in requests
    ]
    result = results[5]
    history = result["history"]
    assert [commit["message"] for commit in history["commits"]] == [
        "second",
        "first\nmessage",
    ]
    assert history["commits"][0]["parent_ids"] == [history["commits"][1]["id"]]
    assert datetime.fromisoformat(history["commits"][0]["timestamp"]).tzinfo is not None
    assert history["head_id"] == result["snapshot"]["commit_id"]
    assert not history["is_detached"]
    assert result["snapshot"]["is_repo_clean"]
    assert result["snapshot"]["current_user"] is None
    assert result["branches"] == [
        {"name": "main", "commit_id": history["head_id"], "is_current": True}
    ]
    assert result["detached_origin"] is None
    assert results[6] == {"snapshot": result["snapshot"]}
    assert results[7] == {"commits": history["commits"]}
    assert results[8] == {"branches": result["branches"]}
    assert results[9] == {"history": history}


def test_subprocess_reads_dirty_working_tree_without_implicit_staging(
    worker_session, tmp_path
):
    modified = tmp_path / "modified.txt"
    removed = tmp_path / "removed.txt"
    modified.write_text("original")
    removed.write_text("original")
    worker_session("init", {"path": str(tmp_path)})
    worker_session("add", {"path": str(tmp_path)})
    worker_session("commit", {"message": "base"})
    worker_session("close")
    modified.write_text("updated content")
    removed.unlink()
    added = tmp_path / "added.txt"
    added.write_text("staged")
    nested = tmp_path / "new" / "nested"
    nested.mkdir(parents=True)
    (nested / "untracked.txt").write_text("untracked")
    worker_session("open", {"path": str(tmp_path)})
    worker_session("add", {"path": str(added)})
    result = worker_session("refresh", {"include_history": False})
    assert set(result) == {"snapshot"}
    snapshot = result["snapshot"]
    assert snapshot["staged"] == [["added.txt", "A"]]
    assert {tuple(item) for item in snapshot["unstaged"]} == {
        ("modified.txt", "M"),
        ("removed.txt", "D"),
        ("new/nested/untracked.txt", "U"),
    }
    assert snapshot["modified"] == ["modified.txt"]
    assert snapshot["removed"] == ["removed.txt"]
    assert not snapshot["is_repo_clean"]
    assert worker_session("read_oxen_snapshot") == result


@pytest.mark.parametrize(
    "row_count",
    [
        10,
        pytest.param(1000, marks=pytest.mark.large_data),
    ],
)
def test_subprocess_status_is_one_complete_json_frame(tmp_path, row_count):
    nested = tmp_path / "media" / "new"
    nested.mkdir(parents=True)
    for number in range(row_count):
        (nested / f"untracked-with-a-long-filename-{number:05d}.txt").write_text(
            "untracked"
        )
    responses, diagnostics = _run_worker(
        [
            json.dumps({"id": 1, "action": "init", "data": {"path": str(tmp_path)}}),
            json.dumps(
                {"id": 2, "action": "refresh", "data": {"include_history": False}}
            ),
            json.dumps({"id": 3, "action": "close", "data": {}}),
        ]
    )
    assert len(responses) == 4
    assert responses[2]["id"] == 2
    assert responses[2]["type"] == "result"
    if row_count == 1000:
        assert len(json.dumps(responses[2])) > 65536
    assert len(responses[2]["result"]["snapshot"]["untracked"]) == row_count
    assert responses[3] == {"id": 3, "type": "result", "result": {}}


def test_subprocess_recovers_from_bad_requests_and_closes_cleanly():
    responses, diagnostics = _run_worker(
        [
            "not json",
            '{"id": 1, "action": "refresh", "data": {"include_history": NaN}}',
            json.dumps({"id": 2, "action": "close", "data": {}}),
            json.dumps({"id": 3, "action": "close", "data": {}}),
        ]
    )
    assert responses[0] == {"type": "ready", "protocol_version": 1}
    assert [response["id"] for response in responses[1:]] == [None, None, 2, 3]
    assert [response["type"] for response in responses[1:]] == [
        "error",
        "error",
        "result",
        "result",
    ]
    assert responses[3]["result"] == {}


def test_subprocess_opens_and_closes_repository(worker_session, tmp_path):
    root = tmp_path / "repo-\u00e9"
    root.mkdir()
    worker_session("init", {"path": str(root)})
    worker_session("close")

    responses, diagnostics = _run_worker(
        [
            json.dumps({"id": 1, "action": "open", "data": {"path": str(root)}}),
            json.dumps({"id": 2, "action": "open", "data": {"path": str(root)}}),
            json.dumps({"id": 3, "action": "close", "data": {}}),
            json.dumps({"id": 4, "action": "close", "data": {}}),
        ]
    )
    assert [response["type"] for response in responses[1:]] == ["result"] * 4
    assert all(response["result"] == {} for response in responses[1:])


def test_subprocess_initializes_repository_and_reopens_it(tmp_path):
    root = tmp_path / "new-repository"
    root.mkdir()
    assert not (root / ".oxen").exists()
    responses, diagnostics = _run_worker(
        [
            json.dumps({"id": 1, "action": "init", "data": {"path": str(root)}}),
            json.dumps({"id": 2, "action": "close", "data": {}}),
            json.dumps({"id": 3, "action": "open", "data": {"path": str(root)}}),
        ]
    )
    assert responses[0] == {"type": "ready", "protocol_version": 1}
    assert responses[1:] == [
        {"id": request_id, "type": "result", "result": {}} for request_id in (1, 2, 3)
    ]
    assert (root / ".oxen").is_dir()
    reopened, diagnostics = _run_worker(
        [
            json.dumps({"id": 4, "action": "open", "data": {"path": str(root)}}),
        ]
    )
    assert reopened[1] == {"id": 4, "type": "result", "result": {}}


def test_subprocess_initializes_adds_and_commits_without_parent_repo_handle(tmp_path):
    target = tmp_path / "image.txt"
    target.write_text("first version")
    message = "Worker commit\nwith a second line"
    responses, diagnostics = _run_worker(
        [
            json.dumps({"id": 1, "action": "init", "data": {"path": str(tmp_path)}}),
            json.dumps({"id": 2, "action": "add", "data": {"path": str(target)}}),
            json.dumps({"id": 3, "action": "commit", "data": {"message": message}}),
        ]
    )
    assert responses == [
        {"type": "ready", "protocol_version": 1},
        *(
            {"id": request_id, "type": "result", "result": {}}
            for request_id in (1, 2, 3)
        ),
    ]
    assert "oxen added" in diagnostics
    assert "commit" in diagnostics
    verification = subprocess.run(
        [
            sys.executable,
            "-c",
            "\n".join(
                [
                    "import json, sys",
                    "from oxen import Repo",
                    "repo = Repo(sys.argv[1])",
                    "commits = repo.log()",
                    "print(json.dumps({'messages': [commit.message for commit in commits], 'staged': [str(path) for path in repo.status().added_files()]}))",
                ]
            ),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert verification.returncode == 0, verification.stderr
    assert json.loads(verification.stdout) == {"messages": [message], "staged": []}


def test_subprocess_failed_open_returns_error_and_accepts_next_request(
    worker_session, tmp_path
):
    error = worker_session(
        "open", {"path": str(tmp_path / "missing")}, expect_error=True
    )
    assert error["code"] == "repository_initialization_failed"
    assert error["details"]
    assert worker_session("close") == {}


def test_startup_isolates_output_and_forbids_manager_and_qt_imports():
    script = "\n".join(
        [
            "import importlib.abc, os, sys",
            "from visverity.oxen.oxen_process_worker import main",
            "assert 'oxen' not in sys.modules",
            "class ImportBoundary(importlib.abc.MetaPathFinder):",
            "    def find_spec(self, fullname, path, target=None):",
            "        if fullname == 'visverity.oxen.oxen_manager' or fullname.startswith('PySide6'):",
            "            raise AssertionError('Forbidden worker import: ' + fullname)",
            "        if fullname == 'oxen':",
            "            print('python startup output', flush=True)",
            "            os.write(1, b'native startup stdout\\n')",
            "            os.write(2, b'native startup stderr\\n')",
            "        return None",
            "sys.meta_path.insert(0, ImportBoundary())",
            "raise SystemExit(main())",
        ]
    )
    result = subprocess.run(
        [sys.executable, "-u", "-c", script],
        input='{"id": 1, "action": "close", "data": {}}\n',
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert [json.loads(line) for line in result.stdout.splitlines()] == [
        {"type": "ready", "protocol_version": 1},
        {"id": 1, "type": "result", "result": {}},
    ]
    assert "python startup output" in result.stderr
    assert "native startup stdout" in result.stderr
    assert "native startup stderr" in result.stderr


def test_subprocess_flushes_ready_and_buffers_split_utf8_frames(
    worker_session, tmp_path
):
    from tempfile import TemporaryFile
    from time import monotonic

    root = tmp_path / "repo-\u00e9"
    root.mkdir()
    worker_session("init", {"path": str(root)})
    worker_session("close")
    with (
        TemporaryFile() as diagnostics,
        subprocess.Popen(
            [sys.executable, "-u", "-m", "visverity.oxen.oxen_process_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=diagnostics,
            bufsize=0,
        ) as process,
    ):
        assert process.stdin is not None and process.stdout is not None
        output_bytes: Queue[bytes | None] = Queue()

        def read_stdout():
            try:
                while data := process.stdout.read(1):
                    output_bytes.put(data)
            finally:
                output_bytes.put(None)

        reader = Thread(target=read_stdout, daemon=True)
        reader.start()

        def read_line(timeout):
            deadline = monotonic() + timeout
            line = bytearray()
            while True:
                try:
                    data = output_bytes.get(timeout=max(0, deadline - monotonic()))
                except Empty:
                    pytest.fail("Worker response timed out")
                assert data is not None, "Worker exited before completing its response"
                line.extend(data)
                if data == b"\n":
                    return bytes(line)

        try:
            assert json.loads(read_line(10)) == {
                "type": "ready",
                "protocol_version": 1,
            }
            payload = (
                json.dumps(
                    {"id": 1, "action": "open", "data": {"path": str(root)}},
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")
            split = payload.index(b"\xc3") + 1
            process.stdin.write(payload[:split])
            with pytest.raises(Empty):
                output_bytes.get(timeout=0.1)
            process.stdin.write(payload[split:])
            process.stdin.write(b'{"id": 2, "action": "close", "data": {}}\n')
            process.stdin.close()
            process.wait(timeout=30)
            diagnostics.seek(0)
            assert process.returncode == 0, diagnostics.read()
            assert [json.loads(read_line(10)) for _ in range(2)] == [
                {"id": 1, "type": "result", "result": {}},
                {"id": 2, "type": "result", "result": {}},
            ]
            assert output_bytes.get(timeout=10) is None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(timeout=10)
            assert not reader.is_alive(), "Worker stdout reader did not stop"
