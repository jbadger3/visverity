"""Smoke-test Qt runtime components in a Debian package without installing it."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


_SMOKE_CODE = """
import sys

app_dir, packages_dir = sys.argv[1:3]
sys.path[:0] = [app_dir, packages_dir]

import visverity.app
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QLabel, QWidget

application = QApplication([])
window = QWidget()
label = QLabel("VisVerity Qt smoke test", window)
window.show()
application.processEvents()
if not label.isVisible():
    raise RuntimeError("Qt Widgets did not show the smoke-test label")

renderer = QSvgRenderer(
    QByteArray(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16">'
        b'<rect width="16" height="16" fill="#168c7a"/></svg>'
    )
)
if not renderer.isValid():
    raise RuntimeError("QtSvg could not load an SVG")
svg_image = QImage(16, 16, QImage.Format.Format_ARGB32)
svg_image.fill(Qt.GlobalColor.transparent)
painter = QPainter(svg_image)
renderer.render(painter)
painter.end()
if svg_image.pixelColor(8, 8).alpha() == 0:
    raise RuntimeError("QtSvg rendered a blank image")

source_image = QImage(2, 2, QImage.Format.Format_RGB32)
source_image.fill(Qt.GlobalColor.green)
encoded_jpeg = QByteArray()
write_buffer = QBuffer(encoded_jpeg)
if not write_buffer.open(QIODevice.OpenModeFlag.WriteOnly):
    raise RuntimeError("Could not open JPEG test buffer for writing")
if not source_image.save(write_buffer, "JPEG"):
    raise RuntimeError("Bundled JPEG plugin could not encode an image")
write_buffer.close()
read_buffer = QBuffer(encoded_jpeg)
if not read_buffer.open(QIODevice.OpenModeFlag.ReadOnly):
    raise RuntimeError("Could not open JPEG test buffer for reading")
decoded_image = QImageReader(read_buffer, QByteArray(b"JPEG")).read()
if decoded_image.isNull():
    raise RuntimeError("Bundled JPEG plugin could not decode an image")

window.close()
print("Application imports, Qt Widgets, QtSvg, and JPEG plugin passed")
"""


def main(argv: list[str] | None = None) -> int:
    """Extract a Debian package and run core Qt checks against its payload."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path, help="Debian package to inspect")
    parser.add_argument(
        "--qpa-platform",
        choices=("offscreen", "xcb", "wayland"),
        default="offscreen",
        help="Qt platform plugin to exercise (default: offscreen)",
    )
    args = parser.parse_args(argv)

    artifact = args.artifact.resolve()
    if not artifact.is_file():
        parser.error(f"Debian package does not exist: {artifact}")
    dpkg_deb = shutil.which("dpkg-deb")
    if dpkg_deb is None:
        parser.error("dpkg-deb is required to extract the package")

    try:
        with tempfile.TemporaryDirectory(prefix="visverity-qt-smoke-") as temporary:
            root = Path(temporary)
            subprocess.run(
                [dpkg_deb, "-x", str(artifact), str(root)],
                check=True,
                capture_output=True,
                text=True,
            )
            app_dir = root / "usr/lib/visverity/app"
            packages_dir = root / "usr/lib/visverity/app_packages"
            qt_dir = packages_dir / "PySide6/Qt"
            if not app_dir.is_dir() or not qt_dir.is_dir():
                raise RuntimeError("Package is missing the app or PySide6 runtime")

            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join(
                part
                for part in (
                    str(app_dir),
                    str(packages_dir),
                    environment.get("PYTHONPATH", ""),
                )
                if part
            )
            environment["QT_QPA_PLATFORM"] = args.qpa_platform
            environment["QT_PLUGIN_PATH"] = str(qt_dir / "plugins")
            environment["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(
                qt_dir / "plugins/platforms"
            )
            library_paths = [str(qt_dir / "lib"), str(packages_dir / "PySide6")]
            if environment.get("LD_LIBRARY_PATH"):
                library_paths.append(environment["LD_LIBRARY_PATH"])
            environment["LD_LIBRARY_PATH"] = os.pathsep.join(library_paths)

            result = subprocess.run(
                [sys.executable, "-c", _SMOKE_CODE, str(app_dir), str(packages_dir)],
                env=environment,
                capture_output=True,
                text=True,
                timeout=60,
            )
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        print(f"Qt smoke test failed: {error}", file=sys.stderr)
        return 1

    if result.stdout:
        print(result.stdout, end="")
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        return result.returncode
    print(f"QPA platform passed: {args.qpa_platform}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
