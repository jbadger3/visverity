from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsScene

from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
    build_mask_rgba,
)
from visverity.annotation.types import BBoxAnnotation, MaskAnnotation, RLEMask
from visverity.ui.main_window.annotation_view.label_primitives.bbox_qgraphicitem import (
    BBoxQGraphicItem,
)
from visverity.ui.main_window.annotation_view.label_primitives.polygon_qgraphicitem import (
    PolygonQGraphicItem,
)
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)


class _FakeRuntimeJobs:
    def __init__(self) -> None:
        self._counter = 0
        self.submitted: list[str] = []
        self.canceled: list[str] = []
        self.workers = []
        self.finished_callbacks = []
        self.failed_callbacks = []

    def submit_worker(
        self, *, worker, category: str, on_finished=None, on_failed=None
    ) -> str:  # noqa: ANN001
        del category
        self.workers.append(worker)
        self.finished_callbacks.append(on_finished)
        self.failed_callbacks.append(on_failed)
        self._counter += 1
        job_id = f"job-{self._counter}"
        self.submitted.append(job_id)
        return job_id

    def cancel_job(self, job_id: str) -> bool:
        self.canceled.append(job_id)
        return True


def _ensure_qapplication() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


_APPLICATION = _ensure_qapplication()


def test_mask_border_is_one_pixel_opaque_and_does_not_change_mask() -> None:
    mask = np.zeros((7, 7), dtype=np.uint8)
    mask[1:6, 1:6] = 1
    original = mask.copy()
    rgba = build_mask_rgba(mask, (12, 34, 56, 80), show_border=True, border_width=1.0)
    expected_alpha = np.zeros((7, 7), dtype=np.uint8)
    expected_alpha[1:6, 1:6] = 255
    expected_alpha[2:5, 2:5] = 80
    np.testing.assert_array_equal(rgba[:, :, 3], expected_alpha)
    np.testing.assert_array_equal(rgba[mask > 0, :3], np.tile([12, 34, 56], (25, 1)))
    np.testing.assert_array_equal(mask, original)


def test_mask_border_handles_crop_edges_and_holes() -> None:
    mask = np.ones((7, 7), dtype=np.uint8)
    mask[3, 3] = 0
    rgba = build_mask_rgba(mask, (255, 0, 0, 80), show_border=True, border_width=1.0)
    assert np.all(rgba[0, :, 3] == 255)
    assert np.all(rgba[-1, :, 3] == 255)
    assert np.all(rgba[:, 0, 3] == 255)
    assert np.all(rgba[:, -1, 3] == 255)
    assert rgba[1, 1, 3] == 80
    expected_hole_alpha = np.full((3, 3), 255, dtype=np.uint8)
    expected_hole_alpha[1, 1] = 0
    np.testing.assert_array_equal(rgba[2:5, 2:5, 3], expected_hole_alpha)


@pytest.mark.parametrize("shape", [(1, 1), (1, 5), (5, 1), (0, 0)])
def test_mask_border_handles_thin_and_empty_masks(shape) -> None:
    mask = np.ones(shape, dtype=np.uint8)
    rgba = build_mask_rgba(mask, (255, 0, 0, 80), show_border=True)
    assert rgba.shape == (*shape, 4)
    assert np.all(rgba[:, :, 3] == 255)


@pytest.mark.parametrize(
    "width,outer,second",
    [(0.5, 168, 80), (1.0, 255, 80), (1.5, 255, 168), (2.0, 255, 255), (4.0, 255, 255)],
)
def test_fractional_mask_border_width_blends_only_inner_edge(
    width, outer, second
) -> None:
    mask = np.ones((9, 9), dtype=np.uint8)
    rgba = build_mask_rgba(mask, (12, 34, 56, 80), show_border=True, border_width=width)
    assert rgba[0, 4, 3] == outer
    assert rgba[1, 4, 3] == second
    assert rgba[4, 4, 3] == 80
    np.testing.assert_array_equal(
        rgba[:, :, :3], np.full((9, 9, 3), [12, 34, 56], dtype=np.uint8)
    )
    assert np.all(mask == 1)


