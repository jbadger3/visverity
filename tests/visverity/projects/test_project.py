from __future__ import annotations

from pathlib import Path
import sqlite3

import orjson
import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.projects import project as project_module
from visverity.projects.format_versions import INDEX_SCHEMA_VERSION
from visverity.projects.index_archive import validate_archive
from visverity.projects.index_version import IndexVersionError
from visverity.projects.project import (
    PROJECT_FORMAT_VERSION,
    Project,
    ProjectRecoveryRequired,
    ProjectUpgradeRequired,
)
from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import TABLE_NAMES


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo"
    return Project.create(project_path)


def test_annotation_save_failure_preserves_published_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _new_project(tmp_path)
    path = project.annotations_dir / "image.png.jsonl"
    path.write_bytes(b"previous contents\n")

    def fail_replace(self: Path, target: Path) -> Path:
        raise OSError("injected replacement failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    result = project.save_annotations(
        path, [BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))]
    )

    assert not result.ok
    assert str(path) in (result.error or "")
    assert path.read_bytes() == b"previous contents\n"
    assert list(path.parent.iterdir()) == [path]


def test_annotation_serialization_failure_preserves_published_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _new_project(tmp_path)
    path = project.annotations_dir / "image.png.jsonl"
    path.write_bytes(b"previous contents\n")

    original = project_module.annotation_to_json
    calls = 0

    def fail_serialization(annotation: BBoxAnnotation) -> dict:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("injected serialization failure")
        return original(annotation)

    monkeypatch.setattr(project_module, "annotation_to_json", fail_serialization)
    result = project.save_annotations(
        path,
        [
            BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0)),
            BBoxAnnotation(id=2, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0)),
        ],
    )

    assert not result.ok
    assert path.read_bytes() == b"previous contents\n"
    assert list(path.parent.iterdir()) == [path]


def test_create_writes_versioned_descriptor_without_creating_oxen(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)

    assert project.project_descriptor_path == project.path / ".visverity"
    assert orjson.loads(project.project_descriptor_path.read_bytes()) == {
        "version": PROJECT_FORMAT_VERSION
    }
    assert not (project.path / ".oxen").exists()
    assert project.oxenignore_path.is_file()
    assert project.is_project_folder
    assert Project.open(project.path).path == project.path
    with sqlite3.connect(project.index_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == INDEX_SCHEMA_VERSION
        )


@pytest.mark.parametrize("tracked", [False, True])
def test_open_unversioned_index_preserves_live_data(
    tmp_path: Path, tracked: bool
) -> None:
    project = _new_project(tmp_path)
    if tracked:
        (project.path / ".oxen").mkdir()
    project.save_classes([{"id": 7, "name": "local", "color": "#123456"}])
    with sqlite3.connect(project.index_path) as connection:
        connection.execute("DROP TABLE pending_annotation_reconciliation")
        connection.execute("PRAGMA user_version = 0")

    opened = Project.open(project.path)

    assert opened.classes == [{"id": 7, "name": "local", "color": "#123456"}]
    with sqlite3.connect(project.index_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == INDEX_SCHEMA_VERSION
        )


