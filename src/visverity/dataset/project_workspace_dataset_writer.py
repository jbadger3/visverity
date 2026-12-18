from __future__ import annotations

from collections import Counter
from visverity.annotation.types import Annotation, annotation_count_key
from visverity.projects.project import Project
from visverity.projects.index_models import MediaRecord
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
        media = self._get_media(media_id)
        if media is None:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )

        annotation_path = self._project.annotation_path_for_media(media)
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
        if save_result.ok:
            self._sync_index_counts(media_id, normalized_annotations)
        return WorkspaceDatasetWriteResult(ok=save_result.ok, error=save_result.error)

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
        media = self._get_media(media_id)
        if media is None or not isinstance(annotation_key, str) or not annotation_key:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )
        if not isinstance(annotation, Annotation):
            return WorkspaceDatasetWriteResult(
                ok=False, error="Replacement must use the typed annotation model"
            )

        annotation_result = self._project.load_annotations(
            self._project.annotation_path_for_media(media)
        )
        if not annotation_result.ok:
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
        block_reason = self._project.write_block_reason
        if block_reason is not None:
            return WorkspaceDatasetWriteResult(ok=False, error=block_reason)
        media = self._get_media(media_id)
        if media is None:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unknown media_id: {media_id}"
            )
        if not annotation_keys:
            return WorkspaceDatasetWriteResult(
                ok=False, error="No annotation keys provided"
            )

        annotation_result = self._project.load_annotations(
            self._project.annotation_path_for_media(media)
        )
        if not annotation_result.ok:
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
        if save_result.ok:
            self._sync_index_counts(media_id, remaining_annotations)
        return WorkspaceDatasetWriteResult(ok=save_result.ok, error=save_result.error)

    def _sync_index_counts(self, media_id: int, annotations: list[Annotation]) -> None:
        class_counts = Counter(map(annotation_count_key, annotations))

        index = self._project.get_index()
        try:
            index.replace_media_class_counts(int(media_id), class_counts)
        finally:
            index.close()

    def _get_media(self, media_id: int) -> MediaRecord | None:
        index = self._project.get_index()
        try:
            record = index.get_media(int(media_id))
        finally:
            index.close()

        return record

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
