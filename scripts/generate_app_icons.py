"""Generate Qt and Briefcase application icons from an SVG source."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
import icnsutil
from PIL import Image
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QGuiApplication
from PySide6.QtSvg import QSvgRenderer

SIZES = [16, 32, 48, 64, 128, 256, 512, 1024]
LINUX_SIZES = [16, 32, 64, 128, 256, 512]
ICO_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = PROJECT_ROOT / "assets" / "icon.svg"
DEFAULT_OUTPUT = PROJECT_ROOT / "src" / "visverity" / "resources"
MACOS_WRAPPER = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
    <defs>
        <radialGradient id="macos-backdrop-radial" gradientUnits="userSpaceOnUse"
                cx="678.4" cy="262.4" r="748.8">
            <stop offset="0" stop-color="#0EA589"/>
            <stop offset="0.5" stop-color="#0F5B78"/>
            <stop offset="1" stop-color="#0A1E3F"/>
        </radialGradient>
        <linearGradient id="macos-backdrop-horizontal" gradientUnits="userSpaceOnUse"
                x1="96" y1="96" x2="928" y2="96">
            <stop offset="0" stop-color="#FFFFFF" stop-opacity="0"/>
            <stop offset="0.49945095" stop-color="#FFFFFF" stop-opacity="0.302"/>
            <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>
        </linearGradient>
        <linearGradient id="macos-backdrop-vertical" gradientUnits="userSpaceOnUse"
                x1="96" y1="96" x2="96" y2="928">
            <stop offset="0" stop-color="#FFFFFF" stop-opacity="0"/>
            <stop offset="0.5" stop-color="#FFFFFF" stop-opacity="0.302"/>
            <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>
        </linearGradient>
    </defs>
    <rect x="96" y="96" width="832" height="832" rx="185" ry="185"
            fill="url(#macos-backdrop-radial)"/>
    <rect x="96" y="96" width="832" height="832" rx="185" ry="185"
            fill="url(#macos-backdrop-horizontal)"/>
    <rect x="96" y="96" width="832" height="832" rx="185" ry="185"
            fill="url(#macos-backdrop-vertical)"/>
</svg>"""


def build_macos_svg(master_svg_text: str) -> bytes:
        """Wrap the source SVG in a rounded gradient backdrop for macOS.

        Args:
                master_svg_text: Complete source SVG, including any XML declaration.

        Returns:
            UTF-8 SVG bytes retaining source proportions and gradient definitions.
        """
        foreground = ElementTree.fromstring(master_svg_text)
        origin_x, origin_y, width, height = map(
            float, foreground.get("viewBox", "0 0 1024 1024").replace(",", " ").split()
        )
        if width <= 0 or height <= 0:
            raise ValueError("Source SVG viewBox must have positive dimensions")
        scale = min(560 / width, 560 / height)
        offset_x = 232 + (560 - width * scale) / 2
        offset_y = 232 + (560 - height * scale) / 2
        foreground.tag = "{http://www.w3.org/2000/svg}g"
        for attribute in ("viewBox", "width", "height", "x", "y", "version"):
            foreground.attrib.pop(attribute, None)
        wrapper = ElementTree.fromstring(MACOS_WRAPPER)
        inset = ElementTree.SubElement(
            wrapper,
            "{http://www.w3.org/2000/svg}g",
            transform=(
                f"translate({offset_x:g} {offset_y:g}) scale({scale:g}) "
                f"translate({-origin_x:g} {-origin_y:g})"
            ),
        )
        inset.append(foreground)
        return ElementTree.tostring(wrapper, encoding="utf-8")


def render_svg(svg_path: Path, size: int) -> Path:
    """Render a square PNG beside the source SVG and return its path."""
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        raise ValueError(f"Invalid SVG: {svg_path}")
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()

    out_path = svg_path.parent / f"icon-{size}.png"
    if not image.save(str(out_path)):
        raise OSError(f"Could not save icon: {out_path}")
    return out_path


def main() -> None:
    """Generate platform icons using optional input and output path arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("output", nargs="?", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    # Offscreen platform plugin allows headless execution in CI/WSL/SSH
    app = QGuiApplication.instance() or QGuiApplication(["-platform", "offscreen"])

    svg_path = args.input.resolve()
    out_dir = args.output.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy SVG into resources for Qt runtime usage if desired
    target_svg = out_dir / "icon.svg"
    if svg_path != target_svg:
        target_svg.write_bytes(svg_path.read_bytes())

    # 1. Render all intermediate PNGs
    rendered: dict[int, Path] = {}
    for size in SIZES:
        rendered[size] = render_svg(target_svg, size)

    # 2. Build multi-resolution Windows .ico
    with Image.open(rendered[256]) as largest_png:
        largest_png.save(out_dir / "icon.ico", format="ICO", sizes=ICO_SIZES)

    # 3. Build multi-resolution macOS .icns
    icns = icnsutil.IcnsFile()
    with TemporaryDirectory(prefix="visverity-macos-icons-") as temporary_dir:
        macos_svg_path = Path(temporary_dir) / "icon.svg"
        macos_svg_path.write_bytes(build_macos_svg(target_svg.read_text(encoding="utf-8")))
        for size, key in {
            16: "icp4",
            32: "icp5",
            64: "ic12",
            128: "ic07",
            256: "ic08",
            512: "ic09",
            1024: "ic10",
        }.items():
            icns.add_media(key, file=str(render_svg(macos_svg_path, size)))
    icns.write(str(out_dir / "icon.icns"))

    # 4. Clean up non-Linux PNG sizes so your resources folder stays tidy
    for size, path in rendered.items():
        if size not in LINUX_SIZES:
            path.unlink()

    print(f"Generated Briefcase icons in {out_dir}")


if __name__ == "__main__":
    main()