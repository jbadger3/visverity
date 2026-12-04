# VisVerity

VisVerity is an open-source cross platform desktop app for computer vision projects.

VisVerity Pro

### Supported annotation types:

## Installation

### Executables (recommended)

Download pre-built binaries from the [Releases page](https://github.com/jbadger3/visverity/releases).
Choose the asset matching your OS and architecture (`x64` or `arm64`).
Linux builds are Ubuntu/Debian `.deb` packages targeting the Ubuntu version used
by `ubuntu-latest`; install with `sudo apt install ./visverity-linux-x64.deb`.
macOS and Windows builds are ZIP archives. macOS builds require macOS 15 or newer
and are ad-hoc signed, not notarized, so Gatekeeper may block them. Windows builds are
unsigned and experimental; they may be unavailable while Windows support is in
development.

### From PyPi

### Development setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run
the following from the project root:

```bash
uv sync --locked --extra dev --python 3.12
```

This creates `.venv` and installs VisVerity in editable mode with its runtime
and development dependencies from `uv.lock`. Python 3.12 or newer is required;
uv can install Python if needed. In VS Code, select the interpreter in `.venv`
(`.venv/bin/python` on macOS/Linux or `.venv\Scripts\python.exe` on Windows).

Run tests with `uv run --no-sync python -m pytest`. Some Oxen integration tests
create commits and require an Oxen user name and email; configure these in
VisVerity before running those tests.

Run the same quality checks as CI from the project root:

```bash
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync pyright
```

Use `uv run --no-sync ruff format` to format Python files. After changing
dependencies, update the lockfile with `uv lock` and repeat the sync command.



## Inference acceleration

On macOS, SAM2 and SAM3 use ONNX Runtime's CoreML execution provider when it
is available in the installed ONNX Runtime package; otherwise they use CPU.
CoreML support depends on the macOS version, hardware, and ONNX model. ONNX
Runtime may run unsupported model operations on CPU, and an individual model
component is retried on CPU if accelerated session initialization fails.
SAM2 and SAM3 use MLProgram format. SAM2 uses CPU and GPU compute units for both
its encoder and decoder. SAM3 uses CPU and GPU for its image encoder and decoder,
and CPU only for its language encoder. CoreML is restricted to nodes with static
input shapes for MLProgram; unsupported nodes run on CPU. MLProgram requires
macOS 12 or later and can fail or abort during model compilation on some systems.
Acceleration and performance are not guaranteed for every model or device.
CUDA remains preferred when available on supported systems.

On macOS, CoreML compiled models are cached under
`~/Library/Application Support/DabblingBadgerLLC/VisVerity/inference/runtimes/onnx/models/coreml/`,
alongside the downloaded SAM model data. Cache namespaces change when the model
or its external weights change, ONNX Runtime is upgraded, or the CoreML model
format, compute-unit selection, or static-shape requirement changes. Old cache
entries are not automatically deleted.

When compiled CoreML components are not cached, the SAM2 and SAM3 loading
indicator warns that compilation may take several minutes. The model-load deadline
is five minutes; worker startup retains its separate 15-second deadline. CPU retry
occurs only after an initialization exception, not while the native call is still running.

SAM3 derives padded interpolation bounds from each mask's logits rather than
predicted boxes. Cropped interpolation can differ at near-threshold edges from
full-image interpolation; review previews before accepting them. Saved masks
retain their full-image representation. This does not change SAM2 inference.
The SAM3 review score slider ranges from 0.30 to 1.00. When no candidates pass
the model's 0.30 threshold, no masks are returned.

## Extension API usage

Extensions are initialized with an `ExtensionContext` and should only use the
facades on that context:

- `context.ui` for approved UI hooks (menu actions)
- `context.state` for read-oriented app state access
- `context.services` for safe service calls

Extension code should not depend on `QMainWindow` or other Qt widget internals.
The host binds the Qt implementation and passes only protocol-shaped facades.

Example:

```python
from visverity.extensions.api import ExtensionContext, VisVerityExtension


class ExampleExtension(VisVerityExtension):
    extension_id = "example.menu.action"
    display_name = "Example Menu Action"

    def initialize(self, context: ExtensionContext) -> None:
        context.ui.add_menu_action(
            menu_object_name="menuTools",
            action_object_name="actionExampleExtension",
            text="Run Example Extension",
            on_triggered=lambda: context.services.diagnostics.logger.info(
                "Example clicked"
            ),
        )
```

To override an existing action (by object name), call:

```python
context.ui.override_menu_action(
    action_object_name="actionSomeExistingAction",
    text="My Custom Label",
    on_triggered=my_handler,
)
```

## Icons

Icons are predominantly from [phosphoricons](https://phosphoricons.com/)

Generate application icons after changing `assets/icon.svg`:

```bash
uv run --no-sync python scripts/generate_app_icons.py
uv run --no-sync pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

The generator defaults to `assets/icon.svg` and writes the runtime SVG, Linux
PNGs, Windows ICO, and macOS ICNS to `src/visverity/resources`. Defaults are
relative to the repository, not the current directory. Optional positional
arguments override the input SVG and output directory. Briefcase uses these
generated assets when building the app; Qt uses the bundled SVG for window icons.
The macOS `icon.icns` adds a rounded teal-to-navy backdrop with white sheen and
an inset foreground mark. Linux PNGs, the Windows ICO, and the Qt SVG retain the
original freeform artwork. The macOS backdrop does not use SVG filter effects.

On Ubuntu GNOME, title bars normally do not display application icons. The dock
uses desktop integration; `briefcase run` does not install its generated desktop
entry or icons into the desktop's search paths. To test installed integration,
run `briefcase update`, `briefcase build`, and `briefcase package`, install the
resulting package, and launch VisVerity from the applications menu.

## Regenerate Qt resources

Rebuild the generated Qt resource module after changing `src/visverity/resources/resources.qrc`
or any referenced icon files:

```bash
uv run --no-sync pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

This compiles the `.qrc` manifest into Python so Qt can resolve bundled paths like
`:/icons/undo.svg` at runtime.

For UI changes run the following to regenerate the ui_main_window.py file.

```bash
uv run --no-sync pyside6-uic src/visverity/ui/main_window/main_window.ui -o src/visverity/ui/main_window/ui_main_window.py
```

## Run

Start the desktop app:

```bash
uv run --no-sync visverity
```

Projects are identified by their `.visverity` file, which records their schema
version.

Oxen versioning is optional and is off by default. To enable it when creating a
project, select **Version dataset using Oxen**; the default for new projects can
be changed in Oxen settings. To enable it later, use the button in the Oxen tab.
VisVerity creates an initial commit of the current dataset when tracking starts.
Oxen requires a user name and email to identify commits; VisVerity prompts for
these when needed, but an Oxen account is not required for local work.





## Build with Briefcase

Run these commands from the project root. On macOS, install the Xcode command
line tools first. The current
macOS configuration targets macOS 15 or newer and builds for the host
architecture only (Apple Silicon when built on an Apple Silicon Mac).

Install the app, development tools, and Briefcase into the project environment:

```bash
uv sync --locked --extra dev --extra build --python 3.12
```

Generate the platform application icons from `assets/icon.svg` and rebuild the
Qt resources. These commands regenerate files in `src/visverity/resources/`:

```bash
uv run --no-sync python scripts/generate_app_icons.py
uv run --no-sync pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

Create the app once, then build it with the current source, dependencies, and
icons:

```bash
uv run --no-sync python -m briefcase create
uv run --no-sync python -m briefcase build -r --update-resources
uv run --no-sync python -m briefcase run
```

For an existing app, skip `create` and use `build --update-resources` to refresh
the source and icons. Add `-r` when dependencies have changed. On macOS, the
built app is at `build/visverity/macos/app/VisVerity.app`. To confirm that the
current macOS icon was installed, run:

```bash
cmp src/visverity/resources/icon.icns build/visverity/macos/app/VisVerity.app/Contents/Resources/visverity.icns
```

No output means the files match. If Finder still shows an old icon after the
files match, it may be displaying a cached icon.

To create a distributable package after building:

```bash
python -m briefcase package
```

macOS distribution normally requires a signing identity and notarization. For
local testing without a distribution identity, use
`python -m briefcase package --adhoc-sign`; the resulting app is not suitable
for distribution to other computers.

### Background workers and packaged smoke tests

Development workers use Python `-u -m`. Briefcase builds are identified by their
`INSTALLER` metadata, not by treating `sys.executable` as an interpreter:

- macOS workers run the executable named by the bundle's `Info.plist`, with a
  child-only `BRIEFCASE_MAIN_MODULE` override.
- Windows workers use the bundled console `python.exe`, not the GUI launcher or
  `pythonw.exe`, and restore the bundled `app`/`app_packages` import paths.
  `allow_subprocesses = true` keeps that interpreter in the Windows bundle;
  recreate existing Windows builds after changing this setting.
- Linux system/Flatpak builds re-execute their native launcher. Interpreter-based
  AppImages use their bundled Python with explicit bundled import paths. These
  strategies are based on the respective upstream launcher sources, not an
  assumption that all Linux formats behave like macOS.

Worker stdout remains reserved for protocol messages. Launcher debug output is
disabled in the child only; inference session directories and tokens are retained.
Missing executables and unsupported frozen formats fail explicitly. PyInstaller
worker support is not implemented by this change.

Run opt-in smoke tests on each target platform after rebuilding. They supervise
**real packaged workers** from the development test environment, exercising Oxen
create/commit/close/reopen and shutdown. Set `VISVERITY_PACKAGED_APP_DIR` to the
bundle's **app source directory**, not its launcher:

```bash
# macOS example; use absolute paths.
export VISVERITY_PACKAGED_APP_DIR="$PWD/build/visverity/macos/app/VisVerity.app/Contents/Resources/app"
QT_QPA_PLATFORM=offscreen uv run --no-sync python -m pytest tests/visverity/test_packaged_workers.py -v
```

On Windows this directory is beside `app_packages` and `python.exe`. For Linux,
also set `VISVERITY_PACKAGED_EXECUTABLE` to the native launcher (system/Flatpak)
or bundled Python executable (AppImage). Run Flatpak tests inside its sandbox;
keep an AppImage mounted or extracted throughout the test so its libraries and
sources remain available.

For real SAM inference, also set `VISVERITY_PACKAGED_IMAGE` to an existing image
and `VISVERITY_PACKAGED_MODEL_SPEC` to a JSON file containing
`ResolvedModelSpec.to_dict()` with absolute, existing artifact paths. For example,
a SAM2 specification is:

```json
{
  "model_id": "smoke-sam2",
  "variant_id": "tiny",
  "architecture_id": "sam2",
  "adapter_id": "onnxruntime",
  "resolved_artifacts": {
    "bundle_id": "sam2",
    "artifacts": [
      {"artifact_id": "encoder", "role": "encoder", "local_path": "/absolute/encoder.onnx"},
      {"artifact_id": "decoder", "role": "decoder", "local_path": "/absolute/decoder.onnx"}
    ]
  },
  "runtime": {"backend": "onnx", "runtime_path": null, "device": null}
}
```

Linux requires an existing prepared runtime directory (containing `packages`)
instead of a null `runtime_path`. Models are not downloaded by the tests.
Oxen commits require a configured test user, as for the development tests.

Validation limits: the reported macOS build has demonstrated both worker ready
messages; full packaged project requests and real SAM inference still need these
smoke tests on macOS. Windows, Linux system packages, Flatpak, and AppImage
strategies have source-level regression coverage but have not been exercised in
packaged runtime environments here. Also manually test **Open Recent**, project
creation, SAM prediction, and app exit in the GUI on each release target; protocol
smoke tests alone do not validate desktop/sandbox integration.


## Diagnostics

See the [diagnostics guide](docs/diagnostics.md) for logging, bug reports, and
exception and crash capture.

## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```