def test_mask_border_width_defaults_to_four_pixels() -> None:
    mask = np.ones((9, 9), dtype=np.uint8)
    rgba = build_mask_rgba(mask, (12, 34, 56, 80), show_border=True)
    assert rgba[0, 4, 3] == 255
    assert np.all(rgba[:4, 4, 3] == 255)
    assert rgba[4, 4, 3] == 80


def test_mask_border_supports_eight_pixel_width() -> None:
    mask = np.ones((17, 17), dtype=np.uint8)
    rgba = build_mask_rgba(mask, (12, 34, 56, 80), show_border=True, border_width=8.0)
    assert np.all(rgba[:8, 8, 3] == 255)
    assert rgba[8, 8, 3] == 80


def test_disabled_mask_border_preserves_original_fill() -> None:
    mask = np.eye(3, dtype=np.uint8)
    rgba = build_mask_rgba(mask, (12, 34, 56, 80), show_border=False)
    assert np.all(rgba[mask > 0, 3] == 80)
    assert np.all(rgba[mask == 0] == 0)


@pytest.mark.parametrize("preview", [False, True])
def test_performance_trace_summarizes_mask_cache_and_raster_batch(
    monkeypatch, caplog, preview
) -> None:
    import logging

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(
        renderer.on_mask_raster_ready, Qt.ConnectionType.QueuedConnection
    )
    key = "sam_preview:0" if preview else "id:1"
    presentation = AnnotationItemPresentation(
        annotation_key=key,
        label="class",
        anno_id="1",
        color=QColor(12, 34, 56, 120),
    )
    annotation = (
        None
        if preview
        else MaskAnnotation(
            id=1, class_id=1, segmentation=RLEMask(size=(5, 5), counts="0i0")
        )
    )
    overlays = [
        (
            annotation,
            np.ones((5, 5), dtype=np.uint8),
            (2.0, 2.0),
            (2.0, 2.0),
            (0.0, 0.0),
            presentation,
        )
    ]
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    from visverity.app_support import performance_trace as perf

    with perf.request_context(42), perf.annotation_load_context(77):
        renderer.set_segmentation_overlays([], overlays, **options)
        renderer.set_segmentation_overlays([], overlays, **options)
    jobs.workers[0].finished.connect(jobs.finished_callbacks[0])
    with perf.annotation_load_context(99):
        jobs.workers[0].run()
        item = renderer._mask_overlay_items[key]["pixmap_item"]
        assert item.pixmap().isNull()
        _APPLICATION.processEvents()
        assert not item.pixmap().isNull()
    with perf.annotation_load_context(77):
        renderer.set_segmentation_overlays([], [], **options)
    entries = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
    ]
    breakdowns = [
        entry for entry in entries if entry["event"] == "render.mask_overlay_breakdown"
    ]
    assert len(breakdowns) == 3
    first, hit, cleanup = breakdowns
    assert (first["mask_count"], first["cache_hits"], first["cache_misses"]) == (
        1,
        0,
        1,
    )
    assert (hit["mask_count"], hit["cache_hits"], hit["cache_misses"]) == (1, 1, 0)
    assert first["batch_count"] == 1
    assert hit["batch_count"] == 0
    assert first["mask_pixels"] == hit["mask_pixels"] == 25
    assert first["label_count"] == first["id_label_count"] == 1
    assert hit["label_count"] == hit["id_label_count"] == 0
    assert cleanup["mask_count"] == 0
    assert cleanup["stale_mask_count"] == 1
    assert all(entry["annotation_load_id"] == 77 for entry in breakdowns)
    for entry in breakdowns:
        for field in (
            "mask_setup_ms",
            "mask_labels_ms",
            "stale_cleanup_ms",
            "batch_submit_ms",
        ):
            assert entry[field] >= 0
    submitted = next(
        entry for entry in entries if entry["event"] == "render.mask_batch_submitted"
    )
    raster = next(
        entry for entry in entries if entry["event"] == "render.mask_batch_raster"
    )
    ready = next(
        entry for entry in entries if entry["event"] == "render.mask_batch_ready"
    )
    assert submitted["batch_id"] == raster["batch_id"] == ready["batch_id"]
    assert submitted["preview_count"] == int(preview)
    assert raster["mask_count"] == ready["result_count"] == 1
    assert ready["failure_count"] == 0
    expected_request_id = 42 if preview else None
    assert all(
        entry.get("request_id") == expected_request_id
        for entry in (submitted, raster, ready)
    )
    assert all(
        record["annotation_load_id"] == 77 for record in (submitted, raster, ready)
    )
    assert raster["queue_ms"] >= 0
    assert not any(
        entry["event"]
        in {
            "render.mask_cache",
            "render.mask_job_submitted",
            "render.mask_job_started",
            "render.mask_job_raster",
            "render.mask_job_ready",
            "render.mask_raster",
            "render.mask_pixmap",
            "render.mask_pixmap_applied",
            "render.mask_dimensions",
        }
        for entry in entries
    )


