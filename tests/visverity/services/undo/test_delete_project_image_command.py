from __future__ import annotations

from pathlib import Path

from visverity.projects.project import Project
from visverity.services.undo.undo_commands import DeleteProjectImageCommand


def _new_project(tmp_path: Path) -> Project:
    return Project.create(tmp_path / "demo.slproj", "Demo")


def test_delete_project_image_command_redo_undo_for_reference_asset(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    image_path = (tmp_path / "frame_a.png").resolve()
    image_path.write_bytes(b"img")

    index = project.get_index()
    try:
        asset_id = index.upsert_asset(
            storage_mode="reference",
            source_path=str(image_path),
        )
        index.set_annotation_state(
            asset_id,
            status="review",
            has_annotations=True,
            object_count=3,
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{image_path.name}.json"
    annotation_path.write_text('[{"id": 1}]', encoding="utf-8")

    command = DeleteProjectImageCommand(project=project, image_path=image_path)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_asset_by_source_path(str(image_path)) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_asset_by_source_path(str(image_path))
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "review"
        assert state.object_count == 3
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_project_image_command_redo_undo_for_copied_asset(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    copied_rel = Path("images") / "sub" / "frame_b.jpg"
    copied_abs = (project.path / copied_rel).resolve()
    copied_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_abs.write_bytes(b"img")

    index = project.get_index()
    try:
        asset_id = index.upsert_asset(
            storage_mode="copied",
            rel_path=copied_rel.as_posix(),
            source_path=str(copied_abs),
        )
        index.set_annotation_state(
            asset_id,
            status="done",
            has_annotations=True,
            object_count=1,
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{copied_abs.name}.json"
    annotation_path.write_text('[]', encoding="utf-8")

    command = DeleteProjectImageCommand(project=project, image_path=copied_abs)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_asset_by_rel_path(copied_rel.as_posix()) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_asset_by_rel_path(copied_rel.as_posix())
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "done"
    finally:
        index.close()
    assert annotation_path.exists()
