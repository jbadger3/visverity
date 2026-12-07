# Third-Party Notices Inventory

This is the maintained review inventory for VisVerity's distributed components.
It is a starting point, not a complete notices bundle or a determination of
license compliance. Entries marked pending must be resolved against the actual
release artifacts before distribution.

## Inventory

Versions below refer to the previously inspected Linux 0.2.0 candidate, unless
otherwise stated. They are not a substitute for inspecting the final installer:
Briefcase can resolve dependencies independently of the development lockfile.
Windows and macOS release artifacts have not yet been inventoried.

| Component | Distribution | License evidence | Notice and source status |
| --- | --- | --- | --- |
| VisVerity core | Application | MIT; see [`LICENSE`](../LICENSE) | The tested Linux installer includes the exact root license in app resources. Verify inclusion in the rebuilt macOS installer. |
| PySide6 Essentials 6.12.0 | Linux candidate; Windows deferred; macOS pending | Package metadata lists LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. | The tested Linux installer includes LGPLv3/GPLv3 texts and a [Qt/PySide notice](../src/visverity/licensing/qt_pyside_notice.txt). Upstream 6.12.0 source was downloaded; exact corresponding source, prominent notice, and replaceability remain to be verified. |
| Shiboken6 6.12.0 | Linux candidate; Windows deferred; macOS pending | Package metadata lists LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. | The Linux installer includes the LGPLv3/GPLv3 texts and Qt/PySide notice. Verify exact source, applicable terms, prominent notice, and replaceability. |
| Qt 6.12.0 libraries and plugins | Linux candidate; Windows deferred; macOS pending | Terms vary by component. Qt Wayland Compositor source is GPL-3.0-only or commercial; Qt Quick Controls 2 source offers an LGPL-3.0-only option. Several bundled developer tools are GPL-3.0-only with the Qt GPL exception or commercial. | The Linux installer includes LGPLv3/GPLv3 texts and the Qt/PySide notice. Pending: review exact shipped modules, prominent notices, matching source, and replaceability. Cleanup removes the identified compositor payload and 14 developer tools; a newer Linux candidate also trims unused Qt module families. Other shipped Qt files and Python wrappers still need license review. |
| NumPy 2.5.5 | Linux candidate; other platforms pending | Package metadata reports multiple licenses, including BSD-3-Clause. The main copyright notice, conditions, and disclaimer are in [`numpy_license.txt`](../src/visverity/licensing/numpy_license.txt). | The tested Linux installer includes the notice and all 17 files in NumPy's `dist-info/licenses` tree, including OpenBLAS, LAPACK, and GCC runtime notices. Review the exact version and bundled components for each release; Windows and macOS checks are pending. |
| Colorcet 3.2.1 | Linux candidate; other platforms pending | Package metadata reports CC-BY-4.0. The supplied package also contains a separate Peter Kovesi `sineramp` copyright and permission notice. | [`colorcet_attribution.txt`](../src/visverity/licensing/colorcet_attribution.txt) credits Colorcet and Peter Kovesi and reproduces the `sineramp` notice. The tested Linux installer includes it and the package's full CC BY 4.0 text. Make attribution and license texts accessible in the planned About/license view; verify each platform and release. |
| ICU 73.2 | Bundled Qt runtime on Linux; macOS pending | Unicode ICU license; upstream license file also contains third-party notices. | The Linux candidate contains `libicudata.so.73`, `libicui18n.so.73`, and `libicuuc.so.73`. The exact upstream 73.2 license file is bundled as [`icu_license.txt`](../src/visverity/licensing/icu_license.txt) and exposed in the license viewer. Confirm whether ICU is bundled on macOS and verify the actual release package. |
| Polars and polars-runtime-32 1.44.2 | Linux candidate; other platforms pending | Package metadata reports MIT. | License files were present in the inspected package. Verify version, attribution, and inclusion in each release. |
| pycocotools 2.0.11 | Linux candidate; other platforms pending | FreeBSD license text supplied and verified by the user; see [`pycocotools_license.txt`](../src/visverity/licensing/pycocotools_license.txt). | License text is listed for packaging. Verify its inclusion in each release and expose it in the planned About/license view. |
| cctorch | License text included in the application source | See [`LICENSE_cctorch`](../src/visverity/licensing/LICENSE_cctorch). | Pending: verify the component version and which release artifacts include it. |
| SAM 2 and SAM 3 terms | Checkpoints are separately supplied or downloaded | See [`sam_2_license.txt`](../src/visverity/licensing/sam_2_license.txt) and [`sam_3_license.txt`](../src/visverity/licensing/sam_3_license.txt). | Existing in-app license texts; keep model terms distinct from bundled library notices. |
| Other bundled dependencies | See the Linux candidate snapshot below; other platforms pending | Package metadata only; not yet reviewed. | Verify applicable licenses and collect required attribution and texts for each release. |

