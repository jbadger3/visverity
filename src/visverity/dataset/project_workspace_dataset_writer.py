from __future__ import annotations

from pathlib import Path

from visverity.annotation.types import Annotation
from visverity.projects.project import Project, ProjectAccessMode, SaveResult
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult


class ProjectWorkspaceDatasetWriter:
    """Concrete workspace data writer backed by project annotation files."""

    def __init__(
        self,
        *,
        project: Project,
    ) -> None:
        self._project = project

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[Annotation],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del reason
        block_reason = self._project.write_block_reason
        if block_reason is not None:
            return WorkspaceDatasetWriteResult(ok=False, error=block_reason)
        media_path = self._resolve_media_path(media_id)
        if media_path is None:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )

        annotation_path = self._project.annotation_path_for_image(media_path)
        normalized_annotations = list(annotations)
        if any(
            not isinstance(annotation, Annotation)
            for annotation in normalized_annotations
        ):
            return WorkspaceDatasetWriteResult(
                ok=False, error="Annotations must use the typed annotation model"
            )
        save_result = self._project.save_annotations(
            annotation_path, normalized_annotations
        )
        return self._finish_save(media_id, normalized_annotations, save_result)

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
    ) -> WorkspaceDatasetWriteResult:
        block_reason = self._project.write_block_reason
        if block_reason is not None:
            return WorkspaceDatasetWriteResult(ok=False, error=block_reason)
        media_path = self._resolve_media_path(media_id)
        if (
            media_path is None
            or not isinstance(annotation_key, str)
            or not annotation_key
        ):
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )
        if not isinstance(annotation, Annotation):
            return WorkspaceDatasetWriteResult(
                ok=False, error="Replacement must use the typed annotation model"
            )

        annotation_result = self._project.load_annotations_for_image(media_path)
        if not annotation_result.ok:
            self._project.set_access_mode(
                ProjectAccessMode.BLOCKED,
                reason=f"{annotation_result.error}. Resolve this problem before editing.",
            )
            return WorkspaceDatasetWriteResult(ok=False, error=annotation_result.error)
        annotations = list(annotation_result.annotations)
        target_index = self._resolve_annotation_index(annotations, annotation_key)
        if target_index is None:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown annotation key: {annotation_key}"
            )
        if annotations[target_index].id != annotation.id:
            return WorkspaceDatasetWriteResult(
                ok=False, error="Replacement annotation must preserve its ID"
            )
        annotations[target_index] = annotation
        save_result = self._project.save_annotations(
            annotation_result.annotation_path, annotations
        )
        return self._finish_save(media_id, annotations, save_result)

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del reason
        block_reason = self._project.write_block_reason
        if block_reason is not None:
            return WorkspaceDatasetWriteResult(ok=False, error=block_reason)
        media_path = self._resolve_media_path(media_id)
        if media_path is None:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )
        if not annotation_keys:
            return WorkspaceDatasetWriteResult(
                ok=False, error="No annotation keys provided"
            )

        annotation_result = self._project.load_annotations_for_image(media_path)
        if not annotation_result.ok:
            self._project.set_access_mode(
                ProjectAccessMode.BLOCKED,
                reason=f"{annotation_result.error}. Resolve this problem before editing.",
            )
            return WorkspaceDatasetWriteResult(ok=False, error=annotation_result.error)
        annotations = list(annotation_result.annotations)

        indices_to_remove: set[int] = set()
        for key in annotation_keys:
            index = self._resolve_annotation_index(annotations, key)
            if index is not None:
                indices_to_remove.add(index)

        if not indices_to_remove:
            return WorkspaceDatasetWriteResult(
                ok=False, error="No matching annotations found"
            )

        remaining_annotations = [
            annotation
            for index, annotation in enumerate(annotations)
            if index not in indices_to_remove
        ]
        save_result = self._project.save_annotations(
            annotation_result.annotation_path,
            remaining_annotations,
        )
        return self._finish_save(media_id, remaining_annotations, save_result)

    def _finish_save(
        self, media_id: int, annotations: list[Annotation], result: SaveResult
    ) -> WorkspaceDatasetWriteResult:
        if not result.ok:
            return WorkspaceDatasetWriteResult(ok=False, error=result.error)
        try:
            self._sync_index_counts(media_id, annotations)
        except Exception as exc:
            message = (
                f"Annotations were saved to {result.annotation_path}, but the project "
                f"index {self._project.index_path} could not be updated: {exc}. "
                "Further edits are blocked; the index requires recovery before reopening."
            )
            self._project.set_access_mode(ProjectAccessMode.BLOCKED, reason=message)
            return WorkspaceDatasetWriteResult(ok=False, error=message)
        return WorkspaceDatasetWriteResult(ok=True)

    def _sync_index_counts(self, media_id: int, annotations: list[Annotation]) -> None:
        class_counts: dict[int, int] = {}
        for annotation in annotations:
            class_id = getattr(annotation, "class_id", None)
            if class_id is None:
                continue
            class_counts[class_id] = class_counts.get(class_id, 0) + 1

        index = self._project.get_index()
        try:
            index.replace_media_class_counts(
                int(media_id), class_counts, object_count=len(annotations)
            )
        finally:
            index.close()

    def _resolve_media_path(self, media_id: int) -> Path | None:
        index = self._project.get_index()
        try:
            record = index.get_media(int(media_id))
        finally:
            index.close()

        if record is None:
            return None
        assert record.rel_path, "Unable to resolve media path."
        return self._project.path / record.rel_path

    def _resolve_annotation_index(
        self,
        annotations: list[Annotation],
        annotation_key: str,
    ) -> int | None:
        if annotation_key.startswith("id:"):
            target_id = annotation_key.split(":", 1)[1].strip()
            for index, annotation in enumerate(annotations):
                if str(annotation.id).strip() == target_id:
                    return index
        return None