def test_unchanged_mask_reuses_labels_but_changed_presentation_updates_them() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    mask = np.ones((5, 5), dtype=np.uint8)
    presentation = AnnotationItemPresentation(
        annotation_key="id:1",
        label="class",
        anno_id="1",
        color=QColor(12, 34, 56, 120),
    )
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    overlays = [(None, mask, (10.0, 30.0), (12.0, 32.0), (0.0, 0.0), presentation)]
    renderer.set_segmentation_overlays([], overlays, **options)
    entry = renderer._mask_overlay_items["id:1"]
    label, id_label = entry["label_item"], entry["id_item"]
    assert label is not None and id_label is not None

    renderer.set_segmentation_overlays([], overlays, **options)
    assert entry["label_item"] is label
    assert entry["id_item"] is id_label
    assert len(jobs.submitted) == 1

    changed = AnnotationItemPresentation(
        annotation_key="id:1",
        label="updated",
        anno_id="2",
        color=QColor(12, 34, 56, 120),
    )
    renderer.set_segmentation_overlays(
        [],
        [(None, mask, (20.0, 40.0), (22.0, 42.0), (0.0, 0.0), changed)],
        **options,
    )
    assert entry["label_item"] is not label
    assert entry["id_item"] is not id_label
    assert label.scene() is None and id_label.scene() is None
    assert entry["label_item"].pos().x() == 20.0
    assert entry["id_item"].text() == "2"


def test_overlay_breakdown_does_not_read_clock_when_tracing_disabled(
    monkeypatch, caplog
) -> None:
    from visverity.ui.main_window.annotation_view import (
        annotation_overlay_renderer as module,
    )

    monkeypatch.delenv("VISVERITY_PERFORMANCE_TRACE", raising=False)

    def unexpected_clock() -> int:
        raise AssertionError("disabled tracing must not time mask setup")

    monkeypatch.setattr(module, "perf_counter_ns", unexpected_clock)
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    presentation = AnnotationItemPresentation(
        annotation_key="id:1", color=QColor(12, 34, 56, 120)
    )
    overlays = [
        (None, np.ones((5, 5), dtype=np.uint8), None, None, (0.0, 0.0), presentation)
    ]
    renderer.set_segmentation_overlays(
        [],
        overlays,
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )
    assert len(jobs.submitted) == 1
    assert not any(record.name == "visverity.performance" for record in caplog.records)


@pytest.mark.parametrize("width", [0.5, 1.5, 4.0])
def test_bbox_border_width_is_fractional_and_preserves_selection_emphasis(
    width,
) -> None:
    item = BBoxQGraphicItem(
        annotation=BBoxAnnotation(id=1, class_id=1, bbox=(10.0, 10.0, 20.0, 20.0)),
        annotation_key="id:1",
        color=QColor("red"),
        label="",
        anno_id="",
        id_font_size=9,
        selected=False,
        interactive=True,
        scene_bounds=QRectF(0.0, 0.0, 100.0, 100.0),
        on_selected=None,
        on_changed=None,
        line_style=Qt.PenStyle.DashLine,
        border_width=width,
    )
    assert item.pen().widthF() == width
    item.setSelected(True)
    assert item.pen().widthF() == width * 2.0
    item.setSelected(False)
    assert item.pen().widthF() == width
    assert item.pen().style() == Qt.PenStyle.DashLine
    assert item.current_bbox() == (10.0, 10.0, 20.0, 20.0)


