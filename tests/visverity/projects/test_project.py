from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from uuid import UUID

import orjson
import pytest

from visverity.annotation.types import CaptionAnnotation
from visverity.projects import project as project_module
from visverity.projects.format_versions import (
    ComponentVersions,
    INDEX_SCHEMA_VERSION,
    PROJECT_FORMATS,
)
from visverity.projects.index_archive import validate_archive
from visverity.projects.index_version import IndexVersionError
from visverity.projects.project import (
    PROJECT_FORMAT_VERSION,
    Project,
    ProjectAccessError,
    ProjectAccessMode,
    ProjectRecoveryRequired,
    ProjectUpgradeRequired,
    UnsupportedProjectVersionError,
)
from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import TABLE_NAMES
from visverity.projects.versions import index_v1, index_v2


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo"
    return Project.create(project_path)


@pytest.mark.parametrize("compatible", [False, True])
def test_editable_index_uses_registered_format_compatibility(
    tmp_path: Path, monkeypatch, compatible: bool
) -> None:
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":4}')
    monkeypatch.setitem(
        PROJECT_FORMATS,
        4,
        ComponentVersions(3, 1, (3,)) if compatible else ComponentVersions(4, 1, (4,)),
    )
    monkeypatch.setattr(project_module, "PROJECT_FORMAT_VERSION", 4)
    before = project.index_path.read_bytes()

    if compatible:
        index = project.get_index()
        try:
            assert (
                index._get_connection().execute("PRAGMA user_version").fetchone()[0]
                == 3
            )
        finally:
            index.close()
    else:
        with pytest.raises(
            UnsupportedProjectVersionError,
            match="Project format 4 is incompatible with index schema 3",
        ):
            project.get_index()
        assert project.index_path.read_bytes() == before


@pytest.mark.parametrize("compatible", [False, True])
def test_registered_legacy_index_still_requires_annotation_rebuild(
    tmp_path: Path, monkeypatch, compatible: bool
) -> None:
    project = Project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":3}')
    with sqlite3.connect(project.index_path) as connection:
        connection.executescript(index_v2.CREATE_SQL)
        connection.execute("PRAGMA user_version = 2")
    if compatible:
        monkeypatch.setitem(PROJECT_FORMATS, 3, ComponentVersions(3, 1, (2, 3)))
    before = project.index_path.read_bytes()

    if compatible:
        with pytest.raises(ProjectRecoveryRequired, match="annotation rebuild"):
            project.get_index()
    else:
        with pytest.raises(
            UnsupportedProjectVersionError,
            match="Project format 3 is incompatible with index schema 2",
        ):
            project.get_index()
    assert project.index_path.read_bytes() == before


@pytest.mark.parametrize("failure", ["write", "replace"])
def test_annotation_save_failure_preserves_existing_file(
    tmp_path, monkeypatch, failure
):
    project = _new_project(tmp_path)
    path = project.annotations_dir / "a.jsonl"
    original = b'{"id":1,"caption":"original"}\n'
    path.write_bytes(original)
    annotations = [
        CaptionAnnotation(id=1, caption="new"),
        CaptionAnnotation(id=2, caption="new"),
    ]

    if failure == "write":
        serialize = project_module.annotation_to_json
        calls = 0

        def fail_second(annotation):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("disk full")
            return serialize(annotation)

        monkeypatch.setattr(project_module, "annotation_to_json", fail_second)
    else:
        monkeypatch.setattr(
            Path, "replace", lambda *_args: (_ for _ in ()).throw(OSError("disk full"))
        )

    result = project.save_annotations(path, annotations)

    assert not result.ok
    assert "disk full" in result.error
    assert path.read_bytes() == original
    assert sorted(project.annotations_dir.iterdir()) == [path]


def test_annotation_save_replaces_existing_file_and_preserves_mode(tmp_path):
    project = _new_project(tmp_path)
    path = project.annotations_dir / "a.jsonl"
    path.write_text("original")
    path.chmod(0o640)
    original_mode = path.stat().st_mode & 0o777
    if os.name != "nt":
        assert original_mode == 0o640
    annotation = CaptionAnnotation(id=1, caption="saved")

    result = project.save_annotations(path, [annotation])

    assert result.ok
    assert project.load_annotations_for_image(project.media_dir / "a").annotations == [
        annotation
    ]
    assert path.stat().st_mode & 0o777 == original_mode
    assert sorted(project.annotations_dir.iterdir()) == [path]


def test_annotation_save_follows_existing_symlink(tmp_path):
    project = _new_project(tmp_path)
    target = tmp_path / "target.jsonl"
    target.write_text("original")
    path = project.annotations_dir / "a.jsonl"
    path.symlink_to(target)
    annotation = CaptionAnnotation(id=1, caption="saved")

    assert project.save_annotations(path, [annotation]).ok
    assert path.is_symlink()
    assert orjson.loads(target.read_bytes())["caption"] == "saved"


@pytest.mark.parametrize(
    "mode, detail",
    [
        (ProjectAccessMode.HISTORICAL_READ_ONLY, None),
        (ProjectAccessMode.UPGRADE_REQUIRED, None),
        (ProjectAccessMode.BLOCKED, "Checkout failed"),
    ],
)
def test_project_access_blocks_direct_persistent_mutations(tmp_path, mode, detail):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "car", "color": "#123456"}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    annotation = project.annotation_path_for_image(project.media_dir / "a.png")
    annotation.write_text("existing\n")
    before_classes = project.load_classes()
    project.set_access_mode(mode, reason=detail)
    reason = project.write_block_reason
    assert reason

    result = project.save_annotations(annotation, [])
    assert not result.ok and result.error == reason
    with pytest.raises(ProjectAccessError, match=reason):
        project.save_classes([{"id": 1, "name": "changed"}])
    with pytest.raises(ProjectAccessError, match=reason):
        project.save_class_colors({1: "#ffffff"})
    with pytest.raises(ProjectAccessError, match=reason):
        project.set_class_archived(1, True)
    with pytest.raises(ProjectAccessError, match=reason):
        project.delete_image(project.media_dir / "a.png")

    assert annotation.read_text() == "existing\n"
    assert project.load_classes() == before_classes
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.list_classes()[0].name == "car"
    finally:
        index.close()


