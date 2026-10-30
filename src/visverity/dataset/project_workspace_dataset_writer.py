from __future__ import annotations

from pathlib import Path
from typing import Any

from visverity.projects.project import Project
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
        annotations: list[dict[str, Any]],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del reason
        media_path = self._resolve_media_path(media_id)
        if media_path is None:
            return WorkspaceDatasetWriteResult(ok=False, error=f"Unknown media_id: {media_id}")

        annotation_path = self._project.annotation_path_for_image(media_path)
        normalized_annotations = [
            dict(annotation)
            for annotation in annotations
            if isinstance(annotation, dict)
        ]
        save_result = self._project.save_annotations(annotation_path, normalized_annotations)
        if save_result.ok:
            self._sync_index_counts(media_id, normalized_annotations)
        return WorkspaceDatasetWriteResult(ok=save_result.ok, error=save_result.error)

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        patch: dict[str, Any],
    ) -> WorkspaceDatasetWriteResult:
        media_path = self._resolve_media_path(media_id)
        if media_path is None or not isinstance(annotation_key, str) or not annotation_key:
            return WorkspaceDatasetWriteResult(ok=False, error=f"Unknown media_id: {media_id}")
        if not isinstance(patch, dict):
            return WorkspaceDatasetWriteResult(ok=False, error="Patch must be a dictionary")

        annotation_result = self._project.load_annotations_for_image(media_path)
        annotations = [
            dict(annotation)
            for annotation in annotation_result.annotations
            if isinstance(annotation, dict)
        ]
        target_index = self._resolve_annotation_index(annotations, annotation_key)
        if target_index is None:
            return WorkspaceDatasetWriteResult(ok=False, error=f"Unknown annotation key: {annotation_key}")

        updated_annotation = dict(annotations[target_index])
        updated_annotation.update(patch)
        annotations[target_index] = updated_annotation
        save_result = self._project.save_annotations(annotation_result.annotation_path, annotations)
        if save_result.ok:
            self._sync_index_counts(media_id, annotations)
        return WorkspaceDatasetWriteResult(ok=save_result.ok, error=save_result.error)

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del reason
        media_path = self._resolve_media_path(media_id)
        if media_path is None:
            return WorkspaceDatasetWriteResult(ok=False, error=f"Unknown media_id: {media_id}")
        if not annotation_keys:
            return WorkspaceDatasetWriteResult(ok=False, error="No annotation keys provided")

        annotation_result = self._project.load_annotations_for_image(media_path)
        annotations = [
            dict(annotation)
            for annotation in annotation_result.annotations
            if isinstance(annotation, dict)
        ]

        indices_to_remove: set[int] = set()
        for key in annotation_keys:
            index = self._resolve_annotation_index(annotations, key)
            if index is not None:
                indices_to_remove.add(index)

        if not indices_to_remove:
            return WorkspaceDatasetWriteResult(ok=False, error="No matching annotations found")

        remaining_annotations = [
            annotation
            for index, annotation in enumerate(annotations)
            if index not in indices_to_remove
        ]
        save_result = self._project.save_annotations(
            annotation_result.annotation_path,
            remaining_annotations,
        )
        if save_result.ok:
            self._sync_index_counts(media_id, remaining_annotations)
        return WorkspaceDatasetWriteResult(ok=save_result.ok, error=save_result.error)

    def _sync_index_counts(self, media_id: int, annotations: list[dict[str, Any]]) -> None:
        class_counts: dict[int, int] = {}
        for annotation in annotations:
            class_value = annotation.get("category_id", annotation.get("class_id"))
            if class_value is None:
                continue
            class_id = int(class_value)
            class_counts[class_id] = class_counts.get(class_id, 0) + 1

        index = self._project.get_index()
        try:
            index.replace_media_class_counts(int(media_id), class_counts, object_count=len(annotations))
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
        annotations: list[dict[str, Any]],
        annotation_key: str,
    ) -> int | None:
        if annotation_key.startswith("id:"):
            target_id = annotation_key.split(":", 1)[1].strip()
            for index, annotation in enumerate(annotations):
                candidate = annotation.get("id")
                if str(candidate).strip() == target_id:
                    return index
            return None

        if annotation_key.startswith("row:"):
            row_text = annotation_key.split(":", 1)[1].strip()
            if not row_text.isdigit():
                return None
            row_index = int(row_text) - 1
            if 0 <= row_index < len(annotations):
                return row_index
            return None

        return None