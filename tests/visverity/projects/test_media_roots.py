from pathlib import Path
from uuid import uuid4

import pytest

from visverity.projects import media_roots
from visverity.projects.index_models import MediaRecord
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project, ProjectAccessMode


def test_media_roots_are_project_local_and_allow_offline_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path)
    first_project, second_project = uuid4(), uuid4()
    first_source, second_source = uuid4(), uuid4()
    first_root = tmp_path / "first" / "images"
    second_root = tmp_path / "second" / "images"

    roots = MediaRoots(first_project)
    assert roots.load() == {}
    roots.set(first_source, first_root)
    roots.set(second_source, second_root)

    assert MediaRoots(first_project).load() == {
        first_source: first_root,
        second_source: second_root,
    }
    assert MediaRoots(second_project).load() == {}
    moved = tmp_path / "moved" / "images"
    roots.set(first_source, moved)
    assert roots.load() == {first_source: moved, second_source: second_root}


def test_media_roots_reject_invalid_or_corrupt_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path)
    project_uuid = uuid4()
    roots = MediaRoots(project_uuid)
    with pytest.raises(ValueError, match="absolute path"):
        roots.set(uuid4(), Path("relative"))
    path = tmp_path / "media-roots" / f"{project_uuid}.json"
    path.parent.mkdir()
    path.write_text('{"version":1,"sources":{"not-a-uuid":"/images"}}')
    with pytest.raises(ValueError, match="Invalid media roots file"):
        roots.load()


def test_linked_paths_are_resolved_without_changing_annotations_when_root_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    import_id = uuid4()
    media = MediaRecord(
        1,
        "train/images/dog.jpg",
        None,
        None,
        "image",
        import_id=str(import_id),
        logical_path="train/images/dog.jpg",
        is_linked=True,
    )
    expected_annotations = (
        project.annotations_dir
        / "linked"
        / str(import_id)
        / "train/images/dog.jpg.jsonl"
    )
    assert project.resolve_media_path(media) is None
    assert project.annotation_path_for_media(media) == expected_annotations

    roots = MediaRoots(project.uuid)
    roots.set(import_id, tmp_path / "original")
    assert (
        project.resolve_media_path(media) == tmp_path / "original/train/images/dog.jpg"
    )
    roots.set(import_id, tmp_path / "moved")
    assert project.resolve_media_path(media) == tmp_path / "moved/train/images/dog.jpg"
    assert project.annotation_path_for_media(media) == expected_annotations