def test_access_requires_explicit_block_reason(tmp_path):
    project = _new_project(tmp_path)
    with pytest.raises(ValueError, match="reason"):
        project.set_access_mode(ProjectAccessMode.BLOCKED)
    with pytest.raises(ValueError, match="reason"):
        project.set_access_mode(ProjectAccessMode.BLOCKED, reason="  ")
    assert project.access_mode is ProjectAccessMode.EDITABLE
    assert project.write_block_reason is None


@pytest.mark.parametrize(
    "mode, detail",
    [
        (ProjectAccessMode.HISTORICAL_READ_ONLY, None),
        (ProjectAccessMode.UPGRADE_REQUIRED, None),
        (ProjectAccessMode.BLOCKED, "Checkout failed"),
    ],
)
@pytest.mark.parametrize("operation", ["archive", "oxenignore", "rehydrate"])
def test_non_editable_project_rejects_maintenance_writes(
    tmp_path, mode, detail, operation
):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "unarchived"}])
    project.oxenignore_path.write_text("custom-rule\n")
    project.set_access_mode(mode, reason=detail)
    source_before = _project_source_state(project)
    index_before = project.index_path.read_bytes()

    with pytest.raises(ProjectAccessError, match=project.write_block_reason):
        if operation == "archive":
            project.archive_project_index()
        elif operation == "oxenignore":
            project.write_oxenignore()
        else:
            project.rehydrate_project_index()

    assert _project_source_state(project) == source_before
    assert project.index_path.read_bytes() == index_before


def test_blocked_project_permits_historical_index_rehydration(tmp_path):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "archived"}])
    project.archive_project_index()
    project.save_classes([{"id": 2, "name": "local"}])
    project.set_access_mode(ProjectAccessMode.BLOCKED, reason="Checkout failed")
    source_before = _project_source_state(project)

    project.rehydrate_project_index(historical=True)

    index = ProjectIndex(project.index_path)
    try:
        assert [record.name for record in index.list_classes()] == ["archived"]
    finally:
        index.close()
    assert _project_source_state(project) == source_before


def test_create_writes_versioned_descriptor_without_creating_oxen(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)

    assert project.project_descriptor_path == project.path / ".visverity"
    descriptor = orjson.loads(project.project_descriptor_path.read_bytes())
    assert descriptor["version"] == PROJECT_FORMAT_VERSION
    assert str(UUID(descriptor["uuid"])) == descriptor["uuid"]
    assert project.uuid == UUID(descriptor["uuid"])
    assert not (project.path / ".oxen").exists()
    assert project.oxenignore_path.is_file()
    assert project.is_project_folder
    reopened = Project.open(project.path)
    assert reopened.path == project.path
    assert reopened.uuid == project.uuid
    with sqlite3.connect(project.index_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == INDEX_SCHEMA_VERSION
        )


def test_invalid_project_uuid_is_rejected_without_changing_the_project(tmp_path: Path):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":3,"uuid":"invalid"}')
    before_index = project.index_path.read_bytes()

    with pytest.raises(ValueError, match="Invalid project UUID"):
        Project.open(project.path)

    assert project.index_path.read_bytes() == before_index


@pytest.mark.parametrize("tracked", [False, True])
def test_open_unversioned_index_preserves_live_data(
    tmp_path: Path, tracked: bool, legacy_archive
) -> None:
    project = _new_project(tmp_path)
    if tracked:
        (project.path / ".oxen").mkdir()
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    project.index_path.unlink()
    with sqlite3.connect(project.index_path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute(
            "INSERT INTO classes(id, name, color) VALUES (7, 'local', '#123456')"
        )

    opened = Project.open(project.path, allow_upgrade=True)

    assert [
        (item["id"], item["name"], item["color"]) for item in opened.load_classes()
    ] == [(7, "local", "#123456")]
    with sqlite3.connect(project.index_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == INDEX_SCHEMA_VERSION
        )


def test_unversioned_index_with_legacy_checksum_column_opens(
    tmp_path: Path, legacy_archive
) -> None:
    project = _new_project(tmp_path)
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    project.index_path.unlink()
    with sqlite3.connect(project.index_path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute("ALTER TABLE media ADD COLUMN checksum TEXT")

    assert Project.open(project.path, allow_upgrade=True).path == project.path


@pytest.mark.parametrize("version", [-1, 4, 999])
def test_unsupported_index_is_never_opened_or_replaced(
    tmp_path: Path, version: int
) -> None:
    project = _new_project(tmp_path)
    project.save_classes([{"id": 7, "name": "local", "color": "#123456"}])
    with sqlite3.connect(project.index_path) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
    before = project.index_path.read_bytes()

    with pytest.raises(IndexVersionError, match="Unsupported project index version"):
        Project.open(project.path, allow_recovery=True)
    with pytest.raises(IndexVersionError, match="Unsupported project index version"):
        project.get_index()
    with pytest.raises(IndexVersionError, match="Unsupported project index version"):
        ProjectIndex(project.index_path).rehydrate(project.metadata_dir)

    assert project.index_path.read_bytes() == before


@pytest.mark.parametrize("version", [0, 1])
@pytest.mark.parametrize("damage", ["missing_table", "extra_column", "missing_unique"])
def test_unrecognized_schema_is_not_modified(
    tmp_path: Path, damage: str, version: int
) -> None:
    project = _new_project(tmp_path)
    with sqlite3.connect(project.index_path) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
        if damage == "missing_table":
            connection.execute("DROP TABLE dataset_splits")
        elif damage == "extra_column":
            connection.execute("ALTER TABLE classes ADD COLUMN annotation_domain TEXT")
        else:
            connection.execute("ALTER TABLE classes RENAME TO old_classes")
            connection.execute(
                "CREATE TABLE classes (id INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                "color TEXT, sort_order INTEGER NOT NULL DEFAULT 0, jsondata JSONB)"
            )
    before = project.index_path.read_bytes()

    with pytest.raises(IndexVersionError, match="Unrecognized project index"):
        Project.open(project.path)
    with pytest.raises(IndexVersionError, match="Unrecognized project index"):
        ProjectIndex(project.index_path).rehydrate(project.metadata_dir)

    assert project.index_path.read_bytes() == before


def test_rehydrated_index_is_stamped_current(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    project.index_path.unlink()
    Project.open(project.path, allow_recovery=True)
    with sqlite3.connect(project.index_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            INDEX_SCHEMA_VERSION
        )


@pytest.mark.parametrize(
    "contents",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b"{}",
        b'{"version":true}',
        b'{"version":"1"}',
        b'{"version":1.0}',
        b'{"version":0}',
        b'{"version":999}',
    ],
)
def test_invalid_descriptors_are_rejected_without_modifying_project(
    tmp_path: Path, contents: bytes
) -> None:
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(contents)
    project.index_path.unlink()

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="project (descriptor|version)"):
        Project.open(project.path)
    assert not project.index_path.exists()
    with pytest.raises(FileExistsError):
        Project.create(project.path)
    assert project.project_descriptor_path.read_bytes() == contents


