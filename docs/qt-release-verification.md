# Qt Release Verification

`scripts/verify_qt_release.py` checks a built Linux or macOS artifact against
`scripts/qt_source_manifest.toml`. It detects drift; it does not determine
whether the application or its dependencies comply with their licenses.

## Running

Run from the repository root with the development dependencies installed. Use
the exact installer that would be distributed; do not rebuild it after the
check. Replace the example artifact paths with the actual installer paths.
Source archives and wheels can be cached outside the artifact. The first
download is large: the full Qt source archive alone is approximately 423 MiB.

Linux example (replace the artifact and evidence paths as appropriate):

```sh
uv sync --locked --extra dev --extra build --python 3.14
uv run --no-sync python scripts/verify_qt_release.py \
  --platform linux --architecture x86_64 \
  --artifact dist/visverity-VERSION-ubuntu26.04-amd64.deb \
  --source-dir "$HOME/visverity-release-evidence/sources" --fetch-sources \
  --wheel-dir "$HOME/visverity-release-evidence/wheels" --fetch-wheels \
  --sbom-output "$HOME/visverity-release-evidence/linux-candidate.cdx.json"
```

macOS example:

```sh
uv sync --locked --extra dev --extra build --python 3.12
uv run --no-sync python scripts/verify_qt_release.py \
  --platform macos --artifact dist/visverity-VERSION-macos-arm64.dmg \
  --source-dir "$HOME/visverity-release-evidence/sources" --fetch-sources \
  --wheel-dir "$HOME/visverity-release-evidence/wheels" --fetch-wheels \
  --sbom-output "$HOME/visverity-release-evidence/macos-candidate.cdx.json"
```

The macOS artifact can also be a ZIP or `.app`. DMG and ZIP inspection requires
macOS; a copied `.app` can also be inspected on Linux. Debian package extraction
requires `dpkg-deb`; an already-extracted Linux root can be inspected on macOS.
GitHub Actions package artifacts are outer ZIP archives containing the actual
installer; extract the installer before verifying it.

The release workflow also passes `--release-links` with the source-links JSON
generated for that same repository and tag before packaging. To check a tagged
candidate locally, generate the expected links using the tag embedded in that
candidate, then add `--release-links` with the resulting path to either
verification command:

```sh
mkdir -p "$HOME/visverity-release-evidence"
uv run --no-sync python scripts/prepare_qt_release_sources.py \
  --links-output "$HOME/visverity-release-evidence/qt-release-sources.json" \
  --repository jbadger3/visverity --tag vVERSION
```

Replace `vVERSION` with the candidate's actual tag. The links output and SBOM
output must not already exist; the SBOM must not be inside the app. Linux
x86-64 and ARM64 and macOS ARM64 baselines are recorded. Other architectures
and Windows require their own reviewed baselines.

The script checks:

- The application architecture and bundled license/notice file hashes,
  including the NumPy, Colorcet, Polars, and polars-runtime-32 package license
  trees.
- PySide/Shiboken package metadata, wheel tags, stable wheel RECORD entries,
  and the locked wheel URLs and hashes.
- Qt native path inventory, required runtime files, forbidden developer tools,
  and Linux Qt/Shiboken binary hashes.
- Static imports of Qt modules listed in the manifest as excluded from the app
  bundle. Dynamic imports and runtime plugin loads still require smoke tests.
- All bundled Python distributions' names, versions, and metadata hashes.
- The recorded source archive hashes, selected build/source files, and pinned
  source content when `--source-dir` is supplied.
- The original wheel archive hashes and metadata when `--wheel-dir` is supplied.
- An optional CycloneDX Python SBOM, compared with the artifact's distribution
  metadata. Native Qt files are checked separately and are not an SBOM guarantee.

Downloaded files are checksum-checked and existing cache files are never
overwritten. A changed, missing, or unrecognized file fails the check. Review
and update the manifest only after reviewing the new artifact and its sources;
do not simply update hashes to make the check pass.

## Bundled Python Dependencies

Briefcase installs the app's packages with its own pip run; it does not read
`uv.lock`. `build-constraints.txt` therefore pins every bundled distribution,
including transitive ones, and `requirement_installer_args` passes it to pip on
every platform. pip ignores pins for packages a platform does not install, so
one file serves Linux and macOS. The manifest's
`distribution_metadata_sha256` also depends on the selected platform wheels
and their metadata, not just the pins.

