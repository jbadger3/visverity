"""Brings the project index and annotation files in line with a discarded Oxen change."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import polars as pl

from PySide6.QtCore import Signal
from PySide6.QtGui import QImageReader

from visverity.oxen.oxen_types import DiscardResult
from visverity.services.runtime_jobs import BaseWorker, SignalWorker
from visverity.projects.external_mutation import ExternalMutationLease
from visverity.projects.index_archive import sync_directory
from visverity.projects.project import Project, annotation_entry_missing
from visverity.projects.project_index import (
    DISCARD_DELETED_ABSENT,
    DISCARD_DELETED_MEDIA,
    DISCARD_DELETED_MEDIA_ABSENT,
    DISCARD_UNCOMMITTED_MEDIA,
    ProjectIndex,
)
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
        self.annotation_load_failure: tuple[Path, str] | None = None

    def reconcile(self, result: DiscardResult) -> bool:
        """Return True when the set of visible media changed and the media list must be reloaded."""
        return self.reconcile_many([result])

    def reconcile_many(self, results: Sequence[DiscardResult]) -> bool:
        """Reconcile a batch over one index connection and one read of the committed metadata CSV."""
        with self._project.annotation_mutation():
            index = self._project.get_index()
            try:
                self._mark_pending(results, index, validate=False)
                return self._reconcile_many(results, index)
            finally:
                index.close()

    def _mark_pending(
        self,
        results: Sequence[DiscardResult],
        index: ProjectIndex,
        *,
        validate: bool,
        mark: bool = True,
        record_absence: bool = False,
    ) -> None:
        records = {}
        deleted_paths = set()
        deleted_media = set()
        uncommitted_media = set()
        for result in results:
            kind = classify_repo_path(result.rel_path)
            if kind in ("media", "annotation") and result.letter not in (
                "A",
                "U",
                "M",
                "D",
            ):
                raise ValueError(f"Unknown discard status: {result.letter}")
            if kind == "annotation":
                rel_path = media_rel_path_for_annotation(result.rel_path)
            elif kind == "media" and result.letter in ("A", "U", "D"):
                rel_path = result.rel_path.replace("\\", "/")
            else:
                continue
            record = index.find_media_including_deleted(rel_path)
            if record is not None:
                records[record.id] = record
                if kind == "annotation" and result.letter == "D":
                    deleted_paths.add(record.id)
                if kind == "media" and result.letter == "D" and record.is_deleted:
                    deleted_media.add(record.id)
                if kind == "media" and result.letter in ("A", "U"):
                    uncommitted_media.add(record.id)
        # Validate all inputs before creating any marker or changing any file.
        initially_absent = set()
        media_initially_absent = set()
        missing = set()
        if validate or record_absence:
            for record in records.values():
                annotation_path = self._project.annotation_path_for_image(
                    self._project.path / record.rel_path
                )
                if annotation_entry_missing(annotation_path):
                    missing.add(record.id)
                    if record.is_deleted and record.id in deleted_paths:
                        initially_absent.add(record.id)
                else:
                    # In particular, reject broken links and inspection errors.
                    annotation_path.stat()
                if (
                    record.id in deleted_media
                    and record.id in initially_absent
                    and annotation_entry_missing(self._project.path / record.rel_path)
                ):
                    media_initially_absent.add(record.id)
        if validate:
            for record in records.values():
                path = self._project.path / record.rel_path
                load = self._project.load_annotations_for_image(path, for_mutation=True)
                if not load.ok:
                    raise ValueError(load.error)
                if (
                    record.object_count
                    and record.id not in initially_absent
                    and record.id in missing
                ):
                    raise ValueError(
                        f"Missing required annotation JSONL: {load.annotation_path}"
                    )
            for result in results:
                if (
                    classify_repo_path(result.rel_path) == "annotation"
                    and result.letter == "M"
                ):
                    rel_path = media_rel_path_for_annotation(result.rel_path)
                    annotation_path = self._project.annotation_path_for_image(
                        self._project.path / rel_path
                    )
                    try:
                        annotation_path.stat()
                    except FileNotFoundError:
                        raise ValueError(
                            f"Missing required annotation JSONL: {annotation_path}"
                        ) from None
        if mark:
            for media_id in records:
                index.mark_annotation_pending(
                    media_id,
                    restore_sha256=(
                        DISCARD_UNCOMMITTED_MEDIA
                        if media_id in uncommitted_media
                        else DISCARD_DELETED_MEDIA_ABSENT
                        if media_id in media_initially_absent
                        else DISCARD_DELETED_MEDIA
                        if media_id in deleted_media
                        else DISCARD_DELETED_ABSENT
                        if media_id in initially_absent
                        else None
                    ),
                )

    def _reconcile_many(
        self, results: Sequence[DiscardResult], index: ProjectIndex
    ) -> bool:
        self._committed_states = None
        changed = False
        try:
            # File deletion cannot be rolled back, so markers are already durable.
            for result in results:
                if classify_repo_path(result.rel_path) == "media" and result.letter in (
                    "A",
                    "U",
                ):
                    annotation_path = self._project.annotation_path_for_image(
                        self._project.path / result.rel_path
                    )
                    annotation_path.unlink(missing_ok=True)
                    if not annotation_entry_missing(annotation_path.parent):
                        sync_directory(annotation_path.parent)
                elif classify_repo_path(
                    result.rel_path
                ) == "annotation" and result.letter in (
                    "A",
                    "U",
                ):
                    annotation_path = self._project.path / result.rel_path
                    if not annotation_entry_missing(annotation_path.parent):
                        sync_directory(annotation_path.parent)
            with index.transaction():
                for result in results:
                    kind = classify_repo_path(result.rel_path)
                    if kind == "media":
                        changed = self._reconcile_media(result, index) or changed
                    elif kind == "annotation":
                        self._reconcile_annotation(result, index)
        finally:
            self._committed_states = None
        return changed

    def _reconcile_media(self, result: DiscardResult, index: ProjectIndex) -> bool:
        project = self._project
        media_path = project.path / result.rel_path
        if result.letter in ("A", "U"):
            purged = index.purge_media_by_rel_path(result.rel_path)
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
        self._apply_annotation_state(
            index,
            media_id,
            result.rel_path,
            restored=True,
            require_file=record is not None and record.object_count > 0,
        )
        return record is None or record.is_deleted

    def _reconcile_annotation(self, result: DiscardResult, index: ProjectIndex) -> None:
        media_rel_path = media_rel_path_for_annotation(result.rel_path)
        record = index.find_media_including_deleted(media_rel_path)
        if record is None:
            return
        # The index reconciliation API requires active media. Temporarily expose
        # the tombstone only inside the batch transaction, preserving its deletion
        # metadata; rollback leaves both the tombstone and marker untouched.
        if record.is_deleted:
            index.undelete_media(record.id)
        self._apply_annotation_state(
            index,
            record.id,
            media_rel_path,
            restored=result.letter in ("M", "D"),
            require_file=result.letter in ("M", "D"),
        )
        if record.is_deleted:
            index._get_connection().execute(
                "UPDATE media SET is_deleted = 1, deleted_at = ?, "
                "deleted_in_run_id = ?, deleted_commit_hash = ?, deletion_reason = ? "
                "WHERE id = ?",
                (
                    record.deleted_at,
                    record.deleted_in_run_id,
                    record.deleted_commit_hash,
                    record.deletion_reason,
                    record.id,
                ),
            )

    def _apply_annotation_state(
        self,
        index: ProjectIndex,
        media_id: int,
        media_rel_path: str,
        *,
        restored: bool,
        require_file: bool = False,
    ) -> None:
        path = self._project.path / media_rel_path
        annotation_path = self._project.annotation_path_for_image(path)
        if require_file and not annotation_path.is_file():
            error = f"Missing restored annotation JSONL: {annotation_path}"
            self._project.record_annotation_load_failure(path, error)
            self.annotation_load_failure = (path, error)
            raise ValueError(error)
        # A discarded uncommitted file is intentionally absent.
        load = self._project._read_annotations(path, None)
        if not load.ok:
            error = load.error or "Unable to load annotations"
            self._project.record_annotation_load_failure(path, error)
            self.annotation_load_failure = (path, error)
            raise ValueError(error)
        annotations = load.annotations

        committed = self._committed_media_state(media_rel_path)
        if committed is not None:
            status, run_id = committed
        elif restored and annotations:
            status, run_id = "done", None
        else:
            status, run_id = "unstarted", None

        index.reconcile_annotation_counts(media_id, annotations)
        index.set_annotation_state(
            media_id,
            status=status,
            has_annotations=bool(annotations),
            object_count=len(annotations),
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


class _PrepareWorker(BaseWorker):
    def __init__(self, project, items, lease):
        super().__init__(cancelable=False)
        self._project, self._items, self._lease = project, items, lease

    def run(self):
        reconciler = DiscardReconciler(self._project)
        with self._project.annotation_mutation():
            index = self._project.get_index()
            try:
                results = [DiscardResult(path, letter) for path, letter in self._items]
                reconciler._mark_pending(results, index, validate=True, mark=False)
                self._lease.begin()
                try:
                    reconciler._mark_pending(
                        results, index, validate=False, record_absence=True
                    )
                except Exception:
                    self._lease.end()
                    raise
            finally:
                index.close()
        self.finished.emit({})


class _ReconcileWorker(BaseWorker):
    def __init__(self, project, results):
        super().__init__(cancelable=False)
        self._project, self._results = project, results
        self.annotation_load_failure: tuple[Path, str] | None = None

    def run(self):
        reconciler = DiscardReconciler(self._project)
        # The external lease excludes ordinary project access during this phase.
        index = ProjectIndex(self._project.index_path)
        try:
            index.initialize()
            reconciler._mark_pending(self._results, index, validate=False)
            changed = reconciler._reconcile_many(self._results, index)
        except Exception:
            self.annotation_load_failure = reconciler.annotation_load_failure
            raise
        finally:
            index.close()
        self.finished.emit({"media_set_changed": changed})


class DiscardJob(SignalWorker):
    """Keep repository discard and local index reconciliation in one tracked job."""

    annotationLoadFailed = Signal(object)

    def __init__(self, manager, project, items):
        super().__init__(cancelable=False)
        self._manager, self._project, self._items = manager, project, items
        self._results = []
        self._changed_files = False
        self._discard_started = False
        self._lease = ExternalMutationLease(project.path)

    def run(self):
        self.run_local(
            _PrepareWorker(self._project, self._items, self._lease),
            on_finished=self._prepared,
            on_failed=self._fail,
        )

    def _prepared(self, payload):
        try:
            self._discard_started = True
            self._manager.request(
                "discard_many",
                {"items": self._items},
                on_finished=self._discarded,
                on_failed=self._manager_failed,
            )
        except Exception as exc:
            self._manager_failed(str(exc))

    def _discarded(self, payload):
        try:
            self._changed_files = True
            self._results = payload["items"]
            self._manager.request(
                "modified_paths",
                on_finished=self._metadata_checked,
                on_failed=self._manager_failed,
            )
        except Exception as exc:
            self._manager_failed(str(exc))

    def _metadata_checked(self, payload):
        try:
            if _MEDIA_CSV in payload["paths"]:
                self._manager.request(
                    "discard_changes",
                    {"rel_path": _MEDIA_CSV, "letter": "M"},
                    on_finished=self._reconcile,
                    on_failed=self._manager_failed,
                )
            else:
                self._reconcile({})
        except Exception as exc:
            self._manager_failed(str(exc))

    def _reconcile(self, payload):
        worker = _ReconcileWorker(self._project, self._results)
        self.run_local(
            worker,
            on_finished=self._finished,
            on_failed=lambda message: self._reconcile_failed(worker, message),
        )

    def _reconcile_failed(self, worker: _ReconcileWorker, message: str) -> None:
        if worker.annotation_load_failure is not None:
            media_path, error = worker.annotation_load_failure
            self.annotationLoadFailed.emit(
                {
                    "project_path": self._project.path,
                    "media_path": media_path,
                    "error": error,
                }
            )
        self._fail(message)

    def _finished(self, payload):
        self._lease.end()
        self.finished.emit(payload)

    def _manager_failed(self, message):
        self._fail(message)

    def _fail(self, message):
        self._lease.end()
        if self._changed_files:
            prefix = "Files changed, but project reconciliation did not finish.\n"
        elif self._discard_started:
            prefix = "Discard may have partially changed files.\n"
        else:
            prefix = "Discard preparation failed; files were not changed.\n"
        self.failed.emit(prefix + message)
