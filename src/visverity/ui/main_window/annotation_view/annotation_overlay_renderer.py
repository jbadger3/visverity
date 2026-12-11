from __future__ import annotations

from visverity.services.settings import settings_defaults as defaults
from visverity.app_support import performance_trace as perf

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
from math import ceil, isfinite
from threading import Event
from time import perf_counter_ns
from typing import Any
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsScene

from visverity.ui.main_window.annotation_view.label_primitives import (
    BBoxQGraphicItem,
    MaskQGraphicItem,
    PolygonQGraphicItem,
)
from visverity.ui.main_window.annotation_view.label_primitives.item_utils import (
    create_label_badge,
)
from visverity.services.runtime_jobs import BaseWorker, RuntimeJobsService
from visverity.annotation.types import (
    BBox,
    BBoxAnnotation,
    KeypointsAnnotation,
    MaskAnnotation,
    Point,
    Polygon,
    PolygonAnnotation,
)
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)

_logger = logging.getLogger(__name__)
_MASK_RASTER_BATCH_SIZE = 8


class MaskRasterBridge(QObject):
    raster_ready = Signal(str, int)


def build_mask_rgba(
    mask_array: np.ndarray,
    rgba_color: tuple[int, int, int, int],
    *,
    show_border: bool = defaults.SHOW_MASK_BORDERS,
    border_width: float = defaults.MASK_BORDER_WIDTH,
) -> np.ndarray:
    mask_2d = mask_array
    if mask_2d.ndim == 3:
        mask_2d = mask_2d[:, :, 0]
    if mask_2d.ndim != 2:
        return np.zeros((1, 1, 4), dtype=np.uint8)

    height, width = mask_2d.shape
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    foreground = mask_2d.astype(bool)
    rgba[foreground] = [
        int(rgba_color[0]),
        int(rgba_color[1]),
        int(rgba_color[2]),
        int(rgba_color[3]),
    ]
    if show_border:
        if not isfinite(border_width) or border_width < 0:
            raise ValueError("Mask border width must be finite and nonnegative")
        remaining = foreground
        for layer in range(ceil(border_width)):
            if not np.any(remaining):
                break
            padded = np.pad(remaining, 1, mode="constant", constant_values=False)
            interior = remaining.copy()
            for row in range(3):
                for column in range(3):
                    if row != 1 or column != 1:
                        interior &= padded[row : row + height, column : column + width]
            coverage = min(1.0, border_width - layer)
            alpha = round(int(rgba_color[3]) + (255 - int(rgba_color[3])) * coverage)
            rgba[remaining & ~interior, 3] = alpha
            remaining = interior
    return rgba


@dataclass(slots=True)
class _MaskRasterTask:
    key: str
    generation: int
    mask: np.ndarray
    color: tuple[int, int, int, int]
    request_id: int | None
    annotation_load_id: int | None
    cancelled: Event = field(default_factory=Event)


class _MaskRasterBatchWorker(BaseWorker):
    def __init__(
        self,
        tasks: list[_MaskRasterTask],
        *,
        show_border: bool,
        border_width: float,
        batch_id: str | None,
        submitted_ns: int,
        request_id: int | None,
        annotation_load_id: int | None,
    ) -> None:
        super().__init__()
        self._tasks = tasks
        self._show_border = show_border
        self._border_width = border_width
        self._batch_id = batch_id
        self._submitted_ns = submitted_ns
        self._request_id = request_id
        self._annotation_load_id = annotation_load_id

    def run(self) -> None:
        try:
            results: list[tuple[str, int, np.ndarray]] = []
            failures: list[tuple[str, int, str]] = []
            with (
                perf.annotation_load_context(self._annotation_load_id),
                perf.request_context(self._request_id),
                perf.span(
                    "render.mask_batch_raster",
                    batch_id=self._batch_id,
                    mask_count=len(self._tasks),
                    queue_ms=(perf_counter_ns() - self._submitted_ns) / 1_000_000
                    if self._submitted_ns
                    else 0,
                ),
            ):
                for task in self._tasks:
                    self.check_interruption_points()
                    if task.cancelled.is_set():
                        continue
                    try:
                        rgba = build_mask_rgba(
                            task.mask,
                            task.color,
                            show_border=self._show_border,
                            border_width=self._border_width,
                        )
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        _logger.exception(
                            "Mask raster failed",
                            extra={"fields": {"batch_id": self._batch_id}},
                        )
                        failures.append((task.key, task.generation, str(exc)))
                        continue
                    self.check_interruption_points()
                    if not task.cancelled.is_set():
                        results.append((task.key, task.generation, rgba))
            self.finished.emit({"rasters": results, "failures": failures})
        except InterruptedError:
            self.finished.emit({"rasters": [], "failures": []})
        except Exception as exc:
            _logger.exception("Mask raster batch failed")
            self.failed.emit(str(exc))