def test_bbox_width_change_invalidates_cached_overlay() -> None:
    scene = QGraphicsScene()
    scene.setSceneRect(0.0, 0.0, 100.0, 100.0)
    renderer = AnnotationOverlayRenderer(
        scene, MaskRasterBridge(), runtime_jobs=_FakeRuntimeJobs()
    )
    overlays = [
        (
            BBoxAnnotation(id=1, class_id=1, bbox=(10.0, 10.0, 20.0, 20.0)),
            (10.0, 10.0, 20.0, 20.0),
            AnnotationItemPresentation(annotation_key="id:1", color=QColor("red")),
        )
    ]
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_bbox_geometry_changed=None
    )
    renderer.set_bbox_overlays(overlays, border_width=0.5, **options)
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 0.5
    renderer.set_bbox_overlays(overlays, border_width=3.5, **options)
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 3.5
    item = renderer._bbox_overlay_items["id:1"]
    renderer.set_bbox_overlays(overlays, border_width=3.5, **options)
    assert renderer._bbox_overlay_items["id:1"] is item


def test_read_only_select_mode_keeps_selection_but_blocks_geometry_edits() -> None:
    scene = QGraphicsScene()
    scene.setSceneRect(0.0, 0.0, 100.0, 100.0)
    renderer = AnnotationOverlayRenderer(
        scene, MaskRasterBridge(), runtime_jobs=_FakeRuntimeJobs()
    )
    bbox_changes: list[object] = []
    polygon_changes: list[object] = []
    bbox_overlays = [
        (
            BBoxAnnotation(id=1, class_id=1, bbox=(10.0, 10.0, 20.0, 20.0)),
            (10.0, 10.0, 20.0, 20.0),
            AnnotationItemPresentation(
                annotation_key="id:1", color=QColor("red"), selected=True
            ),
        )
    ]
    polygon_overlays = [
        (
            None,
            (((50.0, 50.0), (80.0, 50.0), (80.0, 80.0)),),
            AnnotationItemPresentation(
                annotation_key="id:2", color=QColor("blue"), selected=True
            ),
        )
    ]

    def render(editable: bool) -> tuple[BBoxQGraphicItem, PolygonQGraphicItem]:
        renderer.set_bbox_overlays(
            bbox_overlays,
            is_select_mode=True,
            on_overlay_selected=None,
            on_bbox_geometry_changed=lambda *args: bbox_changes.append(args),
            geometry_editable=editable,
        )
        renderer.set_segmentation_overlays(
            polygon_overlays,
            [],
            is_select_mode=True,
            on_overlay_selected=None,
            on_polygon_geometry_changed=lambda *args: polygon_changes.append(args),
            geometry_editable=editable,
        )
        polygon = renderer._polygon_overlay_items["id:2"][0]
        assert isinstance(polygon, PolygonQGraphicItem)
        return renderer._bbox_overlay_items["id:1"], polygon

    bbox, polygon = render(editable=False)
    movable = QGraphicsItem.GraphicsItemFlag.ItemIsMovable
    assert bbox.isSelected() and polygon.isSelected()
    assert not bbox.flags() & movable
    assert not any(handle.isVisible() for handle in bbox._handle_map.values())
    assert not any(handle.isVisible() for handle in polygon._vertex_handles)
    bbox.start_resize("se", QPointF(30.0, 30.0))
    bbox.update_resize(QPointF(60.0, 60.0))
    bbox.finish_resize()
    polygon.start_vertex_drag(0)
    polygon.update_vertex_drag(0, QPointF(10.0, 10.0))
    polygon.finish_vertex_drag()
    assert bbox.current_bbox() == (10.0, 10.0, 20.0, 20.0)
    assert polygon.polygon().at(0) == QPointF(50.0, 50.0)
    assert bbox_changes == [] and polygon_changes == []

    bbox, polygon = render(editable=True)
    assert bbox.flags() & movable
    assert all(handle.isVisible() for handle in bbox._handle_map.values())
    assert all(handle.isVisible() for handle in polygon._vertex_handles)
    bbox.start_resize("se", QPointF(30.0, 30.0))
    bbox.update_resize(QPointF(40.0, 40.0))
    bbox.finish_resize()
    assert bbox_changes == [
        ("id:1", (10.0, 10.0, 20.0, 20.0), (10.0, 10.0, 30.0, 30.0))
    ]


