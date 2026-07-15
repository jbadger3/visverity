from __future__ import annotations

from typing import Any

from visverity.dataset.workspace_data_protocols import WorkspaceWriteResult


class EmptyWorkspaceDataWriter:
    """Safe no-project writer that rejects all write attempts."""

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[dict[str, Any]],
        reason: str,
    ) -> WorkspaceWriteResult:
        del media_id, annotations, reason
        return WorkspaceWriteResult(ok=False, error="No active project")

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        patch: dict[str, Any],
    ) -> WorkspaceWriteResult:
        del media_id, annotation_key, patch
        return WorkspaceWriteResult(ok=False, error="No active project")

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceWriteResult:
        del media_id, annotation_keys, reason
        return WorkspaceWriteResult(ok=False, error="No active project")