def test_descriptor_is_required_even_for_legacy_folder_layout(tmp_path: Path) -> None:
    path = tmp_path / "old.slproj"
    path.mkdir()
    for folder in (".oxen", "annotations", "media"):
        (path / folder).mkdir()
    project = Project(path)

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="project descriptor"):
        Project.open(path)
    assert not project.index_path.exists()


@pytest.mark.parametrize("missing", ["annotations", "media"])
def test_descriptor_alone_does_not_validate_missing_directories(
    tmp_path: Path, missing: str
) -> None:
    project = _new_project(tmp_path)
    (project.path / missing).rmdir()

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="required VisVerity project directories"):
        Project.open(project.path)


def test_create_does_not_overwrite_existing_descriptor(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    descriptor = project.project_descriptor_path.read_bytes()

    with pytest.raises(FileExistsError):
        Project.create(project.path)
    assert project.project_descriptor_path.read_bytes() == descriptor


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_open_rehydrates_unavailable_index(tmp_path: Path, damage: str) -> None:
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "Archived", "color": "#123456"}])
    project.archive_project_index()
    if damage == "missing":
        project.index_path.unlink()
    else:
        project.index_path.write_bytes(b"corrupt")

    assert not project.project_index_valid()
    opened = Project.open(project.path, allow_recovery=True)
    assert opened.project_index_valid()
    assert opened.load_classes() == [
        {
            "id": 1,
            "name": "Archived",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]


@pytest.mark.parametrize("damage", ["missing", "corrupt", "invalid_row"])
def test_open_does_not_read_metadata_with_valid_index(
    tmp_path: Path, damage: str
) -> None:
    project = _new_project(tmp_path)
    path = project.metadata_dir / "classes.csv"
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_text("invalid\n", encoding="utf-8")
    else:
        with path.open("a", encoding="utf-8") as file:
            file.write('1|"unterminated\n')

    assert Project.open(project.path).path == project.path


def test_save_class_colors_updates_persisted_colors(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.save_classes(
        [
            {"id": 1, "name": "First", "color": "#123456", "extra": "retained"},
            {"id": 3, "name": "Third", "color": "#654321"},
        ]
    )

    project.save_class_colors({1: "#FF0000", 3: "#00FF00"})

    classes = project.load_classes()
    assert classes[0]["extra"] == "retained"
    assert [(entry["id"], entry["color"]) for entry in classes] == [
        (1, "#FF0000"),
        (3, "#00FF00"),
    ]


def test_load_classes_returns_independent_snapshot(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.save_classes([{"id": 1, "name": "Original", "extra": "retained"}])

    snapshot = project.load_classes()
    snapshot[0]["name"] = "Unsaved"

    assert not hasattr(project, "classes")
    assert project.load_classes()[0]["name"] == "Original"
    assert project.load_classes()[0]["extra"] == "retained"


def test_delete_image_retains_annotation_file(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    image_path = (project.media_dir / "image_a.png").resolve()
    image_path.write_bytes(b"image")
    rel_path = image_path.relative_to(project.path).as_posix()

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=rel_path)
        index.set_annotation_state(
            media_id,
            status="unstarted",
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
    annotation_path.write_text("", encoding="utf-8")

    project.delete_image(image_path)

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(rel_path) is None
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_image_retains_nested_annotation_file(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    copied_image_rel = Path("media") / "sub" / "image_b.jpg"
    copied_image_abs = (project.path / copied_image_rel).resolve()
    copied_image_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_image_abs.write_bytes(b"image")

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=copied_image_rel.as_posix())
        index.set_annotation_state(
            media_id,
            status="unstarted",
        )
    finally:
        index.close()

    annotation_path = project.annotation_path_for_image(copied_image_abs)
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_text("", encoding="utf-8")

    project.delete_image(copied_image_abs)

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(copied_image_rel.as_posix()) is None
    finally:
        index.close()
    assert annotation_path.exists()


def test_list_annotations_finds_nested_files(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    ann1 = project.annotations_dir / "root.jsonl"
    ann2 = project.annotations_dir / "batch_1" / "nested.jsonl"
    ann1.write_text("", encoding="utf-8")
    ann2.parent.mkdir(parents=True, exist_ok=True)
    ann2.write_text("", encoding="utf-8")

    listed = project.list_annotations()
    assert listed == sorted([ann1, ann2])


def test_project_index_jsonb_unknown_fields_preservation(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    index = project.get_index()
    try:
        # Inject unknown media fields directly into the stored JSON document.
        media_id = index.upsert_media(
            rel_path="media/test.png", width=1920, height=1080
        )
        connection = index._get_connection()
        connection.execute(
            "UPDATE media SET jsondata = json_set(jsondata, '$.custom_tag', ?, '$.camera_id', ?) WHERE id = ?",
            ("test_tag", 42, media_id),
        )

        # Updating a known field preserves unknown fields in storage.
        index.upsert_media(rel_path="media/test.png", width=2048)
        payload = connection.execute(
            "SELECT jsondata FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        assert payload is not None
        stored_media = orjson.loads(payload[0])
        assert stored_media["custom_tag"] == "test_tag"
        assert stored_media["camera_id"] == 42
        assert index.get_media(media_id).width == 2048  # type: ignore[union-attr]

        # The public record remains explicit and does not expose unknown fields.
        assert not hasattr(index.get_media(media_id), "extra")

        # Class unknown fields survive class updates too.
        index.replace_classes(
            [
                {
                    "id": 1,
                    "name": "car",
                    "color": "#FF0000",
                    "description": "Automobile class",
                    "tags": ["vehicle"],
                },
            ]
        )
        index.upsert_class(class_id=1, name="vehicle", color="#00FF00")
        classes = index.list_classes()
        assert len(classes) == 1
        assert classes[0].name == "vehicle"
        assert not hasattr(classes[0], "extra")
        class_payload = connection.execute(
            "SELECT jsondata FROM classes WHERE id = 1"
        ).fetchone()
        assert class_payload is not None
        assert orjson.loads(class_payload[0])["description"] == "Automobile class"
    finally:
        index.close()


def test_create_initializes_metadata_dir_and_archives_index(tmp_path: Path) -> None:
    project = _new_project(tmp_path)

    assert project.metadata_dir.is_dir()
    assert {path.stem for path in project.metadata_dir.glob("*.csv")} == set(
        TABLE_NAMES
    )


def test_oxenignore_does_not_ignore_metadata_dir(tmp_path: Path) -> None:
    project = _new_project(tmp_path)

    contents = project.oxenignore_path.read_text(encoding="utf-8")
    assert "metadata" not in contents


def test_write_oxenignore_creates_defaults_if_missing(tmp_path: Path) -> None:
    project = Project(tmp_path)

    project.write_oxenignore()

    assert project.oxenignore_path.read_bytes() == (
        b"project_index.sqlite\nproject_index.sqlite-*\n*.sqlite\n*.sqlite-*\n"
        b".visverity-recovery/\n"
    )


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_write_oxenignore_preserves_existing_rules_and_adds_missing_once(
    tmp_path: Path, ending: bytes
) -> None:
    project = Project(tmp_path)
    original = b"# User rules\r\nmedia/private/\r\n*.sqlite" + ending
    project.oxenignore_path.write_bytes(original)

    project.write_oxenignore()

    expected = (
        original
        + (b"\n" if not ending else b"")
        + (b"project_index.sqlite\nproject_index.sqlite-*\n*.sqlite-*\n")
        + b".visverity-recovery/\n"
    )
    assert project.oxenignore_path.read_bytes() == expected

    project.write_oxenignore()
    assert project.oxenignore_path.read_bytes() == expected


def test_archive_and_rehydrate_project_index_round_trip(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="car", color="#ff0000")
        index.upsert_media(rel_path="media/a.png", width=640, height=480)
    finally:
        index.close()

    project.archive_project_index()
    assert (project.metadata_dir / "media.csv").exists()
    assert (project.metadata_dir / "classes.csv").exists()

    project.rehydrate_project_index()

    index = project.get_index()
    try:
        media = index.find_media_by_rel_path("media/a.png")
        assert media is not None and media.width == 640
        classes = {record.id: record.name for record in index.list_classes()}
        assert classes == {1: "car"}
    finally:
        index.close()


@pytest.mark.parametrize("tracked", [False, True])
def test_legacy_upgrade_requires_consent_and_preserves_unarchived_data(
    tmp_path, tracked, legacy_archive
):
    project = _new_project(tmp_path)
    if tracked:
        (project.path / ".oxen").mkdir()
    project.save_classes([{"id": 7, "name": "unarchived", "color": "#123456"}])
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    before = project.index_path.read_bytes()

    with pytest.raises(ProjectUpgradeRequired, match="Commit the update changes"):
        Project.open(project.path)
    with pytest.raises(ProjectUpgradeRequired):
        project.get_index()
    assert project.index_path.read_bytes() == before
    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.was_upgraded
    assert upgraded.load_classes() == [
        {
            "id": 7,
            "name": "unarchived",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]
    descriptor = orjson.loads(project.project_descriptor_path.read_bytes())
    assert descriptor["version"] == PROJECT_FORMAT_VERSION
    assert str(UUID(descriptor["uuid"])) == descriptor["uuid"]
    assert (
        orjson.loads((project.metadata_dir / "manifest.jsonl").read_bytes())[
            "project_format_version"
        ]
        == PROJECT_FORMAT_VERSION
    )
    assert not (project.path / ".visverity-recovery").exists()
    assert not Project.open(project.path).was_upgraded


def test_upgrade_refreshes_same_size_archive_corruption(tmp_path, legacy_archive):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "car"}])
    project.archive_project_index()
    legacy_archive(project.metadata_dir, 2)
    path = project.metadata_dir / "classes.csv"
    path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    project.project_descriptor_path.write_bytes(b'{"version":2}\n')

    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.load_classes()[0]["name"] == "car"
    validate_archive(project.metadata_dir, allow_legacy=False)
    assert b"car" in path.read_bytes()


@pytest.mark.parametrize("damage", [None, "live_index", "backup"])
def test_interrupted_upgrade_is_gated_and_resumes_with_temporary_copies(
    tmp_path, monkeypatch, damage, legacy_archive
):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 7, "name": "live"}])
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')

    def interrupt(*args, **kwargs):
        raise OSError("upgrade interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(ProjectIndex, "archive", interrupt)
        with pytest.raises(OSError, match="upgrade interrupted"):
            Project.open(project.path, allow_upgrade=True)
    copies = project.path / ".visverity-recovery" / "upgrade"
    assert (copies / "ready.json").is_file()
    assert orjson.loads((copies / "marker").read_bytes()) == {"version": 1}
    with closing(sqlite3.connect(copies / "index.sqlite")) as saved:
        assert saved.execute("SELECT name FROM classes").fetchone()[0] == "live"
    with pytest.raises(ProjectUpgradeRequired):
        Project.open(project.path)
    with pytest.raises(ProjectUpgradeRequired):
        project.get_index()
    if damage == "live_index":
        project.index_path.write_bytes(b"corrupt")
    elif damage == "backup":
        (copies / "index.sqlite").unlink()
        with pytest.raises(ValueError, match="Cannot resume project upgrade"):
            Project.open(project.path, allow_upgrade=True)
        assert copies.exists()
        return

    upgraded = Project.open(
        project.path, allow_upgrade=True, allow_recovery=damage == "live_index"
    )

    assert upgraded.load_classes()[0]["name"] == "live"
    assert not copies.parent.exists()


def test_deferred_upgrade_keeps_pending_upgrade_index_copy(
    tmp_path, monkeypatch, legacy_archive
):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 7, "name": "live"}])
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    with monkeypatch.context() as patch:
        patch.setattr(
            ProjectIndex, "archive", lambda *a, **k: (_ for _ in ()).throw(OSError())
        )
        with pytest.raises(OSError):
            Project.open(project.path, allow_upgrade=True)

    viewed = Project.open(project.path, defer_upgrade=True)
    assert viewed.access_mode is ProjectAccessMode.UPGRADE_REQUIRED
    assert viewed.load_classes()[0]["name"] == "live"
    assert viewed.upgrade_pending

    project.index_path.unlink()
    with pytest.raises(ProjectRecoveryRequired, match="Update the project"):
        Project.open(project.path, defer_upgrade=True)
    assert not project.index_path.exists()
    upgraded = Project.open(project.path, allow_upgrade=True, allow_recovery=True)
    assert upgraded.load_classes()[0]["name"] == "live"


