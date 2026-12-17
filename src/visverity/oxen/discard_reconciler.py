"""Brings the project index and annotation files in line with a discarded Oxen change."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import polars as pl
from typing import Sequence

from PySide6.QtGui import QImageReader

from visverity.annotation.types import annotation_count_key
from visverity.oxen.oxen_types import DiscardResult
from visverity.services.runtime_jobs import BaseWorker, SignalWorker
from visverity.projects.project import Project, ProjectAccessError
from visverity.projects.project_index import ProjectIndex
from visverity.projects.schema import VALID_STATUSES

_MEDIA_PREFIX = "media/"
_ANNOTATION_PREFIXES = ("annotations/", "annotation/")
_MEDIA_CSV = "metadata/media.csv"


def classify_repo_path(rel_path: str) -> str:
    """Return 'media', 'annotation' or 'other' for a repo-relative path."""
    normalized = rel_path.replace("\\", "/")
    if normalized.startswith(_MEDIA_PREFIX):
        return "media"
    if normalized.startswith(_ANNOTATION_PREFIXES) and normalized.endswith(".jsonl"):
        return "annotation"
    return "other"


def media_rel_path_for_annotation(annotation_rel_path: str) -> str:
    normalized = annotation_rel_path.replace("\\", "/")
    for prefix in _ANNOTATION_PREFIXES:
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :]
            break
    return _MEDIA_PREFIX + normalized[: -len(".jsonl")]


class DiscardReconciler:
    """Updates the SQLite index after OxenManager.discard_changes has changed files on disk."""

    def __init__(self, project: Project) -> None:
        self._project = project
        # rel_path -> (status, run id), or None when the committed value is unusable; loaded once per batch.
        self._committed_states: dict[str, tuple[str, int | None] | None] | None = None

    def reconcile(self, result: DiscardResult) -> bool:
        """Return True when the set of visible media changed and the media list must be reloaded."""
        return self.reconcile_many([result])

    def reconcile_many(self, results: Sequence[DiscardResult]) -> bool:
        """Reconcile a batch over one index connection and one read of the committed metadata CSV."""
        index = self._project.get_index()
        self._committed_states = None
        changed = False
        try:
            for result in results:
                kind = classify_repo_path(result.rel_path)
                if kind == "media":
                    changed = self._reconcile_media(result, index) or changed
                elif kind == "annotation":
                    self._reconcile_annotation(result, index)
        finally:
            self._committed_states = None
            index.close()
        return changed

    def _reconcile_media(self, result: DiscardResult, index: ProjectIndex) -> bool:
        project = self._project
        media_path = project.path / result.rel_path
        existing = index.find_media_including_deleted(result.rel_path)
        if existing is not None and existing.is_linked:
            return False
        if result.letter in ("A", "U"):
            purged = index.purge_media_by_rel_path(result.rel_path)
            # An uncommitted media file's annotation file has no meaning without it.
            project.annotation_path_for_image(media_path).unlink(missing_ok=True)
            return purged

        if result.letter == "M":
            record = index.find_media_by_rel_path(result.rel_path)
            size = QImageReader(str(media_path)).size()
            if record is not None and size.isValid():
                index.update_media_dimensions(
                    record.id, width=size.width(), height=size.height()
                )
            return False

        # D: the file is back on disk, so the row must be visible again.
        record = index.find_media_including_deleted(result.rel_path)
        size = QImageReader(str(media_path)).size()
        width = size.width() if size.isValid() else None
        height = size.height() if size.isValid() else None
        if record is None:
            media_id = index.upsert_media(
                rel_path=result.rel_path, width=width, height=height
            )
        else:
            media_id = record.id
            if record.is_deleted:
                index.undelete_media(media_id)
        self._apply_annotation_state(index, media_id, result.rel_path, restored=True)
        return record is None or record.is_deleted

    def _reconcile_annotation(self, result: DiscardResult, index: ProjectIndex) -> None:
        media_rel_path = media_rel_path_for_annotation(result.rel_path)
        record = index.find_media_by_rel_path(media_rel_path)
        if record is not None and record.is_linked:
            record = None
        prefix = "annotations/linked/"
        if result.rel_path.startswith(prefix):
            import_id, separator, name = result.rel_path[len(prefix) :].partition("/")
            if separator and name.endswith(".jsonl"):
                parts = Path(name).parts
                if (
                    len(parts) >= 3
                    and parts[0] == ".visverity-samples"
                    and parts[1].isdecimal()
                ):
                    linked = index.get_media(int(parts[1]))
                else:
                    linked = index.find_media_by_logical_path(
                        name[: -len(".jsonl")], import_id=import_id
                    )
                if (
                    linked is not None
                    and linked.is_linked
                    and linked.import_id == import_id
                    and self._project.annotation_path_for_media(linked)
                    == self._project.path / result.rel_path
                ):
                    if record is not None and record.id != linked.id:
                        raise ValueError(
                            f"Ambiguous annotation path during discard: {result.rel_path}"
                        )
                    record = linked
                    media_rel_path = linked.rel_path or media_rel_path
        if record is None:
            return
        self._apply_annotation_state(
            index, record.id, media_rel_path, restored=result.letter in ("M", "D")
        )

    def _apply_annotation_state(
        self, index: ProjectIndex, media_id: int, media_rel_path: str, *, restored: bool
    ) -> None:
        record = index.get_media(media_id)
        if record is None:
            raise ValueError(f"Unknown media_id during discard: {media_id}")
        load = self._project.load_annotations(
            self._project.annotation_path_for_media(record)
        )
        if not load.ok:
            raise ValueError(load.error)
        annotations = load.annotations
        class_counts = Counter(map(annotation_count_key, annotations))

        committed = self._committed_media_state(media_rel_path)
        if committed is not None:
            status, run_id = committed
        elif restored and annotations:
            status, run_id = "done", None
        else:
            status, run_id = "unstarted", None

        index.replace_media_class_counts(media_id, class_counts)
        index.set_annotation_state(
            media_id,
            status=status,
            run_id=run_id,
        )

    def _committed_media_state(
        self, media_rel_path: str
    ) -> tuple[str, int | None] | None:
        """Annotation status and run id for a media item as committed in the metadata CSV."""
        if self._committed_states is None:
            self._committed_states = self._load_committed_states()
        return self._committed_states.get(media_rel_path)

    def _load_committed_states(self) -> dict[str, tuple[str, int | None] | None]:
        csv_path = self._project.path / _MEDIA_CSV
        if not csv_path.exists():
            return {}
        frame = pl.read_csv(
            csv_path,
            separator="|",
            has_header=True,
            infer_schema_length=0,
            null_values=["", "NULL", "null", "None"],
        ).select(["rel_path", "annotation_status", "current_run_id"])
        states: dict[str, tuple[str, int | None] | None] = {}
        for rel_path, status, run_id in frame.iter_rows():
            # The first row for a path decides, matching how a filtered lookup behaves.
            states.setdefault(
                rel_path,
                (status, int(run_id) if run_id is not None else None)
                if status in VALID_STATUSES
                else None,
            )
        return states


class _ReconcileWorker(BaseWorker):
    def __init__(self, project, results):
        super().__init__(cancelable=False)
        self._project, self._results = project, results

    def run(self):
        changed = DiscardReconciler(self._project).reconcile_many(self._results)
        self.finished.emit({"media_set_changed": changed})


class DiscardJob(SignalWorker):
    """Keep repository discard and local index reconciliation in one tracked job."""

    def __init__(self, manager, project, items):
        super().__init__(cancelable=False)
        self._manager, self._project, self._items = manager, project, items
        self._results = []
        self._changed_files = False

    def run(self):
        try:
            self._project.require_editable()
        except ProjectAccessError as exc:
            self.failed.emit(str(exc))
            return
        self._manager.request(
            "discard_many",
            {"items": self._items},
            on_finished=self._discarded,
            on_failed=self._fail,
        )

    def _discarded(self, payload):
        self._changed_files = True
        self._results = payload["items"]
        self._manager.request(
            "modified_paths", on_finished=self._metadata_checked, on_failed=self._fail
        )

    def _metadata_checked(self, payload):
        if _MEDIA_CSV in payload["paths"]:
            self._manager.request(
                "discard_changes",
                {"rel_path": _MEDIA_CSV, "letter": "M"},
                on_finished=self._reconcile,
                on_failed=self._fail,
            )
        else:
            self._reconcile({})

    def _reconcile(self, payload):
        self.run_local(
            _ReconcileWorker(self._project, self._results),
            on_finished=self.finished.emit,
            on_failed=self._fail,
        )

    def _fail(self, message):
        prefix = (
            "Files changed, but project reconciliation did not finish.\n"
            if self._changed_files
            else "Discard may have partially changed files.\n"
        )
        self.failed.emit(prefix + message)