## Prior Packaging Checks

These checks apply to earlier candidate builds, not the installer ultimately
released. A Linux Briefcase 0.4.7 candidate (SHA-256
`0f6221123bb45328537b445af56a530afc3bceb51e2437a168deb7393bf20ece`) omitted
the identified Qt Wayland Compositor payload and 14 Qt developer tools while
retaining the checked Qt bindings, runtime libraries, and Wayland client files.
The packaged app and PySide widgets started in offscreen, X11, and Wayland
smoke checks. These checks do not cover full application workflows or determine
license compliance.

A cleaned macOS app also omitted the 14 targeted developer tools and retained
the checked Qt runtime files. The user reported initial testing that included
project creation and annotation. Signature verification, notarization policy,
and modified-library replacement behavior still require separate macOS checks.

A newer Linux candidate (SHA-256
`2dedbff94cad7b98dbb5d323ca4cbc704fbccda3764002857413d2376c28911e`) removes
the unused Designer, Help, UiTools, QML/Quick, Labs, Lottie, SQL, PrintSupport,
QtTest, OpenGL, Network, Concurrent, XML, and QtSvgWidgets families, along with
their bindings, related plugins, and the complete QML asset tree. It retains
QtCore, QtGui, QtWidgets, QtSvg, platform plugins, image formats, and native
Wayland client libraries and plugins. Its Qt native path inventory fell from
252 to 66. The artifact verifier passed its package checks, and the smoke test
passed on offscreen, X11, and Wayland. Source archives
and wheels were not checked, and these smoke tests do not exercise complete app
workflows. The corresponding macOS cleanup patterns and 29-path fingerprint
were derived from the existing staged app; they still need confirmation against
a freshly built and signed macOS package.

## Linux Candidate Snapshot

The following 35 distributions were read from the installed package metadata in
the previously built `visverity_0.2.0-1~ubuntu-noble_amd64.deb` (package version
0.2.0, amd64; SHA-256
`73829268593d5b37f12554f79a40815d9832d2a34f117260c77edea48c6e1e74`).
It predates the rebase onto the release workflow and is not necessarily the
artifact that will be released. The candidate was extracted again for this
snapshot; do not rely on its temporary extraction directory as release storage.

The last column reports distribution metadata, not a confirmed license choice
or a complete statement of bundled native-code licenses. All entries still need
notice, copyright, source, and platform-specific review as applicable. Preserve
upstream license expressions exactly until their terms have been reviewed.

| Distribution | Version | Reported license metadata |
| --- | --- | --- |
| certifi | 2026.11.20 | MPL-2.0 |
| charset-normalizer | 3.5.3 | MIT |
| colorcet | 3.2.1 | CC-BY-4.0 |
| fsspec | 2026.9.0 | BSD-3-Clause |
| ftfy | 6.3.1 | Apache-2.0 |
| icnsutil | 1.1.0 | MIT |
| idna | 3.21 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| maturin | 1.16.0 | MIT OR Apache-2.0 |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| orjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) |
| oxenai | 0.70.1 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pandas | 3.1.2 | BSD-3-Clause |
| pillow | 13.0.0 | MIT-CMU |
| pluggy | 1.7.0 | MIT |
| polars | 1.44.2 | License text in metadata; verify the included text. |
| polars-runtime-32 | 1.44.2 | MIT |
| pyarrow | 26.0.1 | Apache-2.0 |
| pycocotools | 2.0.11 | FreeBSD |
| Pygments | 2.21.0 | BSD-2-Clause |
| pyqtdarktheme | 0.1.7 | MIT |
| PySide6 Essentials | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| pytest | 9.2.0 | MIT |
| pytest-datadir | 1.9.0 | MIT |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| regex | 2026.12.2 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache-2.0 |
| ruff | 0.17.6 | MIT |
| shiboken6 | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| toml | 0.10.2 | MIT |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| tzdata | 2026.6 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| wcwidth | 0.9.6 | MIT classifier and declared `LICENSE` file; no license-expression field. |

