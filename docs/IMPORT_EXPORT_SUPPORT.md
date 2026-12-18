# Import and export support

| Format | Import | Export |
|---|---|---|
| Raw image folders | Supported | Not available |
| COCO instances, keypoints, captions | Supported | Partial |
| COCO panoptic | Not started | Not started |
| YOLO | Not started | Not started |
| Pascal VOC | Not started | Not started |
| CVAT | Not started | Not started |
| DOTA | Not started | Not started |
| Open Images | Not started | Not started |
| Label Studio task records | Not started | Not started |
| LabelMe | Not started | Not started |

**Supported** means the listed workflow is implemented; **Partial** means
important limitations remain. **Not started** means no application
import/export workflow is implemented for that format.

When incoming files match deleted imported media, the importer offers **Skip
all** or **Reimport all**. Skip leaves matching deleted records and their
JSONL unchanged while continuing with other images. Reimport restores every
matching record, replaces its annotations, and uses the selected linked/copied
storage mode. Raw-image reimport warns that annotations will be replaced by
empty JSONL files.

## Raw image folders

- Import JPEG, PNG, BMP, TIFF and WebP images, linked or copied, with an
  optional dataset split. Images start without annotations.
- There is no standalone image-folder export; COCO export can include images.

## COCO instances, keypoints and captions

- Import supports bounding boxes, polygons, compressed and uncompressed RLE
  masks, keypoints and classless captions. Combined segmentation and keypoints
  become separate annotations sharing an instance ID; their bbox is retained
  as geometry. Segmentation and keypoint imports require bbox and area.
- Import rejects malformed annotation image IDs. It reports missing image
  files but skips their annotations, and also skips annotations referencing
  unmatched image IDs. Malformed image records and unsupported image file
  types are skipped and shown in a copyable report. Unsafe or ambiguous image
  paths fail the import. Image contents are not checked during import.
- Unknown annotation metadata is not retained. The supported representations
  have been exercised end to end; a small real COCO subset was checked in
  linked and copied modes, with compressed RLE covered by synthetic tests.
- Category keypoint names and skeletons are retained for new classes and
  compatible existing classes. Conflicting definitions are rejected; imports
  lacking names cannot add keypoints to a class with existing keypoints or a
  definition. An unused class may still receive keypoints without names.
- Export supports those annotation representations, but rejects linked media
  and image-class annotations. It does not recombine linked representations
  or preserve instance/track IDs. Keypoint export requires bbox, area and
  visibility, and cannot represent per-keypoint scores.

## Other formats

- COCO panoptic uses a different representation and is not implemented.
- YOLO, Pascal VOC, CVAT, DOTA, Open Images, Label Studio task records and
  LabelMe are possible future adapters; support and conversion limitations
  need investigation for each format.
- Future exports must honor how each format represents annotations belonging
  to the same instance and report unsupported or lost data.
