from __future__ import annotations

from pathlib import Path

import orjson
import pytest

from visverity.projects.project import PROJECT_FORMAT_VERSION, Project
from visverity.projects.schema import TABLE_NAMES


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo"
    return Project.create(project_path)


def test_create_writes_versioned_marker_without_creating_oxen(tmp_path: Path) -> None:
    project = _new_project(tmp_path)

    assert project.marker_path == project.path / ".visverity"
    assert orjson.loads(project.marker_path.read_bytes()) == {
        "version": PROJECT_FORMAT_VERSION
    }
    assert not (project.path / ".oxen").exists()
    assert project.oxenignore_path.is_file()
    assert project.is_project_folder
    assert Project.open(project.path).path == project.path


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
def test_invalid_markers_are_rejected_without_modifying_project(
    tmp_path: Path, contents: bytes
) -> None:
    project = _new_project(tmp_path)
    project.marker_path.write_bytes(contents)
    project.index_path.unlink()

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="project marker"):
        Project.open(project.path)
    assert not project.index_path.exists()
    with pytest.raises(FileExistsError):
        Project.create(project.path)
    assert project.marker_path.read_bytes() == contents


def test_marker_is_required_even_for_legacy_folder_layout(tmp_path: Path) -> None:
    path = tmp_path / "old.slproj"
    path.mkdir()
    for folder in (".oxen", "annotations", "media"):
        (path / folder).mkdir()
    project = Project(path)

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="project marker"):
        Project.open(path)
    assert not project.index_path.exists()


@pytest.mark.parametrize("missing", ["annotations", "media"])
def test_marker_alone_does_not_validate_missing_directories(
    tmp_path: Path, missing: str
) -> None:
    project = _new_project(tmp_path)
    (project.path / missing).rmdir()

    assert not project.is_project_folder
    with pytest.raises(ValueError, match="required VisVerity project directories"):
        Project.open(project.path)


def test_create_does_not_overwrite_existing_marker(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    marker = project.marker_path.read_bytes()

    with pytest.raises(FileExistsError):
        Project.create(project.path)
    assert project.marker_path.read_bytes() == marker


@pytest.mark.parametrize("damage", ["missing", "corrupt", "empty"])
def test_open_rejects_invalid_index_without_replacing_it(
    tmp_path: Path, damage: str
) -> None:
    project = _new_project(tmp_path)
    if damage == "missing":
        project.index_path.unlink()
    else:
        project.index_path.write_bytes(b"corrupt" if damage == "corrupt" else b"")
    before = project.index_path.read_bytes() if project.index_path.exists() else None

    with pytest.raises(ValueError, match="project index"):
        Project.open(project.path)
    after = project.index_path.read_bytes() if project.index_path.exists() else None
    assert after == before


@pytest.mark.parametrize("damage", ["missing", "corrupt", "invalid_row"])
def test_open_rejects_invalid_metadata(tmp_path: Path, damage: str) -> None:
    project = _new_project(tmp_path)
    path = project.metadata_dir / "classes.csv"
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_text("invalid\n", encoding="utf-8")
    else:
        with path.open("a", encoding="utf-8") as file:
            file.write('1|"unterminated\n')

    with pytest.raises(ValueError, match="project metadata"):
        Project.open(project.path)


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
    )


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_write_oxenignore_preserves_existing_rules_and_adds_missing_once(
    tmp_path: Path, ending: bytes
) -> None:
    project = Project(tmp_path)
    original = b"# User rules\r\nmedia/private/\r\n*.sqlite" + ending
    project.oxenignore_path.write_bytes(original)

    project.write_oxenignore()

    expected = original + (b"\n" if not ending else b"") + (
        b"project_index.sqlite\nproject_index.sqlite-*\n*.sqlite-*\n"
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
