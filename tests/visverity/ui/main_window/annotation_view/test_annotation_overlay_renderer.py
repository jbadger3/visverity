from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QGraphicsScene

from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
    build_mask_rgba,
)
from visverity.annotation.types import BBoxAnnotation, MaskAnnotation, RLEMask
from visverity.ui.main_window.annotation_view.label_primitives.bbox_qgraphicitem import (
    BBoxQGraphicItem,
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

    def submit_worker(
        self, *, worker, category: str, on_finished=None, on_failed=None
    ) -> str:  # noqa: ANN001
        del category, on_failed
        self.workers.append(worker)
        self.finished_callbacks.append(on_finished)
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

    jobs.finished_callbacks[0](
        {"rgba": build_mask_rgba(mask, (12, 34, 56, 80), show_border=False)}
    )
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
    assert jobs.canceled == ["job-1"]
    jobs.workers[1].finished.connect(jobs.finished_callbacks[1])
    jobs.workers[1].run()
    assert item.pixmap().toImage().pixelColor(3, 1).alpha() == 255
    renderer.render_mask_overlay("id:1", mask, suppress_async_overwrite=True)
    assert item.pixmap().toImage().pixelColor(3, 1).alpha() == 255
    renderer.set_segmentation_overlays([], overlays, **options)
    assert len(jobs.workers) == 2
    assert item.pixmap().toImage().pixelColor(3, 3).alpha() == 80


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
