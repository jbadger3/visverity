# Performance tracing

Start the development app with tracing enabled at INFO:

```bash
VISVERITY_PERFORMANCE_TRACE=1 uv run --no-sync visverity --log-level INFO
```

Set the variable before launch; remove it to disable tracing. It is inherited by
inference workers. On macOS, select the session's `visverity-*.jsonl` file in
`~/Library/Application Support/DabblingBadgerLLC/VisVerity/logs/`. Worker JSON
records are forwarded inside `Inference worker:` messages.

Records have structured `fields`, including `monotonic_ns` and, for spans,
`duration_ms` and `status`. Tracing adds overhead. Trace fields omit image paths
and prompt text, but other diagnostics may contain sensitive information; review
logs before sharing.

## Reading the stages

- **Inference:** correlate `inference.submitted`, `inference.sent`, and
  `inference.response_received` by `request_id`; `worker.predict`,
  `worker.output_write`, and `inference.output_read` separate prediction and
  transfer. SAM image setup, encoder, decoder, and postprocessing spans provide
  a breakdown. Configured ONNX providers do not prove which device ran each node.
  SAM2's `sam2.mask_morphology` and `sam2.mask_resize` spans are inside
  `sam.predict`; `sam.postprocess` covers subsequent output preparation.
- **Saved annotations:** `annotation_load.requested`, `annotation_load.image_update`,
  and `annotation_load.selected_data` describe selection and synchronous loading.
  `annotation_cache.async_rebuild` and `annotation_cache.mask_breakdown` report
  cache build time and aggregate decode, crop, and anchor work. Correlate with
  `annotation_load_id`; stale selections or canceled jobs may be discarded.
- **Rendering:** `render.overlay_refresh`, `render.segmentation_overlays`, and
  `render.mask_overlay_breakdown` summarize setup, label reuse, cache hits, and
  batch submission. Correlate `render.mask_batch_submitted`,
  `render.mask_batch_raster`, and `render.mask_batch_ready` by `batch_id`.
  The raster span's `queue_ms` starts just before submission and includes
  submission overhead and worker scheduling; its duration covers the batch.
  Ready means the results reached the delivery callback, not that pixmaps were
  applied or displayed. `render.paint` is an uncorrelated paint-handler proxy,
  not proof of screen presentation.

Spans may overlap or be nested; do not sum them as independent wall-clock times.
Rapid selection changes, cancellation, or cache hits can omit batch events.

## Recent improvements

Illustrative local measurements; times and sizes are approximate:

| Change | Workload and measurement | Before | After |
|---|---|---:|---:|
| Lossless preview crops | 83 previews, rasterized pixels | 17.5 million | 0.235 million |
| SAM3 padded-box interpolation and compact transfer | 200 candidates, postprocessing | 967 ms | 521 ms |
| Same change | 200 candidates, output transferred | 358 MB | 12.3 MB |
| Parallel crop processing, fewer scans and copies | 200 candidates, postprocessing | 530 ms | 75 ms |
| Same change | 64 candidates, postprocessing | 186 ms | 30 ms |
| SAM3 decoder CoreML CPU/GPU configuration | 200 candidates, decoder | 475 ms | 373 ms |
| Batched preview rasters | 83 visible previews, overlay refresh | 136 ms | 48 ms |
| Same change | 83 visible previews, result to last pixmap | 215 ms | 174 ms |
| Batched saved-mask rasters | 83 masks, synthetic setup / last pixmap | 56 / 62 ms | 9 / 44 ms |
| RLE-derived bounds | 149 saved masks, bounds and crop | 376 ms | 0.8 ms |
| Same change | 149 saved masks, selection to last pixmap | 772 ms | 395 ms |
| Reuse unchanged labels | 149 masks, cache-hit refresh | 51 ms | 31 ms |
| Avoid full decoded-mask copy | 149 masks, decode including copy | 71-73 ms | 66 ms |
| Mask-derived SAM3 bounds | 200 synthetic candidates, postprocessing | 18.0 ms | 21.5 ms |
| Same change | 200 real candidates, postprocessing | 76 ms | 28-50 ms |

Real-image comparisons use traced runs with varying prompts, cache state, and
model timing, so they are not controlled benchmarks; the CPU/GPU setting does
not prove which device executed each operation. Reduced preview scans and copies
were not measured separately. Selection-to-pixmap timings do not confirm screen
presentation. The mask-derived comparison uses identical synthetic 288×288
rectangles resized to 1400×1042, four workers, and median times from seven warm
runs; it is not an end-to-end inference benchmark. Earlier SAM3 timings used
padded predicted boxes. The real-candidate comparison is not controlled: prompt
and runtime conditions can differ. These measurements predate removal of the
SAM3 fallback that returned all candidates when none passed the confidence
threshold. Mask-derived crops avoid box clipping, but cropped interpolation can
differ from full-image interpolation at near-threshold edges.
