[![CI](https://github.com/jbadger3/visverity/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jbadger3/visverity/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/jbadger3/visverity)](https://github.com/jbadger3/visverity/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platforms: Linux, macOS, Windows experimental](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS%20%7C%20Windows%20%28experimental%29-blue)](https://github.com/jbadger3/visverity/releases)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/downloads/)

<h1><img src="assets/icon.svg" width="80" height="80" align="middle" alt=""> VisVerity</h1>

VisVerity is an open-source, cross-platform annotation workspace for building, exploring, and versioning computer vision datasets.

<a href="assets/VisVerity-screenshot1.png" target="_blank">
  <img src="assets/VisVerity-screenshot1.png" width="800" alt="VisVerity application screenshot">
</a>

VisVerity Pro (Coming soon!)

- Load PyTorch models from Hugging Face or Ultralytics, or through custom adapters, then run inference across datasets without scripts or notebooks
- Model performance analysis with tools such as TIDE and COCO evaluation
- Advanced data cleaning, deduplication, and visual dataset analysis
- Visual Oxen dataset diffs


## Features

### Dataset indexing and search

- Index project media and annotations for fast browsing and filtering.
- Search by text or filter by filename, status, or class (tag filtering coming soon)

### Supported Tasks

Annotate images manually with bounding boxes, segmentation masks, polygons, and review tools, with undo and redo support.

| Status | Implementation | Annotation type | Task |
| --- | --- | --- | --- |
| <input type="checkbox" checked> | Complete | Bounding box | Object detection |
| <input type="checkbox" checked> | Complete | Segmentation mask | Instance segmentation |
| <input type="checkbox" checked> | Complete | Polygon | Instance segmentation |
| <input type="checkbox"> | In progress | Keypoints | Pose estimation |
| <input type="checkbox"> | In progress | Image class | Image classification |
| <input type="checkbox"> | In progress | Image caption | Image captioning |
| <input type="checkbox"> | Planned | Rotated bounding box | Oriented object detection |


### SAM2 and SAM3 assisted annotation

- Use SAM2 for visual concept segmentation (VCS) or SAM3 for promptable concept segmentation (PCS).
- FP16 models download automatically from Hugging Face; no setup is required.
- Inference accelerators are detected automatically (CUDA or CoreML), with CPU fallback.

<div align="center">
  <a href="assets/SAM-screenshot.jpg" target="_blank">
    <img src="assets/SAM-screenshot.jpg" width="420" alt="SAM application screenshot">
  </a>
</div>

### Dataset versioning

- Optional dataset version management using [Oxen](https://github.com/Oxen-AI/Oxen).
- Track media additions and annotation changes.

### Supported import/export formats

Import and export datasets using common image and annotation formats.

| Status | Format | Import | Export |
| --- | --- | :---: | :---: |
| Complete | COCO | Yes | Yes |
| Complete | Raw images | Yes | - |
| Planned | YOLO | Planned | Planned |
| Planned | Pascal VOC | Planned | Planned |
| Planned | LabelMe | Planned | Planned |
| Planned | CVAT | Planned | Planned |
| Planned | TFRecord | Planned | Planned |
| Planned | Label Studio task records | Planned | Planned |

## Installation

### Executables (recommended)

Download pre-built binaries from the [Releases page](https://github.com/jbadger3/visverity/releases).
Choose the asset matching your OS and architecture (`x64` or `arm64`).
Linux builds are Ubuntu/Debian `.deb` packages targeting the Ubuntu version used
by `ubuntu-latest`; install with `sudo apt install ./visverity-linux-x64.deb`.
macOS builds are signed and notarized `.dmg` disk images and require macOS 15 or
newer. Windows builds are unsigned, experimental ZIP archives; they may be
unavailable while Windows support is in development.


### From source

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) for Python environment and dependency management, then run:

```bash
git clone https://github.com/jbadger3/visverity.git
cd visverity
uv sync --locked --extra dev --python 3.12
uv run --no-sync visverity
```

Python 3.12 or newer is required.

## Run

Launch VisVerity from a pre-built executable or, from a source checkout, run:

```bash
uv run --no-sync visverity
```

## Documentation

- [Development guide](docs/development.md) for setup, testing, Qt resources, and builds.
- [Extension API guide](docs/extension.md) for integrating extensions.
- [Diagnostics guide](docs/diagnostics.md) for logging and bug reports.

## Support

If you encounter a bug, have a question, or need help, please [open an issue](https://github.com/jbadger3/visverity/issues). Include relevant details and steps to reproduce so we can help as quickly as possible.

## Diagnostics

See the [diagnostics guide](docs/diagnostics.md) for logging, bug reports, and
exception and crash capture.

## Licensing

VisVerity is licensed under the [MIT License](LICENSE).

## Contributing

Contributions are welcome and encouraged! See [CONTRIBUTING.md](CONTRIBUTING.md) for development
setup, workflow, and pull-request guidelines.