def test_legacy_upgrade_and_recovery_require_separate_permissions(
    tmp_path, legacy_archive
):
    project = _new_project(tmp_path)
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    project.index_path.unlink()
    with pytest.raises(ProjectRecoveryRequired):
        Project.open(project.path, allow_upgrade=True)
    assert orjson.loads(project.project_descriptor_path.read_bytes()) == {"version": 1}
    assert not project.index_path.exists()
    restored = Project.open(
        project.path,
        allow_upgrade=True,
        allow_recovery=True,
    )
    assert restored.project_index_valid()
    assert not restored.upgrade_pending


@pytest.mark.parametrize("damage", ["missing_manifest", "missing_csv", "hash_mismatch"])
def test_incomplete_current_archive_never_replaces_live_index(tmp_path, damage):
    project = _new_project(tmp_path)
    if damage == "missing_manifest":
        (project.metadata_dir / "manifest.jsonl").unlink()
    elif damage == "missing_csv":
        (project.metadata_dir / "tags.csv").unlink()
    else:
        (project.metadata_dir / "classes.csv").write_bytes(b"id|name\n")
    # A healthy live index remains usable without a recovery archive.
    Project.open(project.path)
    project.index_path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="(manifest|archive file)"):
        Project.open(project.path, allow_recovery=True)
    assert project.index_path.read_bytes() == b"corrupt"