def test_mask_border_option_rebuilds_raster_and_updates_editing_preview() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    renderer.set_show_mask_borders(False)
    renderer.set_mask_border_width(1.0)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    mask = np.ones((5, 5), dtype=np.uint8)
    presentation = AnnotationItemPresentation(
        annotation_key="id:1", color=QColor(12, 34, 56, 120)
    )
    overlays = [
        (
            MaskAnnotation(
                id=1, class_id=1, segmentation=RLEMask(size=(5, 5), counts="")
            ),
            mask,
            None,
            None,
            (3.0, 4.0),
            presentation,
        )
    ]
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].run()
    renderer.set_show_mask_borders(True)
    renderer.set_segmentation_overlays([], overlays, **options)
    assert jobs.canceled == ["job-1"]
    assert len(jobs.workers) == 2
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    item = renderer._mask_overlay_items["id:1"]["pixmap_item"]
    image = item.pixmap().toImage()
    assert image.pixelColor(0, 0).alpha() == 255
    assert image.pixelColor(2, 2).alpha() == 80
    assert (item.x(), item.y()) == (3.0, 4.0)

    jobs.finished_callbacks[0](completed[0])
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 255
    renderer.render_mask_overlay("id:1", mask, suppress_async_overwrite=True)
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 255
    renderer.set_show_mask_borders(False)
    renderer.set_segmentation_overlays([], overlays, **options)
    renderer.render_mask_overlay("id:1", mask)
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 80
    np.testing.assert_array_equal(renderer.mask_overlay_array("id:1"), mask)


def test_mask_border_width_rebuilds_worker_raster_and_live_preview() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(True)
    renderer.set_mask_border_width(1.5)
    mask = np.ones((7, 7), dtype=np.uint8)
    presentation = AnnotationItemPresentation(
        annotation_key="id:1", color=QColor(12, 34, 56, 120)
    )
    overlays = [
        (
            MaskAnnotation(
                id=1, class_id=1, segmentation=RLEMask(size=(7, 7), counts="")
            ),
            mask,
            None,
            None,
            (0.0, 0.0),
            presentation,
        )
    ]
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    jobs.workers[0].finished.connect(jobs.finished_callbacks[0])
    jobs.workers[0].run()
    item = renderer._mask_overlay_items["id:1"]["pixmap_item"]
    assert item.pixmap().toImage().pixelColor(3, 1).alpha() == 168

    renderer.set_mask_border_width(2.0)
    renderer.set_segmentation_overlays([], overlays, **options)
    assert jobs.canceled == []
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert item.pixmap().toImage().pixelColor(3, 1).alpha() == 255
    renderer.render_mask_overlay("id:1", mask, suppress_async_overwrite=True)
    assert item.pixmap().toImage().pixelColor(3, 1).alpha() == 255
    renderer.set_segmentation_overlays([], overlays, **options)
    assert len(jobs.workers) == 2
    assert item.pixmap().toImage().pixelColor(3, 3).alpha() == 80


def test_mask_raster_worker_keeps_an_independent_snapshot() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    mask = np.array([[1, 0], [0, 1]], dtype=np.uint8)
    original = mask.copy()
    presentation = AnnotationItemPresentation(
        annotation_key="sam_preview:0", color=QColor(0, 255, 0, 160)
    )

    renderer.set_segmentation_overlays(
        [],
        [(None, mask, None, None, (0.0, 0.0), presentation)],
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )

    cached = renderer.mask_overlay_array("sam_preview:0")
    assert cached is not None
    mask[:] = 0
    np.testing.assert_array_equal(cached, original)
    cached[:] = 0
    np.testing.assert_array_equal(jobs.workers[0]._tasks[0].mask, original)


def _preview_overlays(count: int):
    return [
        (
            None,
            np.eye(3, dtype=np.uint8),
            None,
            None,
            (float(index * 4), float(index)),
            AnnotationItemPresentation(
                annotation_key=f"sam_preview:{index}",
                color=QColor(0, 255, 0, 240),
                selected=index == 1,
            ),
        )
        for index in range(count)
    ]


