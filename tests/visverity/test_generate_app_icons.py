"""Tests for the application icon generation script."""

from io import BytesIO
from pathlib import Path
import runpy
import subprocess
import sys
from xml.etree import ElementTree

import icnsutil
from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "scripts" / "generate_app_icons.py"


def test_macos_wrapper_preserves_source_svg_and_unique_gradients() -> None:
    namespace = runpy.run_path(str(SCRIPT))
    source = (PROJECT_ROOT / "assets" / "icon.svg").read_text(encoding="utf-8")
    wrapper = ElementTree.fromstring(namespace["build_macos_svg"](source))
    foreground = wrapper[-1]

    assert foreground.tag == "{http://www.w3.org/2000/svg}g"
    assert foreground.get("transform", "").startswith(
        "translate(232 232) scale(0.546875)"
    )
    assert not wrapper.findall(".//{http://www.w3.org/2000/svg}svg")
    assert foreground[0].get("fill") == "none"
    identifiers = [
        element.attrib["id"] for element in wrapper.iter() if "id" in element.attrib
    ]
    assert len(identifiers) == len(set(identifiers))


def test_generated_icons_use_backdrop_only_for_macos(tmp_path: Path) -> None:
    source = PROJECT_ROOT / "assets" / "icon.svg"
    output = tmp_path / "icons"
    subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(output)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )

    assert (output / "icon.svg").read_bytes() == source.read_bytes()
    assert {path.name for path in output.iterdir()} == {
        "icon.svg",
        "icon.ico",
        "icon.icns",
        *(f"icon-{size}.png" for size in (16, 32, 64, 128, 256, 512)),
    }
    with Image.open(output / "icon.ico") as windows_icon:
        assert windows_icon.ico.sizes() == {
            (size, size) for size in (16, 32, 48, 64, 128, 256)
        }
        assert windows_icon.getpixel((32, 128))[3] == 0
    macos_icon = icnsutil.IcnsFile(str(output / "icon.icns"))
    assert set(macos_icon.media) == {
        "icp4",
        "icp5",
        "ic12",
        "ic07",
        "ic08",
        "ic09",
        "ic10",
    }
    with Image.open(BytesIO(macos_icon.media["ic07"])) as macos_image:
        assert macos_image.size == (128, 128)
        assert macos_image.getpixel((0, 0))[3] == 0
        assert macos_image.getpixel((16, 64))[3] == 255
        red, green, blue, alpha = macos_image.getpixel((41, 37))
        assert blue - green > 40 and blue > red and alpha == 255
    with Image.open(output / "icon-128.png") as linux_image:
        assert linux_image.getpixel((16, 64))[3] == 0