def _annotated_archive(project):
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="car", color=None)
        media_id = index.upsert_media(rel_path="media/nested/a.png")
        index.set_annotation_state(
            media_id,
            status="done",
            annotator_id="original",
        )
        index.replace_media_class_counts(media_id, {("bbox", 1): 2})
    finally:
        index.close()
    annotation = project.annotations_dir / "nested" / "a.png.jsonl"
    annotation.parent.mkdir()
    annotation.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": 50000,
                "annotation_type": "bbox",
                "class_id": 1,
                "bbox": [1, 2, 3, 4],
                "area": 12,
                "iscrowd": False,
            }
        )
        + b"\n"
    )
    project.archive_project_index()
    return media_id, annotation


def _project_source_state(project):
    return {
        path.relative_to(project.path).as_posix(): (
            path.read_bytes(),
            path.stat().st_ino,
            path.stat().st_mtime_ns,
        )
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("index_missing", [False, True])
def test_historical_open_rebuilds_index_without_changing_sources(
    tmp_path, version, index_missing, legacy_archive
):
    project = _new_project(tmp_path)
    media_id, _annotation = _annotated_archive(project)
    legacy_archive(project.metadata_dir, version)
    project.save_classes([{"id": 1, "name": "stale"}])
    project.project_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    if index_missing:
        project.index_path.unlink()
    before = _project_source_state(project)
    progress = []

    opened = Project.open(
        project.path, historical=True, progress=lambda *args: progress.append(args)
    )

    assert opened.access_mode is ProjectAccessMode.HISTORICAL_READ_ONLY
    assert [entry["name"] for entry in opened.load_classes()] == ["car"]
    assert not opened.was_upgraded
    assert any("Migrating restored project index" in event[2] for event in progress)
    index = opened.get_index()
    try:
        media = index.get_media(media_id)
        assert media is not None
        assert (media.annotation_count, media.annotation_status) == (1, "done")
    finally:
        index.close()
    with pytest.raises(ProjectAccessError, match="individual commit"):
        opened.save_classes([{"id": 1, "name": "changed"}])
    assert _project_source_state(project) == before


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_historical_rebuild_treats_missing_jsonl_as_empty(
    tmp_path, version, legacy_archive
):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    legacy_archive(project.metadata_dir, version)
    project.project_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    annotation.unlink()
    sources = _project_source_state(project)

    opened = Project.open(project.path, historical=True)

    index = opened.get_index()
    try:
        media = index.get_media(media_id)
        assert (media.annotation_count, media.annotation_status) == (0, "done")
    finally:
        index.close()
    assert _project_source_state(project) == sources


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("damage", ["invalid", "orphan"])
def test_legacy_historical_rebuild_rejects_bad_jsonl_without_replacing_index(
    tmp_path, version, damage, legacy_archive
):
    project = _new_project(tmp_path)
    _, annotation = _annotated_archive(project)
    legacy_archive(project.metadata_dir, version)
    project.project_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    if damage == "invalid":
        annotation.write_bytes(b"not-json\n")
    else:
        (project.annotations_dir / "orphan.jsonl").write_bytes(b"{}\n")
    sources = _project_source_state(project)
    database = project.index_path.read_bytes()

    with pytest.raises(ValueError, match="JSONL|recover media"):
        Project.open(project.path, historical=True)

    assert project.index_path.read_bytes() == database
    assert _project_source_state(project) == sources


def test_historical_open_preserves_pending_archive_rollback(tmp_path, monkeypatch):
    project, journal = _project_with_pending_archive_rollback(tmp_path, monkeypatch)
    before = _project_source_state(project)

    opened = Project.open(project.path, historical=True)

    assert [entry["name"] for entry in opened.load_classes()] == ["selected-revision"]
    assert journal.exists()
    assert _project_source_state(project) == before


def test_historical_open_skips_jsonl_and_pending_upgrade(tmp_path):
    project = _new_project(tmp_path)
    _media_id, annotation = _annotated_archive(project)
    annotation.write_bytes(b"invalid JSONL\n")
    pending = project.path / ".visverity-recovery" / "upgrade"
    pending.mkdir(parents=True)
    (pending / "marker").write_text("pending upgrade")
    before = _project_source_state(project)

    opened = Project.open(project.path, historical=True)

    assert [entry["name"] for entry in opened.load_classes()] == ["car"]
    assert _project_source_state(project) == before


@pytest.mark.parametrize("failure", ["corrupt_archive", "cancelled"])
def test_failed_historical_open_preserves_index_and_sources(tmp_path, failure):
    project = _new_project(tmp_path)
    _annotated_archive(project)
    if failure == "corrupt_archive":
        path = project.metadata_dir / "classes.csv"
        path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    before = _project_source_state(project)
    index_before = project.index_path.read_bytes()

    def progress(_done, _total, message):
        if failure == "cancelled" and message == "Publishing rebuilt project index...":
            raise RuntimeError("cancelled")

    with pytest.raises(
        (ValueError, RuntimeError), match="mismatched archive file|cancelled"
    ):
        Project.open(project.path, historical=True, progress=progress)

    assert project.index_path.read_bytes() == index_before
    assert _project_source_state(project) == before


@pytest.mark.parametrize("flag", ["allow_upgrade", "allow_recovery"])
def test_historical_open_rejects_editable_open_flags(tmp_path, flag):
    project = _new_project(tmp_path)
    before = _project_source_state(project)
    index_before = project.index_path.read_bytes()

    with pytest.raises(ValueError, match="historical"):
        Project.open(project.path, historical=True, **{flag: True})

    assert project.index_path.read_bytes() == index_before
    assert _project_source_state(project) == before


@pytest.mark.parametrize(
    "annotation_state",
    [None, "missing", "invalid", "orphan"],
)
def test_historical_rehydrate_preserves_csv_counts_without_reading_annotations(
    tmp_path, monkeypatch, annotation_state
):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    if annotation_state == "missing":
        annotation.unlink()
    elif annotation_state == "invalid":
        annotation.write_bytes(b"not-json\n")
    elif annotation_state == "orphan":
        (project.annotations_dir / "orphan.jsonl").write_bytes(b"{}\n")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = _project_source_state(project)
    open_file = Path.open
    rglob = Path.rglob

    def checked_open(path, *args, **kwargs):
        assert not path.is_relative_to(project.annotations_dir)
        return open_file(path, *args, **kwargs)

    def checked_rglob(path, *args, **kwargs):
        assert not path.is_relative_to(project.annotations_dir)
        return rglob(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", checked_open)
        patch.setattr(Path, "rglob", checked_rglob)
        project.rehydrate_project_index(historical=True)

    index = project.get_index()
    try:
        assert index.list_classes()[0].name == "car"
        media = index.get_media(media_id)
        assert media is not None
        assert (
            media.annotation_count,
            media.annotation_status,
            media.annotator_id,
        ) == (
            2,
            "done",
            "original",
        )
        assert (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = ? AND class_id = 1",
                (media_id,),
            )
            .fetchone()[0]
            == 2
        )
        assert index._get_connection().execute("PRAGMA user_version").fetchone()[0] == (
            INDEX_SCHEMA_VERSION
        )
    finally:
        index.close()
    assert _project_source_state(project) == before
    assert not project.was_upgraded
    assert project.access_mode is ProjectAccessMode.HISTORICAL_READ_ONLY


@pytest.mark.parametrize("version", [1, 2])
def test_historical_index_access_requires_existing_index(tmp_path, version):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    project.index_path.unlink()
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = _project_source_state(project)

    with pytest.raises(ProjectRecoveryRequired, match="historical.*index"):
        project.get_index()

    assert not project.index_path.exists()
    assert _project_source_state(project) == before


@pytest.mark.parametrize("version", [0, 1, 2])
@pytest.mark.parametrize(
    "mode", [ProjectAccessMode.HISTORICAL_READ_ONLY, ProjectAccessMode.UPGRADE_REQUIRED]
)
def test_read_only_index_access_requires_legacy_rebuild_without_modifying_index(
    tmp_path, monkeypatch, version, mode
):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(
        orjson.dumps({"version": max(1, version)})
    )
    project.index_path.unlink()
    with sqlite3.connect(project.index_path) as connection:
        connection.executescript((index_v1 if version < 2 else index_v2).CREATE_SQL)
        connection.execute(f"PRAGMA user_version = {version}")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'legacy')")
    project.set_access_mode(mode)
    before = _project_source_state(project)
    index_before = project.index_path.read_bytes()
    monkeypatch.setattr(
        ProjectIndex,
        "rebuild_legacy_annotations",
        lambda *_args, **_kwargs: pytest.fail("Direct access must not rebuild"),
    )

    with pytest.raises(ProjectRecoveryRequired, match="annotation rebuild"):
        project.get_index()

    assert project.index_path.read_bytes() == index_before
    with sqlite3.connect(project.index_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
        assert connection.execute("SELECT id, name FROM classes").fetchall() == [
            (7, "legacy")
        ]
    assert _project_source_state(project) == before


def test_historical_index_access_leaves_pending_upgrade_untouched(
    tmp_path, legacy_archive
):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "archived"}])
    project.archive_project_index()
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    pending = project.path / ".visverity-recovery" / "upgrade"
    pending.mkdir(parents=True)
    (pending / "marker").write_text("pending upgrade")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = _project_source_state(project)
    project.rehydrate_project_index(historical=True)

    index = project.get_index()
    try:
        assert [record.name for record in index.list_classes()] == ["archived"]
    finally:
        index.close()
    assert _project_source_state(project) == before


