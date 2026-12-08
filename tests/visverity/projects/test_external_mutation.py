"""Tests for process-safe annotation locks and external mutation leases."""

import multiprocessing
import os
from pathlib import Path
from threading import Event, Thread

import pytest

from visverity.projects import external_mutation, project as project_module
from visverity.projects.external_mutation import (
    PROJECT_LOCK_FILENAME,
    ExternalMutationInProgress,
    ExternalMutationLease,
    acquire_project_lock,
    check_external_mutation,
    release_project_lock,
)
from visverity.projects.project import Project


def _try_lock(path: Path, connection) -> None:
    try:
        acquire_project_lock(path)
    except ExternalMutationInProgress:
        connection.send("busy")
    else:
        try:
            connection.send("acquired")
        finally:
            release_project_lock(path)
    finally:
        connection.close()


def _hold_lock(path: Path, connection) -> None:
    acquire_project_lock(path)
    connection.send("acquired")
    connection.recv()
    release_project_lock(path)
    connection.close()


def _try_project_mutation_twice(path: Path, connection) -> None:
    project = Project(path)
    try:
        for attempt in range(2):
            try:
                with project.annotation_mutation():
                    connection.send("acquired")
            except ExternalMutationInProgress:
                connection.send("busy")
            if attempt == 0:
                connection.recv()
    finally:
        connection.close()


def _try_project_operation(
    path: Path, operation: str, media_id: int, connection
) -> None:
    project = Project(path)
    try:
        if operation == "index":
            project.get_index().close()
        elif operation == "archive":
            project.archive_project_index()
        else:
            result = project.save_media_annotations(media_id, [])
            if not result.ok:
                raise RuntimeError(result.error)
    except ExternalMutationInProgress:
        connection.send("busy")
    else:
        connection.send("completed")
    finally:
        connection.close()


def _probe(path: Path, *, method: str = "spawn") -> str:
    context = multiprocessing.get_context(method)
    parent, child = context.Pipe()
    process = context.Process(target=_try_lock, args=(path, child))
    process.start()
    child.close()
    try:
        assert parent.poll(10), "lock probe did not respond"
        result = parent.recv()
        process.join(10)
        assert process.exitcode == 0
        return result
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()


def _probe_project(path: Path, operation: str, media_id: int) -> str:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(
        target=_try_project_operation, args=(path, operation, media_id, child)
    )
    process.start()
    child.close()
    try:
        assert parent.poll(15), "project operation did not respond"
        result = parent.recv()
        process.join(15)
        assert process.exitcode == 0
        return result
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()


def test_process_lock_is_reentrant_and_fails_fast_across_processes(
    tmp_path: Path,
) -> None:
    acquire_project_lock(tmp_path)
    acquire_project_lock(tmp_path / ".")
    try:
        assert (tmp_path / PROJECT_LOCK_FILENAME).is_file()
        assert _probe(tmp_path) == "busy"
        release_project_lock(tmp_path)
        assert _probe(tmp_path) == "busy"
    finally:
        release_project_lock(tmp_path)
    assert _probe(tmp_path) == "acquired"


def test_lease_retains_same_lock_after_outer_scope_exits(tmp_path: Path) -> None:
    lease = ExternalMutationLease(tmp_path)
    acquire_project_lock(tmp_path)
    try:
        lease.begin()
    finally:
        release_project_lock(tmp_path)
    try:
        with pytest.raises(ExternalMutationInProgress):
            check_external_mutation(tmp_path)
        assert _probe(tmp_path) == "busy"
        with pytest.raises(ExternalMutationInProgress):
            lease.begin()
        other = ExternalMutationLease(tmp_path)
        with pytest.raises(ExternalMutationInProgress):
            other.begin()
        other.end()
        assert _probe(tmp_path) == "busy"
    finally:
        lease.end()
        lease.end()
    check_external_mutation(tmp_path)
    assert _probe(tmp_path) == "acquired"


