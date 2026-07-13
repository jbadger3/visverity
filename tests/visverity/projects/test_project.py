from __future__ import annotations

from pathlib import Path

from visverity.projects.project import Project


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo.slproj"
    return Project.create(project_path, name="Demo")


def test_delete_image_removes_reference_asset_and_annotation_file(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    source_image = (tmp_path / "image_a.png").resolve()
    source_image.write_bytes(b"image")

    index = project.get_index()
    try:
        asset_id = index.upsert_asset(
            storage_mode="reference",
            source_path=str(source_image),
        )
        index.set_annotation_state(
            asset_id,
            status="unstarted",
            has_annotations=False,
            object_count=0,
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{source_image.name}.json"
    annotation_path.write_text("[]", encoding="utf-8")

    project.delete_image(source_image)

    index = project.get_index()
    try:
        assert index.find_asset_by_source_path(str(source_image)) is None
    finally:
        index.close()
    assert not annotation_path.exists()


def test_delete_image_removes_copied_asset_and_legacy_annotation_file(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    copied_image_rel = Path("images") / "sub" / "image_b.jpg"
    copied_image_abs = (project.path / copied_image_rel).resolve()
    copied_image_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_image_abs.write_bytes(b"image")

    index = project.get_index()
    try:
        asset_id = index.upsert_asset(
            storage_mode="copied",
            rel_path=copied_image_rel.as_posix(),
            source_path=str(copied_image_abs),
        )
        index.set_annotation_state(
            asset_id,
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
        assert index.find_asset_by_rel_path(copied_image_rel.as_posix()) is None
    finally:
        index.close()
    assert not legacy_annotation_path.exists()