def test_historical_index_access_rejects_unsupported_project_format(tmp_path):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":999}\n')
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = _project_source_state(project)
    index_before = project.index_path.read_bytes()

    with pytest.raises(ValueError, match="Unsupported VisVerity project version"):
        project.get_index()

    assert _project_source_state(project) == before
    assert project.index_path.read_bytes() == index_before


def test_historical_index_access_rejects_corrupt_index(tmp_path):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    project.index_path.write_bytes(b"not a sqlite database")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = _project_source_state(project)

    with pytest.raises(sqlite3.DatabaseError):
        project.get_index()

    assert project.index_path.read_bytes() == b"not a sqlite database"
    assert _project_source_state(project) == before


@pytest.mark.parametrize(
    "damage, message",
    [
        ("unsupported_project", "Unsupported VisVerity project version"),
        ("manifest_version", "does not match project descriptor version"),
        ("missing_manifest", "Missing archive manifest"),
        ("checksum", "mismatched archive file"),
    ],
)
def test_failed_historical_rehydrate_preserves_index_and_source(
    tmp_path, damage, message
):
    project = _new_project(tmp_path)
    _annotated_archive(project)
    if damage == "unsupported_project":
        project.project_descriptor_path.write_bytes(b'{"version":999}\n')
    elif damage == "manifest_version":
        project.project_descriptor_path.write_bytes(b'{"version":2}\n')
    elif damage == "missing_manifest":
        (project.metadata_dir / "manifest.jsonl").unlink()
    elif damage == "checksum":
        path = project.metadata_dir / "classes.csv"
        path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    before = _project_source_state(project)
    database = project.index_path.read_bytes()

    with pytest.raises(ValueError, match=message):
        project.rehydrate_project_index(historical=True)

    assert project.index_path.read_bytes() == database
    assert _project_source_state(project) == before


