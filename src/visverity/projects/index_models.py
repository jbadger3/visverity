"""Serializable row models used by the project index."""

from __future__ import annotations

from dataclasses import dataclass, field
import sqlite3
from typing import Any

import orjson


@dataclass(slots=True)
class MediaRecord:
    id: int
    rel_path: str | None
    width: int | None
    height: int | None
    media_type: str
    annotation_status: str = "unstarted"
    current_run_id: int | None = None
    annotator_id: str = "local_user"
    annotation_count: int = 0
    is_deleted: bool = False
    deleted_at: str | None = None
    deleted_in_run_id: int | None = None
    deleted_commit_hash: str | None = None
    deletion_reason: str | None = None
    updated_at: str = ""
    import_id: str | None = None
    logical_path: str | None = None
    is_linked: bool = False

    @property
    def status(self) -> str:
        return self.annotation_status

    @property
    def has_annotations(self) -> bool:
        return self.annotation_count > 0

    @property
    def object_count(self) -> int:
        """Return the annotation count using the legacy attribute name."""
        return self.annotation_count

    def to_dict(self, existing: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(existing or {})
        payload.update(
            {
                "id": self.id,
                "rel_path": self.rel_path,
                "width": self.width,
                "height": self.height,
                "media_type": self.media_type,
                "annotation_status": self.annotation_status,
                "current_run_id": self.current_run_id,
                "annotator_id": self.annotator_id,
                "annotation_count": self.annotation_count,
                "has_annotations": self.annotation_count > 0,
                "is_deleted": self.is_deleted,
                "deleted_at": self.deleted_at,
                "deleted_in_run_id": self.deleted_in_run_id,
                "deleted_commit_hash": self.deleted_commit_hash,
                "deletion_reason": self.deletion_reason,
                "updated_at": self.updated_at,
                "import_id": self.import_id,
                "logical_path": self.logical_path,
                "is_linked": self.is_linked,
            }
        )
        return payload

    @classmethod
    def from_dict(cls, media_id: int | None, payload: dict[str, Any]) -> MediaRecord:
        resolved_id = media_id if media_id is not None else int(payload["id"])
        annotation_count = int(
            payload.get("annotation_count", payload.get("object_count", 0))
        )
        return cls(
            id=resolved_id,
            rel_path=payload.get("rel_path"),
            width=int(payload["width"]) if payload.get("width") is not None else None,
            height=int(payload["height"])
            if payload.get("height") is not None
            else None,
            media_type=str(payload.get("media_type", "image")),
            annotation_status=str(payload.get("annotation_status", "unstarted")),
            current_run_id=int(payload["current_run_id"])
            if payload.get("current_run_id") is not None
            else None,
            annotator_id=str(payload.get("annotator_id", "local_user")),
            annotation_count=annotation_count,
            is_deleted=bool(payload.get("is_deleted", False)),
            deleted_at=str(payload["deleted_at"])
            if payload.get("deleted_at") is not None
            else None,
            deleted_in_run_id=int(payload["deleted_in_run_id"])
            if payload.get("deleted_in_run_id") is not None
            else None,
            deleted_commit_hash=str(payload["deleted_commit_hash"])
            if payload.get("deleted_commit_hash") is not None
            else None,
            deletion_reason=str(payload["deletion_reason"])
            if payload.get("deletion_reason") is not None
            else None,
            updated_at=str(payload.get("updated_at", "")),
            import_id=payload.get("import_id"),
            logical_path=payload.get("logical_path"),
            is_linked=bool(payload.get("is_linked", False)),
        )

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> MediaRecord | None:
        if row is None:
            return None
        return cls(
            int(row[0]),
            row[1],
            int(row[2]) if row[2] is not None else None,
            int(row[3]) if row[3] is not None else None,
            str(row[4]),
            str(row[5]),
            row[6],
            str(row[7]),
            int(row[8]),
            bool(row[9]),
            row[10],
            row[11],
            row[12],
            row[13],
            str(row[14]),
            row[15],
            row[16],
            bool(row[17]),
        )


@dataclass(slots=True)
class UserRecord:
    id: int
    user_id: str
    name: str
    email: str | None
    is_active: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "name": self.name,
            "email": self.email,
            "is_active": self.is_active,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> UserRecord | None:
        if row is None:
            return None
        return cls(int(row[0]), str(row[1]), str(row[2]), row[3], bool(row[4]))


@dataclass(slots=True)
class TagRecord:
    id: int
    name: str
    color: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> TagRecord | None:
        if row is None:
            return None
        return cls(
            int(row[0]), str(row[1]), str(row[2]) if row[2] is not None else None
        )


@dataclass(slots=True)
class MediaTagRecord:
    media_id: int
    tag_id: int

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> MediaTagRecord | None:
        if row is None:
            return None
        return cls(int(row[0]), int(row[1]))


@dataclass(slots=True)
class ClassRecord:
    id: int
    name: str
    color: str | None
    sort_order: int
    is_archived: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, existing: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(self.metadata)
        payload.update(existing or {})
        payload.update(
            {
                "id": self.id,
                "name": self.name,
                "color": self.color,
                "sort_order": self.sort_order,
                "is_archived": self.is_archived,
            }
        )
        return payload

    @classmethod
    def from_dict(cls, class_id: int | None, payload: dict[str, Any]) -> ClassRecord:
        resolved_id = class_id if class_id is not None else int(payload["id"])
        return cls(
            resolved_id,
            str(payload.get("name", f"Class {resolved_id}")),
            str(payload["color"]) if payload.get("color") is not None else None,
            int(payload.get("sort_order", 0)),
            bool(payload.get("is_archived", False)),
            {
                key: value
                for key, value in payload.items()
                if key
                not in {
                    "id",
                    "name",
                    "color",
                    "sort_order",
                    "is_archived",
                }
            },
        )

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> ClassRecord | None:
        if row is None:
            return None
        if len(row) == 4:
            return cls(int(row[0]), str(row[1]), row[2], int(row[3]))
        payload = orjson.loads(row[5]) if row[5] else {}
        payload.update(
            id=int(row[0]),
            name=str(row[1]),
            color=row[2],
            sort_order=int(row[3]),
            is_archived=bool(row[4]),
        )
        return cls.from_dict(None, payload)


@dataclass(slots=True)
class AnnotationRunRecord:
    id: int
    name: str
    status: str
    oxen_commit_hash: str | None
    created_at: str
    completed_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> AnnotationRunRecord | None:
        if row is None:
            return None
        return cls(int(row[0]), str(row[1]), str(row[2]), row[3], str(row[4]), row[5])


@dataclass(slots=True)
class MediaClassCountRecord:
    media_id: int
    class_id: int
    count: int

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> MediaClassCountRecord | None:
        if row is None:
            return None
        return cls(int(row[0]), int(row[1]), int(row[2]))


@dataclass(slots=True)
class DatasetTraceabilityLogRecord:
    id: int
    user_id: str
    prev_oxen_commit_hash: str | None
    oxen_commit_hash: str | None
    timestamp: str
    summary: dict[str, Any] | None
    previous_entry_hash: str | None
    entry_hash: str

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> DatasetTraceabilityLogRecord | None:
        if row is None:
            return None
        return cls(
            int(row[0]),
            str(row[1]),
            row[2] if row[2] is not None else None,
            row[3] if row[3] is not None else None,
            str(row[4]),
            orjson.loads(row[5]) if row[5] is not None else None,
            row[6] if row[6] is not None else None,
            str(row[7]),
        )


@dataclass(slots=True)
class DatasetSplitRecord:
    media_id: int
    split: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> DatasetSplitRecord | None:
        if row is None:
            return None
        return cls(int(row[0]), str(row[1]), str(row[2]))


@dataclass(slots=True)
class DatasetSummaryStatsRecord:
    id: int
    total_media: int
    total_active_media: int
    total_annotations: int
    unstarted_count: int
    in_progress_count: int
    review_count: int
    done_count: int
    skipped_count: int
    last_updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> DatasetSummaryStatsRecord | None:
        if row is None:
            return None
        return cls(
            int(row[0]),
            int(row[1]),
            int(row[2]),
            int(row[3]),
            int(row[4]),
            int(row[5]),
            int(row[6]),
            int(row[7]),
            int(row[8]),
            str(row[9]),
        )