def test_copied_media_keeps_existing_annotation_path(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    media = MediaRecord(1, "media/train/images/dog.jpg", None, None, "image")

    assert (
        project.resolve_media_path(media) == project.path / "media/train/images/dog.jpg"
    )
    assert (
        project.annotation_path_for_media(media)
        == project.annotations_dir / "train/images/dog.jpg.jsonl"
    )


@pytest.mark.parametrize(
    "relative_path",
    ["../dog.jpg", "/dog.jpg", "train/../dog.jpg", "C:/dog.jpg", "train\\dog.jpg"],
)
def test_media_resolution_rejects_unsafe_paths(
    tmp_path: Path, relative_path: str
) -> None:
    project = Project.create(tmp_path / "project")
    media = MediaRecord(
        1,
        relative_path,
        None,
        None,
        "image",
        import_id=str(uuid4()),
        logical_path=relative_path,
        is_linked=True,
    )
    with pytest.raises(ValueError, match="Invalid media relative path"):
        project.resolve_media_path(media)
    with pytest.raises(ValueError, match="Invalid media relative path"):
        project.annotation_path_for_media(media)


@pytest.mark.parametrize("mapped", [False, True])
@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("tracked", [False, True])
def test_relink_updates_only_local_source_mapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mapped: bool,
    read_only: bool,
    tracked: bool,
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    if tracked:
        (project.path / ".oxen").mkdir()
        (project.path / ".oxen" / "test-marker").write_bytes(b"unchanged")
    import_id, other_id = uuid4(), uuid4()
    index = project.get_index()
    try:
        first = index.insert_imported_media(
            import_id=import_id, logical_path="train/images/dog.jpg", is_linked=True
        )
        second = index.insert_imported_media(
            import_id=import_id, logical_path="train/images/cat.jpg", is_linked=True
        )
    finally:
        index.close()
    annotation = project.annotation_path_for_media(first)
    annotation.parent.mkdir(parents=True)
    annotation.write_bytes(b"original annotation")
    moved = tmp_path / "moved"
    (moved / "renamed/images").mkdir(parents=True)
    (moved / "renamed/images/dog.jpg").write_bytes(b"dog")
    (moved / "renamed/images/cat.jpg").write_bytes(b"cat")
    old_root = tmp_path / "old" if mapped else None
    roots = MediaRoots(project.uuid)
    if old_root is not None:
        roots.set(import_id, old_root)
    roots.set(other_id, tmp_path / "other")
    if read_only:
        project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    descriptor_before = project.project_descriptor_path.read_bytes()

    assert project.relink_media_source(
        first.id, moved / "renamed", expected_root=old_root
    ) == (
        import_id,
        True,
    )

    assert roots.load() == {import_id: moved / "renamed", other_id: tmp_path / "other"}
    assert project.resolve_media_path(second) == moved / "renamed/images/cat.jpg"
    assert project.find_media_by_path(moved / "renamed/images/cat.jpg").id == second.id
    assert annotation.read_bytes() == b"original annotation"
    assert project.project_descriptor_path.read_bytes() == descriptor_before
    if tracked:
        assert (project.path / ".oxen" / "test-marker").read_bytes() == b"unchanged"
    index = project.get_index()
    try:
        assert index.get_media(first.id).rel_path == first.rel_path
        assert index.get_media(second.id).rel_path == second.rel_path
    finally:
        index.close()


def test_relink_accepts_a_source_with_other_images_still_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    import_id = uuid4()
    index = project.get_index()
    try:
        present = index.insert_imported_media(
            import_id=import_id, logical_path="train/dog.jpg", is_linked=True
        )
        missing = index.insert_imported_media(
            import_id=import_id, logical_path="train/cat.jpg", is_linked=True
        )
    finally:
        index.close()
    root = tmp_path / "source"
    (root / "train").mkdir(parents=True)
    (root / "train/dog.jpg").write_bytes(b"dog")
    assert project.relink_media_source(
        present.id, root / "train", expected_root=None
    ) == (
        import_id,
        True,
    )
    assert project.resolve_media_path(missing) == root / "train/cat.jpg"
    assert not (root / "train/cat.jpg").exists()


def test_relink_rejects_wrong_folder_and_stale_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    project = Project.create(tmp_path / "project")
    import_id = uuid4()
    index = project.get_index()
    try:
        record = index.insert_imported_media(
            import_id=import_id, logical_path="train/dog.jpg", is_linked=True
        )
        copied = index.insert_imported_media(
            import_id=uuid4(), logical_path="val/dog.jpg", is_linked=False
        )
    finally:
        index.close()
    roots = MediaRoots(project.uuid)
    old, wrong, valid = tmp_path / "old", tmp_path / "wrong", tmp_path / "valid"
    wrong.mkdir()
    (valid / "train").mkdir(parents=True)
    (valid / "train/dog.jpg").write_bytes(b"dog")
    roots.set(import_id, old)
    with pytest.raises(ValueError, match="expected image"):
        project.relink_media_source(record.id, wrong, expected_root=old)
    with pytest.raises(ValueError, match="not active linked"):
        project.relink_media_source(copied.id, valid, expected_root=None)
    roots.set(import_id, tmp_path / "concurrent")
    with pytest.raises(ValueError, match="changed while relinking"):
        project.relink_media_source(record.id, valid / "train", expected_root=old)
    assert roots.load()[import_id] == tmp_path / "concurrent"


def test_relink_mapping_write_failure_restores_previous_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    roots = MediaRoots(uuid4())
    source_id = uuid4()
    old, new = tmp_path / "old", tmp_path / "new"
    roots.set(source_id, old)
    original = roots._write
    calls = 0

    def fail_after_publication(value):
        nonlocal calls
        calls += 1
        original(value)
        if calls == 1:
            raise OSError("directory sync failed")

    monkeypatch.setattr(roots, "_write", fail_after_publication)
    with pytest.raises(OSError, match="directory sync failed"):
        roots.replace_if_unchanged(source_id, new, expected_root=old)
    assert roots.load()[source_id] == old