def _project_with_pending_archive_rollback(tmp_path, monkeypatch):
    from visverity.projects.index_archive import recovery_dir

    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "previous"}])
    project.archive_project_index()
    project.save_classes([{"id": 1, "name": "selected-revision"}])
    journal = recovery_dir(project.metadata_dir) / "journal.json"
    unlink = Path.unlink

    def interrupt(path, *args, **kwargs):
        if path == journal:
            raise OSError("interrupted after publication")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        with pytest.raises(OSError, match="interrupted after publication"):
            project.archive_project_index()
    return project, journal


@pytest.mark.parametrize(
    "mode, detail",
    [
        (ProjectAccessMode.HISTORICAL_READ_ONLY, None),
        (ProjectAccessMode.UPGRADE_REQUIRED, None),
        (ProjectAccessMode.BLOCKED, "Checkout failed"),
    ],
)
def test_non_editable_index_access_preserves_pending_archive_rollback(
    tmp_path, monkeypatch, mode, detail
):
    project, journal = _project_with_pending_archive_rollback(tmp_path, monkeypatch)
    project.set_access_mode(mode, reason=detail)
    before = _project_source_state(project)

    index = project.get_index()
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()

    assert _project_source_state(project) == before
    assert journal.exists()


def test_editable_index_access_applies_pending_archive_rollback(tmp_path, monkeypatch):
    project, journal = _project_with_pending_archive_rollback(tmp_path, monkeypatch)
    classes_csv = project.metadata_dir / "classes.csv"
    assert b"selected-revision" in classes_csv.read_bytes()

    index = project.get_index()
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()

    assert b"previous" in classes_csv.read_bytes()
    assert not journal.exists()


def test_historical_rehydrate_does_not_apply_pending_archive_rollback(
    tmp_path, monkeypatch
):
    project, journal = _project_with_pending_archive_rollback(tmp_path, monkeypatch)
    before = _project_source_state(project)

    project.rehydrate_project_index(historical=True)

    index = ProjectIndex(project.index_path)
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()
    assert _project_source_state(project) == before
    assert journal.exists()


def test_cancelled_historical_rehydrate_keeps_existing_index(tmp_path):
    project = _new_project(tmp_path)
    _annotated_archive(project)
    before = _project_source_state(project)
    database = project.index_path.read_bytes()

    def cancel(_done, _total, message):
        if message == "Publishing rebuilt project index...":
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        project.rehydrate_project_index(historical=True, progress=cancel)

    assert project.index_path.read_bytes() == database
    assert _project_source_state(project) == before