def test_external_process_lock_blocks_lease_and_releases_on_crash(
    tmp_path: Path,
) -> None:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_hold_lock, args=(tmp_path, child))
    process.start()
    child.close()
    try:
        assert parent.poll(10)
        assert parent.recv() == "acquired"
        lease = ExternalMutationLease(tmp_path)
        with pytest.raises(ExternalMutationInProgress):
            lease.begin()
        lease.end()
        check_external_mutation(tmp_path)
    finally:
        process.terminate()
        process.join(10)
        parent.close()
    assert not process.is_alive()
    lease.begin()
    lease.end()
    assert _probe(tmp_path) == "acquired"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_forked_child_does_not_inherit_reentrant_ownership(tmp_path: Path) -> None:
    acquire_project_lock(tmp_path)
    try:
        assert _probe(tmp_path, method="fork") == "busy"
        assert _probe(tmp_path) == "busy"
    finally:
        release_project_lock(tmp_path)
    assert _probe(tmp_path) == "acquired"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
@pytest.mark.parametrize("held_lock", ["guard", "project"])
def test_forked_child_resets_project_thread_locks(
    tmp_path: Path, held_lock: str
) -> None:
    project = Project(tmp_path)
    ready = Event()
    release = Event()

    def hold_lock() -> None:
        lock = (
            project_module._annotation_locks_guard
            if held_lock == "guard"
            else project.annotation_mutation()
        )
        with lock:
            ready.set()
            release.wait(30)

    worker = Thread(target=hold_lock)
    worker.start()
    context = multiprocessing.get_context("fork")
    parent, child = context.Pipe()
    process = context.Process(
        target=_try_project_mutation_twice, args=(tmp_path, child)
    )
    try:
        assert ready.wait(10), "worker did not acquire the lock"
        process.start()
        child.close()
        assert parent.poll(10), "forked child blocked on inherited thread lock"
        assert parent.recv() == ("busy" if held_lock == "project" else "acquired")
        release.set()
        worker.join(10)
        assert not worker.is_alive()
        parent.send("retry")
        assert parent.poll(10), "forked child did not retry"
        assert parent.recv() == "acquired"
        process.join(10)
        assert process.exitcode == 0
    finally:
        release.set()
        worker.join(10)
        if process.pid is not None and process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()
        child.close()


def test_failed_lock_acquisition_does_not_leave_lease_or_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_lock(stream, key):
        raise OSError("lock failure")

    lease = ExternalMutationLease(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(external_mutation, "_lock_file", fail_lock)
        with pytest.raises(OSError, match="lock failure"):
            lease.begin()
    lease.end()
    check_external_mutation(tmp_path)
    lease.begin()
    lease.end()
    assert _probe(tmp_path) == "acquired"


def test_unbalanced_release_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="not held"):
        release_project_lock(tmp_path)


@pytest.mark.parametrize("operation", ["index", "archive", "save"])
def test_project_operations_respect_other_process_mutations(
    tmp_path: Path, operation: str
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    assert PROJECT_LOCK_FILENAME in project.oxenignore_path.read_text().splitlines()
    with project.annotation_mutation():
        with project.annotation_mutation():
            assert _probe_project(project.path, operation, media_id) == "busy"
        assert _probe_project(project.path, operation, media_id) == "busy"
    assert _probe_project(project.path, operation, media_id) == "completed"


def test_project_lease_retains_process_lock_after_mutation_context(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    lease = ExternalMutationLease(project.path)
    with project.annotation_mutation():
        project.get_index().close()
        lease.begin()
    try:
        with pytest.raises(ExternalMutationInProgress):
            project.get_index()
        assert _probe_project(project.path, "index", 0) == "busy"
    finally:
        lease.end()
    assert _probe_project(project.path, "index", 0) == "completed"


def test_project_mutation_exception_releases_process_lock(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    with pytest.raises(ValueError, match="injected"):
        with project.annotation_mutation():
            raise ValueError("injected")
    assert _probe_project(project.path, "index", 0) == "completed"
