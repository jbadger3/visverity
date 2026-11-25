from __future__ import annotations

from visverity.annotation.types import Annotation
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult


class EmptyWorkspaceDatasetWriter:
    """Safe no-project writer that rejects all write attempts."""

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[Annotation],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotations, reason
        return WorkspaceDatasetWriteResult(ok=False, error="No active project")

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotation_key, annotation
        return WorkspaceDatasetWriteResult(ok=False, error="No active project")

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        del media_id, annotation_keys, reason
        return WorkspaceDatasetWriteResult(ok=False, error="No active project")
