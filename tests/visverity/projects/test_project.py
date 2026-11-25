from __future__ import annotations

from pathlib import Path

import orjson
from visverity.projects.project import Project
from visverity.projects.schema import TABLE_NAMES


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo.slproj"
    return Project.create(project_path)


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


def test_migrate_legacy_media_folder_renames_and_rewrites_rel_paths(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    legacy_dir = project.path / "images"
    project.media_dir.rmdir()
    legacy_dir.mkdir()
    legacy_image = legacy_dir / "sub" / "a.png"
    legacy_image.parent.mkdir(parents=True, exist_ok=True)
    legacy_image.write_bytes(b"img")

    index = project.get_index()
    try:
        index.upsert_media(rel_path="images/sub/a.png")
    finally:
        index.close()

    migrated = project.migrate_legacy_media_folder()

    assert migrated is True
    assert not legacy_dir.exists()
    assert (project.media_dir / "sub" / "a.png").exists()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path("images/sub/a.png") is None
        media = index.find_media_by_rel_path("media/sub/a.png")
        assert media is not None
    finally:
        index.close()


def test_migrate_legacy_media_folder_is_noop_when_media_already_exists(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    legacy_dir = project.path / "images"
    legacy_dir.mkdir()

    migrated = project.migrate_legacy_media_folder()

    assert migrated is False
    assert legacy_dir.exists()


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


def test_delete_image_removes_nested_media_and_legacy_annotation_file(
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

    legacy_annotation_path = project.annotation_path(copied_image_abs.name)
    legacy_annotation_path.write_text("[]", encoding="utf-8")

    project.delete_image(copied_image_abs)

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(copied_image_rel.as_posix()) is None
    finally:
        index.close()
    assert not legacy_annotation_path.exists()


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