def _saved_mask_overlays(count: int):
    return [
        (
            MaskAnnotation(
                id=index + 1,
                class_id=1,
                segmentation=RLEMask(size=(3, 3), counts=""),
            ),
            np.eye(3, dtype=np.uint8),
            None,
            None,
            (float(index * 4), float(index)),
            AnnotationItemPresentation(
                annotation_key=f"mask:{index}", color=QColor(0, 255, 0, 240)
            ),
        )
        for index in range(count)
    ]


def test_saved_and_preview_masks_share_batches_and_keep_independent_snapshots(
    monkeypatch, caplog
) -> None:
    import logging

    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(False)
    saved = _saved_mask_overlays(9)
    preview = _preview_overlays(1)
    overlays = [saved[0], preview[0], *saved[1:]]
    with perf.request_context(42):
        renderer.set_segmentation_overlays(
            [],
            overlays,
            is_select_mode=False,
            on_overlay_selected=None,
            on_polygon_geometry_changed=None,
        )
    assert len(jobs.workers) == 2
    for overlay in overlays:
        overlay[1][:] = 0
        cached = renderer.mask_overlay_array(overlay[5].annotation_key)
        assert cached is not None
        cached[:] = 0
    for worker, callback in zip(jobs.workers, jobs.finished_callbacks, strict=True):
        worker.finished.connect(callback)
        worker.run()

    for index in range(9):
        item = renderer._mask_overlay_items[f"mask:{index}"]["pixmap_item"]
        assert (item.x(), item.y()) == (index * 4, index)
        assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 160
        assert item.pixmap().toImage().pixelColor(0, 1).alpha() == 0
    assert (
        not renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
        .pixmap()
        .isNull()
    )
    batches = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
        and record.fields["event"] == "render.mask_batch_submitted"
    ]
    assert [(entry["mask_count"], entry["preview_count"]) for entry in batches] == [
        (8, 1),
        (2, 0),
    ]
    assert batches[0]["request_id"] == 42


def test_saved_mask_edit_does_not_get_overwritten_by_mixed_batch() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(False)
    overlays = [*_saved_mask_overlays(1), *_preview_overlays(1)]
    renderer.set_segmentation_overlays(
        [],
        overlays,
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].run()
    renderer.render_mask_overlay(
        "mask:0", np.ones((3, 3), dtype=np.uint8), suppress_async_overwrite=True
    )
    jobs.finished_callbacks[0](completed[0])

    saved = renderer._mask_overlay_items["mask:0"]["pixmap_item"]
    preview = renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
    assert saved.pixmap().toImage().pixelColor(0, 1).alpha() == 160
    assert preview.pixmap().toImage().pixelColor(0, 1).alpha() == 0


def test_canceling_saved_mask_does_not_cancel_preview_in_same_batch() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    saved = _saved_mask_overlays(1)
    preview = _preview_overlays(1)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], [*saved, *preview], **options)
    renderer.set_segmentation_overlays([], preview, **options)
    assert jobs.canceled == []
    jobs.workers[0].finished.connect(jobs.finished_callbacks[0])
    jobs.workers[0].run()
    assert (
        not renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
        .pixmap()
        .isNull()
    )


def test_updated_saved_mask_rejects_stale_result_from_mixed_batch() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(False)
    saved = _saved_mask_overlays(1)
    preview = _preview_overlays(1)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], [*saved, *preview], **options)
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].run()
    saved[0][1][:] = 1
    renderer.set_segmentation_overlays([], [*saved, *preview], **options)
    assert jobs.canceled == []
    jobs.finished_callbacks[0](completed[0])

    saved_item = renderer._mask_overlay_items["mask:0"]["pixmap_item"]
    preview_item = renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
    assert saved_item.pixmap().isNull()
    assert not preview_item.pixmap().isNull()
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert saved_item.pixmap().toImage().pixelColor(0, 1).alpha() == 160