The earlier Linux Python SBOM and native scan were saved under `/tmp` and are no
longer available after logout. Their results are summarized in the temporary
working plan, but must be regenerated and retained as release evidence. In
particular, Python package metadata does not inventory every bundled Qt library
or establish which license applies to every native component.

A separate disposable Linux build was inspected for NumPy and Colorcet notice
inclusion. Its `.deb` has SHA-256
`2dce85306852c99a99874c57fbc14927696cf475867b1ad61e7d805f8da1e389`.
It contains NumPy 2.5.5 and Colorcet 3.2.1; their installed license files match
the previously inspected candidate. This is not a review of every license
obligation or a substitute for inspecting the artifact ultimately released.
The app's NumPy and Colorcet notice files name those versions, so review and
update them if a later build resolves different versions. Do not copy the
Linux wheel's native component list to other platforms without inspecting them.

A later Linux candidate includes the exact root MIT license, LGPLv3, GPLv3, and
the Qt/PySide notice in app resources. Its `.deb` has SHA-256
`218c5c31414d7a3bb773801641a4c372d9bd367c8464fb5990c658487aafdbdb`.
CycloneDX reported all 35 bundled Python distributions with matching versions;
its SBOM does not enumerate all Qt native libraries or establish compliance.
The candidate SBOM and source archives were saved temporarily and must be
retained with actual release records, not relied on as permanent `/tmp` files.

The official PySide 6.12.0 and QtBase 6.12.0 source archives were downloaded
and inspected for source, build files, and LGPL text; the full Qt source archive
also responded successfully to an HTTP request. These are upstream versioned
sources, not yet verified as complete corresponding source for each shipped
wheel, module, platform, build script, or modification. The downloaded PySide
archive SHA-256 is `099c1a597cf33c1b000e11cf68a0b82d216fb802bf81726efc720394f10c7751`;
the QtBase archive SHA-256 is `a951bd163c7b80fc6b8c88d7668fb56abf91c152373e13c10666763238131307`.

In a disposable Linux copy, a modified QtCore changed the value returned by
`qVersion()` from `6.12.0` to `6.12.9`; a Wayland PySide widget observed that
change, and the packaged app loaded the same modified library and stayed
running. The original QtCore in the final candidate is byte-identical to the
one used for the test. This was a binary edit, not a source rebuild or proof
that every modified library can be used. Complete corresponding source,
user-facing notices, and macOS replacement/signing tests remain outstanding.

## Release Review

1. Build the actual installer for each platform and preserve the exact artifact.
2. Inventory its bundled Python distributions, native libraries, plugins, and
   other redistributed assets. Generate an SBOM and retain the evidence with the
   release records. Compare it with this inventory and investigate changes.
3. For each shipped component, verify its version, applicable license choice,
   attribution, full license text, and any source availability obligations.
   Update this inventory and the notices bundled with the installer.
4. Verify the bundled notices and license texts are present and accessible,
   including through the planned About/license view. The About view does not
   replace other distribution obligations.
5. For Qt/PySide and other applicable copyleft components, verify the required
   corresponding source or compliant offer, user modification and library
   replacement requirements, and platform-specific signing restrictions.
6. Review unresolved entries and the actual installers before publication;
   retain the inventory, SBOM, source evidence, and review results for the
   release. Repeat for each platform and each release.

Model checkpoints provided by users or downloaded separately must not be listed
as bundled assets unless the release actually includes them.