def test_unversioned_index_with_legacy_checksum_column_opens(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    with sqlite3.connect(project.index_path) as connection:
        connection.execute("DROP TABLE pending_annotation_reconciliation")
        connection.execute("PRAGMA user_version = 0")
        connection.execute("ALTER TABLE media ADD COLUMN checksum TEXT")

    assert Project.open(project.path).path == project.path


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
    assert opened.classes == [{"id": 1, "name": "Archived", "color": "#123456"}]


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


def test_save_class_colors_updates_cache_and_persisted_colors(tmp_path: Path) -> None:
    project = Project(tmp_path)
    project.save_classes(
        [
            {"id": 1, "name": "First", "color": "#123456", "extra": "retained"},
            {"id": 3, "name": "Third", "color": "#654321"},
        ]
    )

    project.save_class_colors({1: "#FF0000", 3: "#00FF00"})

    assert project.classes == [
        {"id": 1, "name": "First", "color": "#FF0000", "extra": "retained"},
        {"id": 3, "name": "Third", "color": "#00FF00"},
    ]
    assert [(entry["id"], entry["color"]) for entry in project.load_classes()] == [
        (1, "#FF0000"),
        (3, "#00FF00"),
    ]


def test_delete_image_removes_media_and_annotation_file(tmp_path: Path) -> None:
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
            has_annotations=False,
            object_count=0,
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
    assert not annotation_path.exists()


def test_delete_image_removes_nested_media_and_annotation_file(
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
            has_annotations=False,
            object_count=0,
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
    assert not annotation_path.exists()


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
        b".visverity-recovery/\n.visverity-annotation.lock\n*.jsonl.tmp-*\n"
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
        + b".visverity-recovery/\n.visverity-annotation.lock\n*.jsonl.tmp-*\n"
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
    tmp_path, tracked
):
    project = _new_project(tmp_path)
    if tracked:
        (project.path / ".oxen").mkdir()
    project.save_classes([{"id": 7, "name": "unarchived", "color": "#123456"}])
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    (project.metadata_dir / "manifest.jsonl").unlink()
    before = project.index_path.read_bytes()

    with pytest.raises(ProjectUpgradeRequired, match="Commit upgrade changes"):
        Project.open(project.path)
    with pytest.raises(ProjectUpgradeRequired):
        project.get_index()
    assert project.index_path.read_bytes() == before
    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.was_upgraded
    assert upgraded.classes == [{"id": 7, "name": "unarchived", "color": "#123456"}]
    assert orjson.loads(project.project_descriptor_path.read_bytes()) == {
        "version": PROJECT_FORMAT_VERSION
    }
    assert (
        orjson.loads((project.metadata_dir / "manifest.jsonl").read_bytes())[
            "project_format_version"
        ]
        == PROJECT_FORMAT_VERSION
    )
    assert not (project.path / ".visverity-recovery").exists()
    assert not Project.open(project.path).was_upgraded


def test_upgrade_refreshes_same_size_archive_corruption(tmp_path):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 1, "name": "car"}])
    project.archive_project_index()
    path = project.metadata_dir / "classes.csv"
    path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')

    upgraded = Project.open(project.path, allow_upgrade=True)

    assert upgraded.classes[0]["name"] == "car"
    validate_archive(project.metadata_dir, allow_legacy=False)
    assert b"car" in path.read_bytes()


@pytest.mark.parametrize("damage", [None, "live_index", "backup"])
def test_interrupted_upgrade_is_gated_and_resumes_with_temporary_copies(
    tmp_path, monkeypatch, damage
):
    project = _new_project(tmp_path)
    project.save_classes([{"id": 7, "name": "live"}])
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    (project.metadata_dir / "manifest.jsonl").unlink()

    def interrupt(*args, **kwargs):
        raise OSError("upgrade interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(ProjectIndex, "archive", interrupt)
        with pytest.raises(OSError, match="upgrade interrupted"):
            Project.open(project.path, allow_upgrade=True)
    copies = project.path / ".visverity-recovery" / "upgrade"
    assert (copies / "ready.json").is_file()
    assert orjson.loads((copies / "marker").read_bytes()) == {"version": 1}
    with sqlite3.connect(copies / "index.sqlite") as saved:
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

    assert upgraded.classes[0]["name"] == "live"
    assert not copies.parent.exists()


def test_legacy_upgrade_and_recovery_require_separate_permissions(tmp_path):
    project = _new_project(tmp_path)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    (project.metadata_dir / "manifest.jsonl").unlink()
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
            has_annotations=True,
            object_count=2,
        )
        index.replace_media_class_counts(media_id, {1: 2}, object_count=2)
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
                "SELECT annotation_status, annotator_id, object_count FROM media WHERE id = ?",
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
        assert index.archive_needs_refresh()
    finally:
        index.close()
    assert annotation.read_bytes() == before
    assert "corrected annotation counts" in caplog.text


@pytest.mark.parametrize(
    "damage", ["missing_jsonl", "invalid_jsonl", "unknown_class", "orphan_jsonl"]
)
def test_invalid_annotation_recovery_preserves_previous_index(tmp_path, damage):
    project = _new_project(tmp_path)
    _media_id, annotation = _annotated_archive(project)
    if damage == "missing_jsonl":
        annotation.unlink()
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
    with sqlite3.connect(project.index_path) as connection:
        connection.execute("UPDATE media SET is_deleted = 1 WHERE id = ?", (media_id,))
    project.archive_project_index()
    project.index_path.unlink()

    restored = Project.open(project.path, allow_recovery=True)
    index = restored.get_index()
    try:
        row = (
            index._get_connection()
            .execute(
                "SELECT is_deleted, object_count, annotation_status FROM media WHERE id = ?",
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
