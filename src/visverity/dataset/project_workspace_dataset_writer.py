from __future__ import annotations

from pathlib import Path

from visverity.annotation.types import Annotation
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult
from visverity.projects.project import Project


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
        try:
            with self._project.annotation_mutation(media_id):
                media_path = self._resolve_media_path(media_id)
                if media_path is None:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=f"Unknown media_id: {media_id}"
                    )

                normalized_annotations = list(annotations)
                if any(
                    not isinstance(annotation, Annotation)
                    for annotation in normalized_annotations
                ):
                    return WorkspaceDatasetWriteResult(
                        ok=False,
                        error="Annotations must use the typed annotation model",
                    )
                annotation_result = self._project.load_annotations_for_image(
                    media_path, for_mutation=True
                )
                if not annotation_result.ok:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=annotation_result.error, load_failed=True
                    )
                save_result = self._project.save_media_annotations(
                    media_id, normalized_annotations
                )
                return WorkspaceDatasetWriteResult(
                    ok=save_result.ok,
                    error=save_result.error,
                    published=save_result.published,
                    load_failed=save_result.load_failed,
                )
        except Exception as exc:
            return WorkspaceDatasetWriteResult(
                ok=False,
                error=f"Unable to replace annotations: {exc}",
                load_failed=True,
            )

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
    ) -> WorkspaceDatasetWriteResult:
        if not isinstance(annotation, Annotation):
            return WorkspaceDatasetWriteResult(
                ok=False, error="Replacement must use the typed annotation model"
            )

        try:
            with self._project.annotation_mutation(media_id):
                media_path = self._resolve_media_path(media_id)
                if (
                    media_path is None
                    or not isinstance(annotation_key, str)
                    or not annotation_key
                ):
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=f"Unknown media_id: {media_id}"
                    )
                annotation_result = self._project.load_annotations_for_image(
                    media_path, for_mutation=True
                )
                if not annotation_result.ok:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=annotation_result.error, load_failed=True
                    )
                annotations = list(annotation_result.annotations)
                target_index = self._resolve_annotation_index(
                    annotations, annotation_key
                )
                if target_index is None:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=f"Unknown annotation key: {annotation_key}"
                    )
                if annotations[target_index].id != annotation.id:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error="Replacement annotation must preserve its ID"
                    )
                annotations[target_index] = annotation
                save_result = self._project.save_media_annotations(
                    media_id, annotations
                )
                return WorkspaceDatasetWriteResult(
                    ok=save_result.ok,
                    error=save_result.error,
                    published=save_result.published,
                    load_failed=save_result.load_failed,
                )
        except Exception as exc:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unable to update annotation: {exc}", load_failed=True
            )

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del reason
        if not annotation_keys:
            return WorkspaceDatasetWriteResult(
                ok=False, error="No annotation keys provided"
            )

        try:
            with self._project.annotation_mutation(media_id):
                media_path = self._resolve_media_path(media_id)
                if media_path is None:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=f"Unknown media_id: {media_id}"
                    )
                annotation_result = self._project.load_annotations_for_image(
                    media_path, for_mutation=True
                )
                if not annotation_result.ok:
                    return WorkspaceDatasetWriteResult(
                        ok=False, error=annotation_result.error, load_failed=True
                    )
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
                save_result = self._project.save_media_annotations(
                    media_id, remaining_annotations
                )
                return WorkspaceDatasetWriteResult(
                    ok=save_result.ok,
                    error=save_result.error,
                    published=save_result.published,
                    load_failed=save_result.load_failed,
                )
        except Exception as exc:
            return WorkspaceDatasetWriteResult(
                ok=False, error=f"Unable to delete annotations: {exc}", load_failed=True
            )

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
