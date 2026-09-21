from __future__ import annotations

from pathlib import Path
from typing import Any

import orjson
from visverity.annotation import annotation_io_controller as io_module
from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.projects.project import Project


def _create_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "example.slproj"
    project = Project(path=project_path, name="Example")
    project.initialize()
    return project


def test_load_annotations_for_image_filters_to_dict_entries(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()
    image_path = project.path / "media" / "frame_0001.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(b"fake")

    annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
    with open(annotation_path, "w", encoding="utf-8") as handle:
        handle.write(orjson.dumps({"id": 1}).decode("utf-8") + "\n")
        handle.write("\n")
        handle.write(orjson.dumps({"id": 2}).decode("utf-8") + "\n")

    result = controller.load_annotations_for_image(project, image_path)

    assert result.ok is True
    assert result.annotation_path == annotation_path
    assert result.annotations == [{"id": 1}, {"id": 2}]


def test_load_annotations_for_image_returns_empty_when_missing(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()
    image_path = project.path / "media" / "missing.png"

    result = controller.load_annotations_for_image(project, image_path)

    assert result.ok is True
    assert result.annotations == []
    assert result.annotation_path == project.annotations_dir / "missing.png.jsonl"


def test_load_annotations_for_image_reports_json_error(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()
    image_path = project.path / "media" / "broken.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(b"fake")

    annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
    annotation_path.write_text("{not valid json", encoding="utf-8")

    result = controller.load_annotations_for_image(project, image_path)

    assert result.ok is False
    assert result.annotations == []
    assert result.error is not None
    assert "Unable to load annotations" in result.error


def test_save_annotations_writes_jsonl_payload(tmp_path: Path) -> None:
    controller = AnnotationIOController()
    annotation_path = tmp_path / "nested" / "frame.png.jsonl"

    result = controller.save_annotations(annotation_path, [{"id": 9, "bbox": [1, 2, 3, 4]}])

    assert result.ok is True
    assert annotation_path.exists()
    lines = annotation_path.read_text(encoding="utf-8").splitlines()
    payload = [orjson.loads(line) for line in lines]
    assert payload == [{"id": 9, "bbox": [1, 2, 3, 4]}]


def test_load_image_returns_empty_result_for_none_path() -> None:
    controller = AnnotationIOController()

    result = controller.load_image(None)

    assert result.ok is True
    assert result.image_path is None
    assert result.pixmap is None


def test_load_image_returns_loaded_pixmap(monkeypatch, tmp_path: Path) -> None:
    controller = AnnotationIOController()
    image_path = tmp_path / "frame.png"
    image_path.write_bytes(b"fake")

    class _FakePixmap:
        def __init__(self, path: str) -> None:
            self.path = path

        def isNull(self) -> bool:
            return False

    monkeypatch.setattr(io_module, "QPixmap", _FakePixmap)

    result = controller.load_image(image_path)

    assert result.ok is True
    assert result.image_path == image_path
    assert isinstance(result.pixmap, _FakePixmap)
    assert result.pixmap.path == str(image_path)


def test_load_image_reports_failure_when_pixmap_is_null(monkeypatch, tmp_path: Path) -> None:
    controller = AnnotationIOController()
    image_path = tmp_path / "broken.png"
    image_path.write_bytes(b"fake")

    class _FakePixmap:
        def __init__(self, _path: str) -> None:
            pass

        def isNull(self) -> bool:
            return True

    monkeypatch.setattr(io_module, "QPixmap", _FakePixmap)

    result = controller.load_image(image_path)

    assert result.ok is False
    assert result.image_path == image_path
    assert result.pixmap is None
    assert result.error == f"Unable to load image: {image_path}"


def test_annotation_path_for_image_mirrors_subdirectory_structure(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()

    # Image in a subdirectory: media/batch_1/sub/image.jpg
    image_path = project.path / "media" / "batch_1" / "sub" / "image.jpg"
    expected = project.annotations_dir / "batch_1" / "sub" / "image.jpg.jsonl"

    annotation_path = controller.annotation_path_for_image(project, image_path)
    assert annotation_path == expected

    # Relative path starting with media/
    rel_path = Path("media/batch_1/image.jpg")
    expected_rel = project.annotations_dir / "batch_1" / "image.jpg.jsonl"
    assert controller.annotation_path_for_image(project, rel_path) == expected_rel

    # Image directly under media/
    flat_image = project.path / "media" / "flat.jpg"
    expected_flat = project.annotations_dir / "flat.jpg.jsonl"
    assert controller.annotation_path_for_image(project, flat_image) == expected_flat


def test_load_image_info_for_image_prefers_index_record(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()
    image_path = project.path / "media" / "frame_0002.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(b"fake")

    rel_path = image_path.resolve().relative_to(project.path.resolve()).as_posix()
    index = project.get_index()
    index.upsert_media(
        rel_path=rel_path,
        width=123,
        height=456,
    )
    index.close()

    result = controller.load_image_info_for_image(project, image_path)

    assert result.ok is True
    assert result.payload is not None
    assert result.payload["media_id"] is not None
    assert result.payload["width"] == 123
    assert result.payload["height"] == 456


def test_load_image_info_for_image_falls_back_when_not_indexed(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    controller = AnnotationIOController()
    image_path = tmp_path / "outside.png"
    image_path.write_bytes(b"fake")

    result = controller.load_image_info_for_image(project, image_path)

    assert result.ok is True
    assert result.payload is not None
    assert result.payload["media_id"] is None
    assert result.payload["rel_path"] is None
