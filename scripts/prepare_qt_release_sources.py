"""Prepare verified Qt and PySide source archives as GitHub release assets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib
from urllib.parse import quote

from verify_qt_release import DEFAULT_MANIFEST, verify_sources


def main(argv: list[str] | None = None) -> int:
    """Fetch and verify the source archives needed for a release."""
    parser = argparse.ArgumentParser(description=__doc__)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--directory", type=Path)
    destination.add_argument("--links-output", type=Path)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--repository")
    parser.add_argument("--tag")
    args = parser.parse_args(argv)

    try:
        manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
        if manifest["schema_version"] != 1:
            raise ValueError("unsupported manifest schema")
        if manifest["corresponding_source_status"] != "verified":
            raise ValueError("corresponding source has not been reviewed")
        required_names = {"qt-everywhere", "pyside-setup"}
        sources = [
            source for source in manifest["sources"] if source["name"] in required_names
        ]
        if (
            len(sources) != 2
            or {source["name"] for source in sources} != required_names
        ):
            raise ValueError(
                "manifest must contain one Qt and one PySide source archive"
            )
        filenames = [source["url"].rsplit("/", 1)[-1] for source in sources]
        if any(not name for name in filenames) or len(set(filenames)) != 2:
            raise ValueError("source archive filenames must be distinct and nonempty")
        if args.links_output is not None:
            if args.fetch or not args.repository or not args.tag:
                raise ValueError("generating links requires --repository and --tag")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository):
                raise ValueError("invalid GitHub repository")
            if not args.tag.startswith("v") or any(
                char in args.tag for char in ("/", "\\", "\n", "\r")
            ):
                raise ValueError("invalid release tag")
            base_url = (
                f"https://github.com/{args.repository}/releases/download/"
                f"{quote(args.tag, safe='')}"
            )
            links = {
                source["name"]: f"{base_url}/{quote(filename, safe='')}"
                for source, filename in zip(sources, filenames, strict=True)
            }
            with args.links_output.open("x", encoding="utf-8") as output:
                json.dump(links, output, indent=2)
                output.write("\n")
            return 0
        if args.repository or args.tag:
            raise ValueError(
                "--repository and --tag are only valid with --links-output"
            )
        errors = verify_sources({"sources": sources}, args.directory, args.fetch)
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1
        for filename in filenames:
            print(f"Verified release source: {args.directory / filename}")
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