`tests/visverity/test_release_workflow.py` requires that every bundled
requirement is pinned, that each pin satisfies its declared range, and that
each pin matches `uv.lock` so tests run against the shipped versions. Listed
exceptions must document why; `pyqtdarktheme` 2.x declares
`Requires-Python <3.12`, which uv ignores but pip honours, so the app bundles
0.1.7.

To update a bundled dependency:

1. Change its pin in `build-constraints.txt`, adding or removing any
   transitive pins the new version requires.
2. Run `uv lock --python 3.12 -P <name>==<version>` so `uv.lock` agrees, then
   run the test suite.
3. Build each platform. The verifier reports the new inventory and hash.
4. Review the changed distributions' licenses and notices, update
   `third-party-notices-inventory.md`, and only then record the new
   `distribution_count` and `distribution_metadata_sha256` in the manifest.

The Linux jobs run on Ubuntu 24.04 and 26.04, for both x86-64 and ARM64.
Briefcase's `linux system` packages use each distribution's Python: 3.12 on
Ubuntu 24.04 and 3.14 on Ubuntu 26.04. The resulting packages depend on the
corresponding `libpython` version and use architecture-specific reviewed
baselines. Other distro releases still need their own runner and reviewed
baseline.

## Packaged Qt Smoke Test

After creating a Debian package, run the Qt runtime smoke test without
installing it:

```sh
/usr/bin/python3 scripts/smoke_test_qt_deb.py \
  dist/visverity-VERSION-ubuntu26.04-amd64.deb --qpa-platform offscreen
```

Use the target system Python so this test exercises the same interpreter and
standard library the installed package will use. The test imports the packaged
application and its core Qt modules, starts a
widget, renders SVG, and loads JPEG through the bundled image plugin. Where
available, repeat with `--qpa-platform xcb` or `--qpa-platform wayland`. These
checks cover startup components, not complete application workflows.

## Qt Source Evidence

The manifest records the Qt, PySide6 Essentials, and Shiboken6 6.12.0 baseline.
Qt source archive hashes match Qt's published checksums. Selected PySide build
files match the `v6.12.0` source tag, the QtWayland pin matches its release tag,
and a representative QtBase file matches across the module and full-source
archives. The Qt archive includes third-party patches; none were found in the
inspected PySide archive. Public Qt Coin build records align with the inspected
wheel timestamps. We rely on Qt's release process and the assumption that no
additional out-of-archive patches were applied when treating these official
archives as corresponding source. CI wheel artifacts were unavailable for a
direct comparison with the PyPI wheels, so this is not a reproducible-build
claim.

The official Linux and macOS PySide/Shiboken wheels match the lockfile hashes;
their metadata and normalized RECORD entries match the inspected bundles.
RECORD does not prove the current native binary bytes. Linux native files are
fingerprinted against two inspected builds. On macOS, code-signature
verification establishes integrity since signing, not byte identity with the
original wheel.

## Release Sources

For a tagged release, each build embeds links to that tag's Qt and PySide source
assets in the application. The Qt verifier checks those links are present and
match the generated file in the Linux and macOS packages. The release job then
downloads the full Qt and PySide source archives directly from the URLs in the
manifest, verifies their hashes and required contents, and attaches them to a
draft GitHub release. The draft is published only after asset upload succeeds.
The license viewer shows these release-specific links alongside Qt's upstream
links. Local development builds without the generated link file show the
upstream links only.

When upgrading Qt, review and update the manifest, archive requirements and
license viewer's versioned upstream links before releasing. The preparation
command does not establish licensing compliance or discover new source
revisions. Keep each release and its source assets available while distributing
the corresponding installers; GitHub workflow artifacts are temporary and do
not replace the release assets. Windows packaging and verification remain
deferred.

## Release Status

The manifest records `corresponding_source_status = "verified"` based on the
official release archives, the public Coin integration/build records, and the
assumption above. Normal verification still requires the source and wheel
archives to be checked. `--allow-unverified-source` is for diagnostics only; it
must not be used to approve a release. macOS verification requires a valid
signature and checks the signed app's runtime inventory, but does not compare
signature-stripped native bytes against an independently recorded macOS wheel
baseline.

The macOS Qt path fingerprint was confirmed with the normal verifier against
the packaged 0.4.0 candidate. Verify each new release candidate separately.

The tag-triggered release workflow runs the verifier on Linux and macOS before
publishing; the public release is created only after the build matrix succeeds.
The verifier detects artifact drift and signature failures; it does not
determine legal compliance. Remaining Qt module/license review, prominent
in-app notices, and compatible modified-library replacement testing still
require human review. macOS signing identity/notarization policy and
replacement behavior require separate checks on a Mac. Windows verification is
deferred until Windows support is ready.