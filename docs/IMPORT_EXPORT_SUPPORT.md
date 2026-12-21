# Import and export support

VisVerity currently imports image folders and COCO datasets, and exports COCO.

| Format | Import | Export |
|---|---|---|
| Image folders | JPEG, PNG, BMP, TIFF, WebP | Images can be included in COCO exports |
| COCO instances, keypoints, captions | Supported, with validation rules below | One task per export, with limitations below |
| COCO panoptic | Planned | Planned |
| YOLO | Planned | Planned |
| Pascal VOC | Planned | Planned |
| CVAT | Planned | Planned |
| DOTA | Planned | Planned |
| Open Images | Planned | Planned |
| Label Studio task records | Planned | Planned |
| LabelMe | Planned | Planned |

**Planned** formats do not yet have import or export workflows.

## Importing images

- Import images on their own or with COCO annotations. Choose linked or copied
  images and optionally assign a train, validation, or test split.
- Images imported without annotations start unannotated.
- Importing the same image again creates a separate sample. Existing samples,
  including deleted samples and their annotations, are left unchanged.

## Importing COCO

- Supported annotations include boxes, polygons, compressed and uncompressed
  RLE masks, keypoints, and captions. Segmentation and keypoint records must
  include a bounding box and area.
- Combined segmentation and keypoints become separate annotations linked to
  the same instance; their bounding box is retained as geometry.
- Keypoint names and skeletons are preserved when compatible with the project's
  classes. Conflicting definitions are rejected. Unnamed keypoints can only be
  added to a class with no existing keypoints or keypoint definition.

### How import problems are handled

- Missing images, malformed image records, and unsupported image types are
  skipped and reported. Their annotations, and annotations with unmatched
  image IDs, are skipped too. Image problems can be copied from the report.
- Malformed annotation image IDs and unsafe or ambiguous image paths stop
  the import.
- Image contents are not checked for corruption during import.

## Exporting COCO

- Choose one task per export: bounding boxes, segmentation, keypoints, or
  captions. Other annotation types are not included.
- Export all active project images or the entire current filtered view,
  across all pages. Deleted images and archived-class annotations are excluded.
  Images without annotations for the chosen task are included unless you
  choose to omit them.
- Optionally include copies of the images, including linked images from their
  mapped source folders. Missing or unmapped sources are reported.
- Annotation-only exports work even when linked images are offline. Supply
  the images separately using the exported relative filenames; duplicate
  names are disambiguated.
- Box exports include standalone boxes and boxes from masks and polygons,
  using stored bounds or calculating them when needed. These boxes are not
  deduplicated. Segmentation exports keep both the segmentation and its box.
- Keypoint exports require a bounding box, area, and visibility values.
  Per-keypoint scores are not supported.

Import and export show progress. Completed exports report image counts and
the output location. **Cancellation or failure may leave partial export files.**

### Using the current filtered view

- Filter by split, annotation type, active class, tag, or deletion state.
  Every filter row must match, including repeated fields.
- Class/type pairs must match the same annotation. For example, fish + bbox
  requires a fish bounding box, not a fish mask and an unrelated box.
  Captions have no class and cannot satisfy a class/type pair.
- Filters select **images, not individual annotations**. Matching images
  contribute all non-archived annotations for the chosen export task.
- Filtered export is available only for project views, not extension-provided
  views. Deleted-only views have no exportable images.

## Data that does not round-trip

- Extra, unrecognized COCO annotation metadata is not retained on import.
- COCO category metadata, including keypoint names and skeletons, is exported
  when available. VisVerity-specific instance/track IDs and provenance are not.
- Related segmentation and keypoint annotations are not recombined on export.

## Not yet supported

There are no import/export workflows for COCO panoptic, YOLO, Pascal VOC,
CVAT, DOTA, Open Images, Label Studio task records, or LabelMe.
There is no standalone image-folder export.
