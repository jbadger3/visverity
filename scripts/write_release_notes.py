"""Write the Downloads section that heads a GitHub release description."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
from urllib.parse import quote


INSTALLER = re.compile(
    r"visverity-(?P<version>[^-]+)-(?P<platform>[a-z]+[0-9.]*)-(?P<arch>[a-z0-9]+)"
    r"\.(?P<format>dmg|deb|zip)"
)
SOURCE_LABELS = {
    "qt-everywhere-src-": "Qt",
    "pyside-setup-everywhere-src-": "PySide6 / Shiboken6",
}
ARCH_LABELS = {"amd64": "x86-64", "x64": "x86-64", "arm64": "ARM64"}


def _platform_label(platform: str, arch: str) -> str:
    if platform == "macos":
        return "macOS (Apple Silicon)" if arch == "arm64" else "macOS (Intel)"
    if platform == "windows":
        return f"Windows ({ARCH_LABELS[arch]})"
    match = re.fullmatch(r"([a-z]+)([0-9.]+)", platform)
    if match is None:
        raise ValueError(f"unrecognised installer platform {platform!r}")
    return f"{match[1].capitalize()} {match[2]} ({ARCH_LABELS[arch]})"


def render_downloads(assets: list[str], repository: str, tag: str) -> str:
    """Render a Markdown Downloads section that groups release assets.

    Args:
        assets: Release asset filenames.
        repository: GitHub ``owner/name`` repository.
        tag: Release tag, such as ``v0.3.0``.

    Returns:
        Markdown that separates installers from third-party source archives.

    Raises:
        ValueError: If an asset is unrecognised, an installer's version does not
            match the tag, or no installers are present.
    """
    base_url = (
        f"https://github.com/{repository}/releases/download/{quote(tag, safe='')}"
    )
    installers: list[tuple[str, str]] = []
    sources: list[tuple[str, str]] = []
    for name in sorted(assets):
        link = f"[`{name}`]({base_url}/{quote(name, safe='')})"
        if match := INSTALLER.fullmatch(name):
            if f"v{match['version']}" != tag:
                raise ValueError(f"installer {name} does not match release tag {tag}")
            label = _platform_label(match["platform"], match["arch"])
            installers.append((label, link))
            continue
        prefix = next((p for p in SOURCE_LABELS if name.startswith(p)), None)
        if prefix is None:
            raise ValueError(f"unrecognised release asset {name}")
        sources.append((SOURCE_LABELS[prefix], link))
    if not installers:
        raise ValueError("release has no installers")

    lines = [
        "## Downloads",
        "",
        "### Installers",
        "",
        "| Platform | File |",
        "| --- | --- |",
        *(f"| {label} | {link} |" for label, link in installers),
    ]
    if sources:
        lines += [
            "",
            "### Third-party source code",
            "",
            "Corresponding source for the LGPL-licensed Qt and PySide6 libraries "
            "bundled in the installers. Most users do not need these.",
            "",
            "| Component | File |",
            "| --- | --- |",
            *(f"| {label} | {link} |" for label, link in sources),
        ]
    lines += [
        "",
        "### VisVerity source code",
        "",
        "Use the **Source code** archives at the end of the asset list.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Write the Downloads section for the assets in a directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        assets = [path.name for path in args.directory.iterdir() if path.is_file()]
        notes = render_downloads(assets, args.repository, args.tag)
        args.output.write_text(notes, encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