@pytest.mark.parametrize("directory", ["annotations", "media"])
def test_historical_rehydrate_does_not_recreate_missing_directories(
    tmp_path, directory
):
    project = _new_project(tmp_path)
    missing = project.path / directory
    missing.rmdir()
    database = project.index_path.read_bytes()

    with pytest.raises(ValueError, match="required VisVerity project directories"):
        project.rehydrate_project_index(historical=True)

    assert not missing.exists()
    assert project.index_path.read_bytes() == database


def test_recovery_reconciles_jsonl_counts_without_changing_annotations_or_workflow(
    tmp_path, caplog
):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    before = annotation.read_bytes()
    project.index_path.unlink()

    restored = Project.open(project.path, allow_recovery=True)

    index = restored.get_index()
    try:
        row = (
            index._get_connection()
            .execute(
                "SELECT m.annotation_status, m.annotator_id, "
                "COALESCE((SELECT SUM(count) FROM media_class_counts WHERE media_id = m.id), 0) "
                "FROM media m WHERE m.id = ?",
                (media_id,),
            )
            .fetchone()
        )
        assert tuple(row) == ("done", "original", 1)
        assert (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = ?", (media_id,)
            )
            .fetchone()[0]
            == 1
        )
        assert "media_class_counts" in index.dirty_archive_tables()
    finally:
        index.close()
    assert annotation.read_bytes() == before
    assert "corrected annotation counts" in caplog.text


def test_recovery_treats_missing_annotation_file_as_empty(tmp_path):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    other_annotation = annotation.with_name("b.png.jsonl")
    other_annotation.write_bytes(annotation.read_bytes())
    index = project.get_index()
    try:
        run_id = index.create_annotation_run(name="test run")
        index.set_annotation_state(
            media_id, status="done", run_id=run_id, annotator_id="original"
        )
        other_id = index.upsert_media(rel_path="media/nested/b.png")
        index.replace_media_class_counts(other_id, {("bbox", 1): 1})
    finally:
        index.close()
    project.archive_project_index()
    annotation.unlink()
    project.index_path.write_bytes(b"corrupt")

    restored = Project.open(project.path, allow_recovery=True)

    index = restored.get_index()
    try:
        media = index.get_media(media_id)
        assert media.annotation_count == 0
        assert media.annotation_status == "done"
        assert media.annotator_id == "original"
        assert media.current_run_id == run_id
        assert index.get_media(other_id).annotation_count == 1
        assert index.summary_stats().total_annotations == 1
        assert "media_class_counts" in index.dirty_archive_tables()
    finally:
        index.close()
    assert not annotation.exists()
    assert other_annotation.exists()


@pytest.mark.parametrize(
    "damage", ["invalid_jsonl", "unreadable_jsonl", "unknown_class", "orphan_jsonl"]
)
def test_invalid_annotation_recovery_preserves_previous_index(tmp_path, damage):
    project = _new_project(tmp_path)
    _media_id, annotation = _annotated_archive(project)
    if damage == "unreadable_jsonl":
        annotation.unlink()
        annotation.mkdir()
    elif damage == "invalid_jsonl":
        annotation.write_bytes(b"not-json\n")
    elif damage == "unknown_class":
        payload = orjson.loads(annotation.read_bytes())
        payload["class_id"] = 999
        annotation.write_bytes(orjson.dumps(payload) + b"\n")
    else:
        (project.annotations_dir / "orphan.png.jsonl").write_bytes(b"{}\n")
    project.index_path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="(JSONL|recover media)"):
        Project.open(project.path, allow_recovery=True)
    assert project.index_path.read_bytes() == b"corrupt"


def test_deleted_media_without_jsonl_restores_with_zero_counts(tmp_path):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    annotation.unlink()
    with closing(sqlite3.connect(project.index_path)) as connection, connection:
        connection.execute("UPDATE media SET is_deleted = 1 WHERE id = ?", (media_id,))
    project.archive_project_index()
    project.index_path.unlink()

    restored = Project.open(project.path, allow_recovery=True)
    index = restored.get_index()
    try:
        row = (
            index._get_connection()
            .execute(
                "SELECT m.is_deleted, "
                "COALESCE((SELECT SUM(count) FROM media_class_counts WHERE media_id = m.id), 0), "
                "m.annotation_status FROM media m WHERE m.id = ?",
                (media_id,),
            )
            .fetchone()
        )
        assert tuple(row) == (1, 0, "done")
        assert (
            index._get_connection()
            .execute(
                "SELECT COUNT(*) FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()


def test_deleted_media_survives_archive_recovery_and_restore(tmp_path):
    project = _new_project(tmp_path)
    media_id, annotation = _annotated_archive(project)
    original = annotation.read_bytes()
    index = project.get_index()
    try:
        image = project.resolve_media_path(index.get_media(media_id))
    finally:
        index.close()
    project.delete_image(image, media_id=media_id)
    project.archive_project_index()
    project.index_path.unlink()

    reopened = Project.open(project.path, allow_recovery=True)
    index = reopened.get_index()
    try:
        deleted = index.get_media(media_id, include_deleted=True)
        assert deleted is not None
        assert deleted.is_deleted
        assert deleted.annotation_count == 1
        assert deleted.annotation_status == "done"
        assert index.summary_stats().total_active_media == 0
    finally:
        index.close()
    assert annotation.read_bytes() == original
    assert reopened.restore_deleted_media(media_id) is False
    assert annotation.read_bytes() == original
    index = reopened.get_index()
    try:
        restored = index.get_media(media_id)
        assert restored is not None
        assert restored.annotation_count == 1
        assert restored.annotation_status == "done"
    finally:
        index.close()