class AnnotationOverlayRenderer:
    def __init__(
        self,
        scene: QGraphicsScene,
        mask_raster_bridge: MaskRasterBridge,
        runtime_jobs: RuntimeJobsService | None = None,
    ) -> None:
        self._scene = scene
        self._mask_raster_bridge = mask_raster_bridge
        self._runtime_jobs = runtime_jobs or RuntimeJobsService()
        self._show_mask_borders = defaults.SHOW_MASK_BORDERS
        self._mask_border_width = defaults.MASK_BORDER_WIDTH

        self._overlay_items: list[Any] = []
        self._bbox_overlay_items: dict[str, BBoxQGraphicItem] = {}
        self._bbox_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._polygon_overlay_items: dict[str, list[Any]] = {}
        self._polygon_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_items: dict[str, dict[str, Any]] = {}
        self._mask_overlay_arrays: dict[str, np.ndarray] = {}
        self._mask_overlay_origins: dict[str, tuple[float, float]] = {}
        self._mask_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_generation: dict[str, int] = {}
        self._next_mask_generation = 0
        self._mask_overlay_job_ids: dict[str, str] = {}
        self._mask_raster_tasks: dict[str, _MaskRasterTask] = {}
        self._mask_batch_members: dict[str, set[str]] = {}
        self._pending_mask_rasters: dict[tuple[str, int], np.ndarray] = {}
        self._point_overlay_items: dict[str, list[Any]] = {}
        self._point_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._sam_prompt_overlay_items: dict[str, list[Any]] = {}
        self._sam_prompt_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._selected_mask_annotation_key: str | None = None

    def set_show_mask_borders(self, show: bool) -> None:
        self._show_mask_borders = bool(show)

    def set_mask_border_width(self, width: float) -> None:
        self._mask_border_width = float(width)

    @property
    def selected_mask_annotation_key(self) -> str | None:
        return self._selected_mask_annotation_key

    def mask_overlay_array(self, annotation_key: str) -> np.ndarray | None:
        value = self._mask_overlay_arrays.get(annotation_key)
        if isinstance(value, np.ndarray):
            return value
        return None

    def mask_overlay_origin(self, annotation_key: str) -> tuple[float, float] | None:
        value = self._mask_overlay_origins.get(annotation_key)
        if isinstance(value, tuple) and len(value) == 2:
            return (float(value[0]), float(value[1]))
        return None

    def rebind_scene(self, scene: QGraphicsScene) -> None:
        self._scene = scene
        self.reset_state()

    def reset_state(self) -> None:
        for key in list(self._mask_overlay_job_ids):
            self._cancel_mask_raster(key)
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_origins.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._mask_overlay_job_ids.clear()
        self._mask_raster_tasks.clear()
        self._mask_batch_members.clear()
        self._pending_mask_rasters.clear()
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._sam_prompt_overlay_items.clear()
        self._sam_prompt_overlay_state.clear()
        self._selected_mask_annotation_key = None

    def clear_overlays(self) -> None:
        for item in self._overlay_items:
            self._remove_scene_item(item)
        self.reset_state()

    def _remove_scene_item(self, item: Any) -> None:
        try:
            owner_scene = item.scene() if hasattr(item, "scene") else None
            if owner_scene is not None:
                owner_scene.removeItem(item)
            else:
                self._scene.removeItem(item)
        except RuntimeError:
            pass

    def _remove_scene_items(self, items: list[Any]) -> None:
        for item in items:
            self._remove_scene_item(item)

    def _track_overlay_item(self, item: Any) -> None:
        self._overlay_items.append(item)

    def _untrack_overlay_item(self, item: Any) -> None:
        while item in self._overlay_items:
            self._overlay_items.remove(item)

    def _cancel_mask_raster(self, key: str) -> None:
        task = self._mask_raster_tasks.pop(key, None)
        if task is not None:
            task.cancelled.set()
        job_id = self._mask_overlay_job_ids.pop(key, None)
        if job_id is None:
            return
        members = self._mask_batch_members.get(job_id)
        if members is not None:
            members.discard(key)
            if members:
                return
            self._mask_batch_members.pop(job_id, None)
        self._runtime_jobs.cancel_job(job_id)

    def _deliver_mask_raster(
        self,
        key: str,
        generation: int,
        rgba: np.ndarray,
    ) -> None:
        if self._mask_overlay_generation.get(key) != generation:
            return
        self._pending_mask_rasters[(key, generation)] = rgba
        self._mask_raster_bridge.raster_ready.emit(key, generation)

    def _submit_mask_batch(self, tasks: list[_MaskRasterTask]) -> None:
        batch_id = uuid4().hex if perf.enabled() else None
        submitted_ns = perf_counter_ns() if batch_id is not None else 0
        request_id = next(
            (task.request_id for task in tasks if task.request_id is not None), None
        )
        annotation_load_id = next(
            (
                task.annotation_load_id
                for task in tasks
                if task.annotation_load_id is not None
            ),
            None,
        )
        worker = _MaskRasterBatchWorker(
            tasks,
            show_border=self._show_mask_borders,
            border_width=self._mask_border_width,
            batch_id=batch_id,
            submitted_ns=submitted_ns,
            request_id=request_id,
            annotation_load_id=annotation_load_id,
        )
        tasks_by_key = {task.key: task for task in tasks}

        def _release_batch() -> None:
            self._mask_batch_members.pop(job_id, None)
            for task in tasks:
                if self._mask_overlay_job_ids.get(task.key) == job_id:
                    self._mask_overlay_job_ids.pop(task.key, None)
                if self._mask_raster_tasks.get(task.key) is task:
                    self._mask_raster_tasks.pop(task.key, None)

        def _finished(payload: dict[str, Any]) -> None:
            _release_batch()
            results = payload.get("rasters")
            failures = payload.get("failures")
            if not isinstance(results, list) or not isinstance(failures, list):
                _logger.error("Mask raster batch returned an invalid result")
                for task in tasks:
                    if self._mask_overlay_generation.get(task.key) == task.generation:
                        self._mask_overlay_state.pop(task.key, None)
                return
            for key, generation, _message in failures:
                if self._mask_overlay_generation.get(key) == generation:
                    self._mask_overlay_state.pop(key, None)
            perf.event(
                "render.mask_batch_ready",
                batch_id=batch_id,
                request_id=request_id,
                annotation_load_id=annotation_load_id,
                result_count=len(results),
                failure_count=len(failures),
            )
            for key, generation, rgba in results:
                self._deliver_mask_raster(key, generation, rgba)

        def _failed(message: str) -> None:
            _release_batch()
            _logger.error("Mask raster batch failed: %s", message)
            for task in tasks:
                if self._mask_overlay_generation.get(task.key) == task.generation:
                    self._mask_overlay_state.pop(task.key, None)

        perf.event(
            "render.mask_batch_submitted",
            batch_id=batch_id,
            request_id=request_id,
            annotation_load_id=annotation_load_id,
            mask_count=len(tasks),
            preview_count=sum(task.key.startswith("sam_preview:") for task in tasks),
        )
        job_id = self._runtime_jobs.submit_worker(
            worker=worker,
            category="mask_raster",
            on_finished=_finished,
            on_failed=_failed,
        )
        self._mask_batch_members[job_id] = set(tasks_by_key)
        for task in tasks:
            self._mask_overlay_job_ids[task.key] = job_id
            self._mask_raster_tasks[task.key] = task

    def on_mask_raster_ready(self, annotation_key: str, generation: int) -> None:
        rgba = self._pending_mask_rasters.pop((annotation_key, generation), None)
        current_generation = self._mask_overlay_generation.get(annotation_key)
        if current_generation != generation:
            return
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        if bool(mask_entry.get("suppress_async_overwrite", False)):
            return
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return

        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)

        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is None:
            pixmap_item = self._scene.addPixmap(pixmap)
            mask_entry["pixmap_item"] = pixmap_item
            self._overlay_items.append(pixmap_item)
        else:
            pixmap_item.setPixmap(pixmap)
        origin = mask_entry.get("origin")
        if isinstance(origin, tuple) and len(origin) == 2:
            pixmap_item.setPos(float(origin[0]), float(origin[1]))

    def set_bbox_overlays(
        self,
        overlays: list[
            tuple[BBoxAnnotation | None, BBox | None, AnnotationItemPresentation]
        ],
        *,
        is_select_mode: bool,
        on_overlay_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_bbox_geometry_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]],
            None,
        ]
        | None,
        id_font_size: int = 9,
        border_width: float = defaults.BBOX_BORDER_WIDTH,
        geometry_editable: bool = True,
    ) -> None:
        scene_bounds = self._scene.sceneRect()

        seen_keys: set[str] = set()
        for index, (annotation, bbox, presentation) in enumerate(overlays):
            if bbox is None and annotation is not None:
                bbox = annotation.bbox
            if bbox is None:
                continue
            x, y, w, h = bbox
            label = presentation.label
            color = presentation.color
            if color is None:
                continue
            anno_id = presentation.anno_id
            is_selected = presentation.selected
            line_style = presentation.line_style
            if w <= 0 or h <= 0:
                continue

            key = presentation.annotation_key or f"bbox:{index}"
            seen_keys.add(key)
            line_style_state = (
                line_style.value
                if isinstance(line_style, Qt.PenStyle)
                else str(line_style)
            )
            state = (
                float(x),
                float(y),
                float(w),
                float(h),
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
                line_style_state,
                float(border_width),
                bool(geometry_editable),
            )
            if self._bbox_overlay_state.get(key) == state:
                continue

            previous = self._bbox_overlay_items.pop(key, None)
            if previous is not None:
                self._remove_scene_item(previous)
                self._untrack_overlay_item(previous)

            rect_item = BBoxQGraphicItem(
                annotation=annotation,
                annotation_key=key,
                bbox=bbox,
                color=color,
                label=label,
                anno_id=anno_id,
                id_font_size=id_font_size,
                selected=is_selected,
                interactive=is_select_mode,
                editable=geometry_editable,
                line_style=line_style,
                border_width=border_width,
                scene_bounds=scene_bounds,
                on_selected=on_overlay_selected,
                on_changed=on_bbox_geometry_changed,
            )
            self._scene.addItem(rect_item)
            self._track_overlay_item(rect_item)
            self._bbox_overlay_items[key] = rect_item
            self._bbox_overlay_state[key] = state

        stale_keys = [
            key for key in self._bbox_overlay_items.keys() if key not in seen_keys
        ]
        for key in stale_keys:
            item = self._bbox_overlay_items.pop(key, None)
            if item is not None:
                self._remove_scene_item(item)
                self._untrack_overlay_item(item)
            self._bbox_overlay_state.pop(key, None)

    @perf.timed("render.segmentation_overlays")
    def set_segmentation_overlays(
        self,
        polygon_overlays: list[
            tuple[
                PolygonAnnotation | None,
                tuple[Polygon, ...] | None,
                AnnotationItemPresentation,
            ]
        ],
        mask_overlays: list[
            tuple[
                MaskAnnotation | None,
                np.ndarray,
                Point | None,
                Point | None,
                Point,
                AnnotationItemPresentation,
            ]
        ],
        *,
        is_select_mode: bool,
        on_overlay_selected: Callable[[str | None, Qt.KeyboardModifier], None] | None,
        on_polygon_geometry_changed: Callable[
            [str, list[list[tuple[float, float]]], list[list[tuple[float, float]]]],
            None,
        ]
        | None,
        id_font_size: int = 9,
        geometry_editable: bool = True,
    ) -> None:
        self._selected_mask_annotation_key = None
        seen_polygon_keys: set[str] = set()
        for index, (annotation, geometry, presentation) in enumerate(polygon_overlays):
            polygons = (
                [list(polygon) for polygon in annotation.segmentation]
                if annotation is not None
                else [list(polygon) for polygon in geometry or ()]
            )
            anchor = None
            label = presentation.label
            color = presentation.color
            if color is None:
                continue
            anno_id = presentation.anno_id
            is_selected = presentation.selected
            key = presentation.annotation_key or f"polygon:{index}"
            seen_polygon_keys.add(key)
            state = (
                tuple(tuple(tuple(point) for point in polygon) for polygon in polygons),
                anchor,
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
                bool(geometry_editable),
            )
            if self._polygon_overlay_state.get(key) == state:
                continue

            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(4 if is_selected else 2)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            pen.setCapStyle(Qt.PenCapStyle.SquareCap)

            fill_color = QColor(color)
            fill_color.setAlpha(
                max(
                    20,
                    (color.alpha() * 5 // 6)
                    if is_selected
                    else (color.alpha() * 2 // 3),
                )
            )

            created_items: list[Any] = []

            for polygon in polygons:
                qpolygon = QPolygonF([QPointF(x, y) for x, y in polygon])

                polygon_index = len(created_items)

                def _on_polygon_item_changed(
                    before: list[tuple[float, float]],
                    after: list[tuple[float, float]],
                    *,
                    annotation_key: str = key,
                    target_index: int = polygon_index,
                    original_polygons: list[list[tuple[float, float]]] = polygons,
                ) -> None:
                    if on_polygon_geometry_changed is None:
                        return
                    if target_index < 0 or target_index >= len(original_polygons):
                        return
                    before_all = [list(points) for points in original_polygons]
                    after_all = [list(points) for points in original_polygons]
                    before_all[target_index] = list(before)
                    after_all[target_index] = list(after)
                    on_polygon_geometry_changed(annotation_key, before_all, after_all)

                polygon_item = PolygonQGraphicItem(
                    annotation=annotation,
                    annotation_key=key,
                    interactive=is_select_mode,
                    editable=geometry_editable,
                    on_selected=on_overlay_selected,
                    on_changed=_on_polygon_item_changed,
                    scene_bounds=self._scene.sceneRect(),
                )
                polygon_item.setPolygon(qpolygon)
                polygon_item.setPen(pen)
                polygon_item.setBrush(QBrush(fill_color))
                self._scene.addItem(polygon_item)
                if is_selected and is_select_mode:
                    polygon_item.setSelected(True)
                self._track_overlay_item(polygon_item)
                created_items.append(polygon_item)

            label_items = self._create_overlay_labels(
                anchor,
                label,
                color,
                anno_id,
                id_font_size,
                annotation_key=key,
            )
            for item in label_items:
                if item is not None:
                    self._track_overlay_item(item)
                    created_items.append(item)

            self._polygon_overlay_items[key] = created_items
            self._polygon_overlay_state[key] = state

        stale_polygon_keys = [
            key
            for key in self._polygon_overlay_items.keys()
            if key not in seen_polygon_keys
        ]
        for key in stale_polygon_keys:
            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._polygon_overlay_state.pop(key, None)

        seen_mask_keys: set[str] = set()
        raster_tasks: dict[str, _MaskRasterTask] = {}
        tracing = perf.enabled()
        mask_setup_ns = 0
        mask_labels_ns = 0
        cache_hits = 0
        cache_misses = 0
        mask_pixels = 0
        label_count = 0
        id_label_count = 0
        for index, (
            annotation,
            mask_array,
            anchor,
            id_anchor,
            mask_origin,
            presentation,
        ) in enumerate(mask_overlays):
            label = presentation.label
            color = presentation.color
            if color is None:
                continue
            anno_id = presentation.anno_id
            is_selected = presentation.selected
            annotation_key = presentation.annotation_key

            if mask_array.ndim == 3:
                mask_array = mask_array[:, :, 0]
            if mask_array.ndim != 2:
                continue

            mask_start_ns = perf_counter_ns() if tracing else 0
            key = (
                annotation_key
                if isinstance(annotation_key, str) and annotation_key
                else f"mask:{index}"
            )
            seen_mask_keys.add(key)
            cropped_mask = np.array(mask_array, dtype=np.uint8, copy=True)
            if tracing:
                mask_pixels += cropped_mask.size
            self._mask_overlay_arrays[key] = cropped_mask
            origin = (
                mask_origin
                if isinstance(mask_origin, tuple) and len(mask_origin) == 2
                else (0.0, 0.0)
            )
            self._mask_overlay_origins[key] = (float(origin[0]), float(origin[1]))
            if bool(is_selected):
                self._selected_mask_annotation_key = key
            fill_color = QColor(color)
            fill_color.setAlpha(
                max(
                    20,
                    (color.alpha() * 5 // 6)
                    if is_selected
                    else (color.alpha() * 2 // 3),
                )
            )

            mask_signature = (
                int(cropped_mask.shape[0]),
                int(cropped_mask.shape[1]),
                int(np.count_nonzero(cropped_mask)),
                int(np.sum(cropped_mask, dtype=np.uint64)),
            )
            state = (
                mask_signature,
                self._mask_overlay_origins[key],
                anchor,
                id_anchor,
                label,
                fill_color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
                self._show_mask_borders,
                self._mask_border_width,
            )

            mask_entry = self._mask_overlay_items.get(key)
            new_mask_entry = mask_entry is None
            if mask_entry is None:
                pixmap_item = MaskQGraphicItem(
                    annotation=annotation,
                    annotation_key=key,
                    interactive=is_select_mode,
                    on_selected=on_overlay_selected,
                )
                self._scene.addItem(pixmap_item)
                mask_entry = {
                    "pixmap_item": pixmap_item,
                    "label_item": None,
                    "id_item": None,
                    "origin": (0.0, 0.0),
                    "fill_rgba": int(fill_color.rgba()),
                    "suppress_async_overwrite": False,
                }
                self._track_overlay_item(mask_entry["pixmap_item"])
                self._mask_overlay_items[key] = mask_entry
            mask_entry["origin"] = self._mask_overlay_origins[key]
            mask_entry["fill_rgba"] = int(fill_color.rgba())
            mask_entry["suppress_async_overwrite"] = False

            pixmap_item = mask_entry.get("pixmap_item")
            if isinstance(pixmap_item, MaskQGraphicItem):
                pixmap_item.set_interactive(is_select_mode)
                if is_select_mode:
                    pixmap_item.setSelected(bool(is_selected))

            mask_changed = self._mask_overlay_state.get(key) != state
            if mask_changed:
                if tracing:
                    cache_misses += 1
                rgba_color = (
                    fill_color.red(),
                    fill_color.green(),
                    fill_color.blue(),
                    fill_color.alpha(),
                )
                self._next_mask_generation += 1
                generation = self._next_mask_generation
                trace_request_id = (
                    perf.current_request_id()
                    if key.startswith("sam_preview:")
                    else None
                )
                trace_annotation_load_id = perf.current_annotation_load_id()
                self._mask_overlay_generation[key] = generation
                self._cancel_mask_raster(key)
                previous_task = raster_tasks.pop(key, None)
                if previous_task is not None:
                    previous_task.cancelled.set()
                raster_tasks[key] = _MaskRasterTask(
                    key=key,
                    generation=generation,
                    mask=np.array(cropped_mask, copy=True),
                    color=rgba_color,
                    request_id=trace_request_id,
                    annotation_load_id=trace_annotation_load_id,
                )
                self._mask_overlay_state[key] = state
            else:
                if tracing:
                    cache_hits += 1

            label_start_ns = perf_counter_ns() if tracing else 0
            if tracing:
                mask_setup_ns += label_start_ns - mask_start_ns
            if new_mask_entry or mask_changed:
                for label_item_key in ("label_item", "id_item"):
                    previous_item = mask_entry.get(label_item_key)
                    if previous_item is not None:
                        self._remove_scene_item(previous_item)
                        self._untrack_overlay_item(previous_item)
                    mask_entry[label_item_key] = None

                label_item, id_item = self._create_overlay_labels(
                    anchor,
                    label,
                    color,
                    anno_id,
                    id_font_size,
                    id_anchor=id_anchor,
                    annotation_key=key,
                )
                if label_item is not None:
                    self._track_overlay_item(label_item)
                if id_item is not None:
                    self._track_overlay_item(id_item)
                mask_entry["label_item"] = label_item
                mask_entry["id_item"] = id_item
                if tracing:
                    label_count += label_item is not None
                    id_label_count += id_item is not None
            if tracing:
                mask_labels_ns += perf_counter_ns() - label_start_ns

        cleanup_start_ns = perf_counter_ns() if tracing else 0
        stale_mask_keys = [
            key for key in self._mask_overlay_items.keys() if key not in seen_mask_keys
        ]
        for key in stale_mask_keys:
            mask_entry = self._mask_overlay_items.pop(key, None)
            if mask_entry is None:
                continue
            for item_key in ("pixmap_item", "label_item", "id_item"):
                item = mask_entry.get(item_key)
                if item is not None:
                    self._remove_scene_item(item)
                    self._untrack_overlay_item(item)
            self._mask_overlay_state.pop(key, None)
            self._mask_overlay_generation.pop(key, None)
            self._cancel_mask_raster(key)
            self._mask_overlay_arrays.pop(key, None)
            self._mask_overlay_origins.pop(key, None)
            stale_pending = [
                pending_key
                for pending_key in self._pending_mask_rasters.keys()
                if pending_key[0] == key
            ]
            for pending_key in stale_pending:
                self._pending_mask_rasters.pop(pending_key, None)

        cleanup_ns = perf_counter_ns() - cleanup_start_ns if tracing else 0
        batch_start_ns = perf_counter_ns() if tracing else 0
        pending_rasters = list(raster_tasks.values())
        for start in range(0, len(pending_rasters), _MASK_RASTER_BATCH_SIZE):
            self._submit_mask_batch(
                pending_rasters[start : start + _MASK_RASTER_BATCH_SIZE]
            )
        if tracing and (mask_overlays or stale_mask_keys):
            batch_ns = perf_counter_ns() - batch_start_ns
            perf.event(
                "render.mask_overlay_breakdown",
                mask_count=cache_hits + cache_misses,
                cache_hits=cache_hits,
                cache_misses=cache_misses,
                mask_pixels=mask_pixels,
                label_count=label_count,
                id_label_count=id_label_count,
                stale_mask_count=len(stale_mask_keys),
                batch_count=(len(pending_rasters) + _MASK_RASTER_BATCH_SIZE - 1)
                // _MASK_RASTER_BATCH_SIZE,
                mask_setup_ms=mask_setup_ns / 1_000_000,
                mask_labels_ms=mask_labels_ns / 1_000_000,
                stale_cleanup_ms=cleanup_ns / 1_000_000,
                batch_submit_ms=batch_ns / 1_000_000,
            )

    def set_point_overlays(
        self,
        points: list[
            tuple[KeypointsAnnotation | None, Point, AnnotationItemPresentation]
        ],
        id_font_size: int = 9,
    ) -> None:
        seen_point_keys: set[str] = set()
        for index, (_annotation, point, presentation) in enumerate(points):
            x, y = point
            color = presentation.color
            if color is None:
                continue
            anno_id = presentation.anno_id
            key = presentation.annotation_key or f"point:{index}"
            seen_point_keys.add(key)
            state = (
                float(x),
                float(y),
                color.rgba(),
                anno_id,
                int(id_font_size),
            )
            if self._point_overlay_state.get(key) == state:
                continue

            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(2)
            r = 5.0
            h_item = self._scene.addLine(x - r, y, x + r, y, pen)
            v_item = self._scene.addLine(x, y - r, x, y + r, pen)
            created_items: list[Any] = [h_item, v_item]
            self._track_overlay_item(h_item)
            self._track_overlay_item(v_item)

            if anno_id:
                id_font = QFont()
                id_font.setPointSize(max(1, int(id_font_size)))
                id_item = self._scene.addSimpleText(anno_id)
                id_item.setFont(id_font)
                id_item.setBrush(QColor("black"))
                id_item.setPos(x + r + 3.0, y - id_item.boundingRect().height() / 2.0)
                self._track_overlay_item(id_item)
                created_items.append(id_item)

            self._point_overlay_items[key] = created_items
            self._point_overlay_state[key] = state

        stale_point_keys = [
            key
            for key in self._point_overlay_items.keys()
            if key not in seen_point_keys
        ]
        for key in stale_point_keys:
            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._point_overlay_state.pop(key, None)

    def set_sam_prompt_overlays(
        self,
        prompts: list[tuple[float, float, str]],
    ) -> None:
        seen_prompt_keys: set[str] = set()
        for index, prompt in enumerate(prompts):
            if len(prompt) != 3:
                continue
            x, y, label = prompt
            key = f"sam_prompt:{index}"
            seen_prompt_keys.add(key)
            state = (float(x), float(y), str(label))
            if self._sam_prompt_overlay_state.get(key) == state:
                continue

            previous_items = self._sam_prompt_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            is_negative = str(label).strip().lower() == "neg"
            fill = QColor(215, 53, 63, 230) if is_negative else QColor(26, 166, 76, 230)
            pen = QPen(QColor(255, 255, 255, 240))
            pen.setWidth(1)
            radius = 3.0
            circle_item = self._scene.addEllipse(
                x - radius,
                y - radius,
                radius * 2.0,
                radius * 2.0,
                pen,
                QBrush(fill),
            )
            self._track_overlay_item(circle_item)

            self._sam_prompt_overlay_items[key] = [circle_item]
            self._sam_prompt_overlay_state[key] = state

        stale_prompt_keys = [
            key
            for key in self._sam_prompt_overlay_items.keys()
            if key not in seen_prompt_keys
        ]
        for key in stale_prompt_keys:
            previous_items = self._sam_prompt_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._sam_prompt_overlay_state.pop(key, None)

    def _set_mask_entry_pixmap(
        self, mask_entry: dict[str, Any], rgba: np.ndarray
    ) -> None:
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return
        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)
        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is not None:
            pixmap_item.setPixmap(pixmap)

    @perf.timed("render.mask_overlay_immediate")
    def render_mask_overlay(
        self,
        annotation_key: str,
        mask_array: np.ndarray,
        origin: tuple[float, float] | None = None,
        *,
        suppress_async_overwrite: bool = False,
    ) -> None:
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        if suppress_async_overwrite:
            mask_entry["suppress_async_overwrite"] = True
        fill_rgba = mask_entry.get("fill_rgba")
        if not isinstance(fill_rgba, int):
            state = self._mask_overlay_state.get(annotation_key)
            if (
                isinstance(state, tuple)
                and len(state) > 6
                and isinstance(state[6], int)
            ):
                fill_rgba = state[6]
            elif (
                isinstance(state, tuple)
                and len(state) > 4
                and isinstance(state[4], int)
            ):
                fill_rgba = state[4]
            else:
                fill_rgba = QColor(0, 255, 0, 120).rgba()
        color = QColor.fromRgba(fill_rgba)
        rgba = build_mask_rgba(
            mask_array,
            (color.red(), color.green(), color.blue(), color.alpha()),
            show_border=self._show_mask_borders,
            border_width=self._mask_border_width,
        )
        self._set_mask_entry_pixmap(mask_entry, rgba)
        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is not None:
            target_origin = (
                origin
                if isinstance(origin, tuple) and len(origin) == 2
                else mask_entry.get("origin")
            )
            if isinstance(target_origin, tuple) and len(target_origin) == 2:
                pixmap_item.setPos(float(target_origin[0]), float(target_origin[1]))

    def _create_overlay_labels(
        self,
        anchor: tuple[float, float] | None,
        label: str,
        color: QColor,
        anno_id: str,
        id_font_size: int,
        id_anchor: tuple[float, float] | None = None,
        annotation_key: str | None = None,
    ) -> tuple[Any | None, Any | None]:
        if anchor is None:
            return (None, None)

        x, y = anchor
        label_item: Any | None = None
        id_item: Any | None = None

        if label:
            label_item = create_label_badge(label, color)
            label_item.setPos(float(x), max(0.0, float(y) - 24.0))
            if isinstance(annotation_key, str) and annotation_key:
                label_item.setData(0, annotation_key)
            self._scene.addItem(label_item)

        if anno_id:
            id_x = float(x)
            id_y = float(y)
            if isinstance(id_anchor, tuple) and len(id_anchor) == 2:
                id_x = float(id_anchor[0])
                id_y = float(id_anchor[1])
            id_font = QFont()
            id_font.setPointSize(max(1, int(id_font_size)))
            id_item = self._scene.addSimpleText(anno_id)
            id_item.setFont(id_font)
            id_item.setBrush(QColor("black"))
            if isinstance(annotation_key, str) and annotation_key:
                id_item.setData(0, annotation_key)
            br = id_item.boundingRect()
            id_item.setPos(id_x - br.width() / 2.0, id_y - br.height() / 2.0)

        return (label_item, id_item)