def test_preview_batches_preserve_snapshots_pixels_origins_and_trace(
    monkeypatch, caplog
) -> None:
    import logging

    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(False)
    overlays = _preview_overlays(10)

    with perf.request_context(42):
        renderer.set_segmentation_overlays(
            [],
            overlays,
            is_select_mode=True,
            on_overlay_selected=None,
            on_polygon_geometry_changed=None,
        )

    assert len(jobs.workers) == 2
    for index, overlay in enumerate(overlays):
        overlay[1][:] = 0
        cached = renderer.mask_overlay_array(f"sam_preview:{index}")
        assert cached is not None
        cached[:] = 0
    for worker, callback in zip(jobs.workers, jobs.finished_callbacks, strict=True):
        worker.finished.connect(callback)
        worker.run()

    for index in range(10):
        item = renderer._mask_overlay_items[f"sam_preview:{index}"]["pixmap_item"]
        image = item.pixmap().toImage()
        assert item.pos().x() == index * 4
        assert item.pos().y() == index
        assert item.isSelected() == (index == 1)
        assert image.pixelColor(0, 0).green() == 255
        assert image.pixelColor(0, 0).alpha() == (200 if index == 1 else 160)
        assert image.pixelColor(0, 1).alpha() == 0

    entries = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
    ]
    batches = [
        entry for entry in entries if entry["event"] == "render.mask_batch_submitted"
    ]
    assert [entry["mask_count"] for entry in batches] == [8, 2]
    for event in ("render.mask_batch_raster", "render.mask_batch_ready"):
        matching = [entry for entry in entries if entry["event"] == event]
        assert len(matching) == 2
        assert {entry["request_id"] for entry in matching} == {42}
        assert {entry["batch_id"] for entry in matching} == {
            entry["batch_id"] for entry in batches
        }


def test_preview_batch_partial_cancel_and_recreated_key_reject_stale_result() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    renderer.set_show_mask_borders(False)
    overlays = _preview_overlays(2)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].run()

    renderer.set_segmentation_overlays([], overlays[1:], **options)
    assert jobs.canceled == []
    overlays[0][1][:] = 1
    renderer.set_segmentation_overlays([], overlays, **options)
    jobs.finished_callbacks[0](completed[0])

    first = renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
    second = renderer._mask_overlay_items["sam_preview:1"]["pixmap_item"]
    assert first.pixmap().isNull()
    assert not second.pixmap().isNull()
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert first.pixmap().toImage().pixelColor(0, 1).alpha() == 160


def test_preview_batch_skips_canceled_mask_but_renders_remaining_mask() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    overlays = _preview_overlays(2)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    renderer.set_segmentation_overlays([], overlays[1:], **options)
    assert jobs.canceled == []
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].finished.connect(jobs.finished_callbacks[0])
    jobs.workers[0].run()
    assert [key for key, _, _ in completed[0]["rasters"]] == ["sam_preview:1"]
    assert (
        not renderer._mask_overlay_items["sam_preview:1"]["pixmap_item"]
        .pixmap()
        .isNull()
    )


def test_mixed_mask_batches_complete_through_runtime_jobs(
    qtbot, monkeypatch, caplog
) -> None:
    import logging

    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    renderer = AnnotationOverlayRenderer(scene, bridge)
    bridge.raster_ready.connect(
        renderer.on_mask_raster_ready, Qt.ConnectionType.QueuedConnection
    )
    with perf.request_context(42), perf.annotation_load_context(77):
        renderer.set_segmentation_overlays(
            [],
            [*_saved_mask_overlays(4), *_preview_overlays(10)],
            is_select_mode=False,
            on_overlay_selected=None,
            on_polygon_geometry_changed=None,
        )
    qtbot.waitUntil(
        lambda: all(
            not renderer._mask_overlay_items[key]["pixmap_item"].pixmap().isNull()
            for key in [
                *(f"mask:{index}" for index in range(4)),
                *(f"sam_preview:{index}" for index in range(10)),
            ]
        ),
        timeout=5000,
    )
    entries = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
        and record.fields["event"].startswith("render.mask_batch_")
    ]
    for event in (
        "render.mask_batch_submitted",
        "render.mask_batch_raster",
        "render.mask_batch_ready",
    ):
        matching = [entry for entry in entries if entry["event"] == event]
        assert len(matching) == 2
        assert all(entry["annotation_load_id"] == 77 for entry in matching)
        assert all(entry["request_id"] == 42 for entry in matching)
        assert {entry["batch_id"] for entry in matching} == {
            entry["batch_id"]
            for entry in entries
            if entry["event"] == "render.mask_batch_submitted"
        }


