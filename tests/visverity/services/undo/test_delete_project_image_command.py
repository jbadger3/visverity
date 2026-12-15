from __future__ import annotations

from pathlib import Path

from visverity.projects.project import Project
from visverity.services.undo.undo_commands import DeleteProjectImageCommand


def _new_project(tmp_path: Path) -> Project:
    return Project.create(tmp_path / "demo.slproj")


def test_delete_project_image_command_redo_undo_for_root_level_asset(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    image_path = (project.media_dir / "frame_a.png").resolve()
    image_path.write_bytes(b"img")
    rel_path = image_path.relative_to(project.path).as_posix()

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=rel_path)
        index.set_annotation_state(media_id, status="review")
        index.replace_media_class_counts(media_id, {("caption", -1): 3})
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{image_path.name}.jsonl"
    annotation_path.write_text(
        "".join(
            f'{{"id": {number}, "annotation_type": "caption", "caption": "frame"}}\n'
            for number in range(1, 4)
        ),
        encoding="utf-8",
    )

    command = DeleteProjectImageCommand(project=project, image_path=image_path)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(rel_path) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_media_by_rel_path(rel_path)
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "review"
        assert restored.annotation_count == 3
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_project_image_command_redo_undo_for_copied_asset(
    tmp_path: Path,
) -> None:
    project = _new_project(tmp_path)
    copied_rel = Path("media") / "sub" / "frame_b.jpg"
    copied_abs = (project.path / copied_rel).resolve()
    copied_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_abs.write_bytes(b"img")

    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path=copied_rel.as_posix())
        index.set_annotation_state(media_id, status="done")
        index.replace_media_class_counts(media_id, {("caption", -1): 1})
    finally:
        index.close()

    annotation_path = project.annotation_path_for_image(copied_abs)
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_text(
        '{"id": 1, "annotation_type": "caption", "caption": "frame"}\n',
        encoding="utf-8",
    )

    command = DeleteProjectImageCommand(project=project, image_path=copied_abs)
    command.redo()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(copied_rel.as_posix()) is None
    finally:
        index.close()
    assert not annotation_path.exists()

    command.undo()

    index = project.get_index()
    try:
        restored = index.find_media_by_rel_path(copied_rel.as_posix())
        assert restored is not None
        state = index.get_annotation_state(restored.id)
        assert state is not None
        assert state.status == "done"
    finally:
        index.close()
    assert annotation_path.exists()