def test_preview_batch_reset_rejects_queued_results_and_cancels_once() -> None:
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    overlays = _preview_overlays(2)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    completed = []
    jobs.workers[0].finished.connect(completed.append)
    jobs.workers[0].run()
    renderer.clear_overlays()
    assert jobs.canceled == ["job-1"]
    renderer.set_segmentation_overlays([], overlays, **options)
    jobs.finished_callbacks[0](completed[0])
    assert all(
        renderer._mask_overlay_items[f"sam_preview:{index}"]["pixmap_item"]
        .pixmap()
        .isNull()
        for index in range(2)
    )
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert all(
        not renderer._mask_overlay_items[f"sam_preview:{index}"]["pixmap_item"]
        .pixmap()
        .isNull()
        for index in range(2)
    )


def test_preview_batch_failure_is_logged_and_can_be_retried(
    monkeypatch, caplog
) -> None:
    import logging

    from visverity.ui.main_window.annotation_view import annotation_overlay_renderer

    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=jobs)
    bridge.raster_ready.connect(renderer.on_mask_raster_ready)
    overlays = _preview_overlays(2)
    options = dict(
        is_select_mode=False, on_overlay_selected=None, on_polygon_geometry_changed=None
    )
    renderer.set_segmentation_overlays([], overlays, **options)

    original = annotation_overlay_renderer.build_mask_rgba
    calls = 0

    def fail_first(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("raster failed")
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(annotation_overlay_renderer, "build_mask_rgba", fail_first)
        jobs.workers[0].finished.connect(jobs.finished_callbacks[0])
        with caplog.at_level(logging.ERROR):
            jobs.workers[0].run()
    assert "raster failed" in caplog.text
    assert (
        renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"].pixmap().isNull()
    )
    assert (
        not renderer._mask_overlay_items["sam_preview:1"]["pixmap_item"]
        .pixmap()
        .isNull()
    )
    renderer.set_segmentation_overlays([], overlays, **options)
    assert jobs.submitted == ["job-1", "job-2"]
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert (
        not renderer._mask_overlay_items["sam_preview:0"]["pixmap_item"]
        .pixmap()
        .isNull()
    )


def test_set_segmentation_overlays_cancels_stale_mask_raster_job() -> None:
    _application = _ensure_qapplication()
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    runtime_jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=runtime_jobs)

    mask_a = np.zeros((4, 4), dtype=np.uint8)
    mask_a[1:3, 1:3] = 1
    mask_b = np.zeros((4, 4), dtype=np.uint8)
    mask_b[0:1, 0:2] = 1

    renderer.set_segmentation_overlays(
        [],
        [
            (
                MaskAnnotation(
                    id=1, class_id=1, segmentation=RLEMask(size=(4, 4), counts="")
                ),
                mask_a,
                (0.0, 0.0),
                (0.0, 0.0),
                (0.0, 0.0),
                AnnotationItemPresentation(
                    annotation_key="mask:1",
                    label="mask",
                    color=QColor(0, 255, 0, 160),
                    anno_id="m1",
                ),
            )
        ],
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )

    assert runtime_jobs.submitted == ["job-1"]
    assert runtime_jobs.canceled == []

    renderer.set_segmentation_overlays(
        [],
        [
            (
                MaskAnnotation(
                    id=1, class_id=1, segmentation=RLEMask(size=(4, 4), counts="")
                ),
                mask_b,
                (0.0, 0.0),
                (0.0, 0.0),
                (0.0, 0.0),
                AnnotationItemPresentation(
                    annotation_key="mask:1",
                    label="mask",
                    color=QColor(0, 255, 0, 160),
                    anno_id="m1",
                ),
            )
        ],
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )

    assert runtime_jobs.submitted == ["job-1", "job-2"]
    assert runtime_jobs.canceled == ["job-1"]
