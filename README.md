# VisVerity

Cross platform computer vision labeling tool.

## Development setup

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
VisVerity when creating or opening a project before running those tests.

Run the same quality checks as CI from the project root:

```bash
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync pyright
```

Use `uv run --no-sync ruff format` to format Python files. After changing
dependencies, update the lockfile with `uv lock` and repeat the sync command.

Switching SAM models or model variants discards pending SAM previews and prompts.

## Inference acceleration

On macOS, SAM2 and SAM3 use ONNX Runtime's CoreML execution provider when it
is available in the installed ONNX Runtime package; otherwise they use CPU.
CoreML support depends on the macOS version, hardware, and ONNX model. ONNX
Runtime may run unsupported model operations on CPU, and an individual model
component is retried on CPU if accelerated session initialization fails.
SAM3 uses MLProgram format for all components. Its image encoder uses CPU and GPU
compute units, avoiding ANE compilation failures; its language encoder uses CPU
only, while the decoder uses CoreML's default compute units. CoreML is restricted
to nodes with static input shapes for MLProgram; unsupported nodes run on CPU.
SAM2 uses NeuralNetwork.
MLProgram requires macOS 12 or later and can fail or abort during SAM3 compilation
on some systems.
Acceleration and performance are not guaranteed for every model or device.
CUDA remains preferred when available on supported systems.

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

When creating or opening a project for the first time, VisVerity prompts for
an Oxen user name and email if they have not already been configured. These
are used to identify commits; an Oxen account is not required for local work.

### Closing the app

Quit and window close finish any pending brush stroke. If annotation changes
could not be saved, choose **Save**, **Discard**, or **Cancel** before exiting.
Save retries the retained changes; failures keep the app open. Cancel leaves
background work running. Successfully autosaved edits do not trigger a prompt.
Accepted closes save UI settings and wait for background work and Oxen shutdown.

### Bounding-box borders

Open File > Settings > Annotation > Display to adjust **Bounding-box border width**
from 0.5 to 4 pixels in 0.5-pixel steps. The default is 2 pixels; selected boxes
retain their doubled border emphasis. Changes apply live and are saved between
sessions without altering annotation coordinates or exports.

### Segmentation-mask borders

Enable **Show mask borders** in File > Settings > Annotation > Display for a solid
outline in the mask's class color. **Mask border width** ranges from 1 to 8 image
pixels in 0.5-pixel steps and defaults to 4 pixels. Complete border layers are
fully opaque; fractional widths blend the next inward layer while the interior
retains its normal opacity. This NumPy-only display option applies to editing
previews, includes holes, and is saved between sessions. It does not alter stored
masks or exports. Borders are on by default.

### Class colors

Open File > Settings > Annotation > Display to choose a Colorcet palette:
Glasbey, Glasbey Cool, Glasbey Warm, Glasbey Dark, or Glasbey Light. Each option
previews all 256 colors in assignment order. Colors are selected deterministically
by class ID and repeat after 256 entries.

The selected palette applies to new classes and missing or invalid class colors.
Existing saved and imported colors remain unchanged when switching palettes.
Double-click a class color swatch to choose a custom color.
Use **Map classes to palette** below the previews to replace all current class
colors, including custom colors, with the selected palette and save them.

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

## Build a standalone executable (PyInstaller)

Build from the project root after installing dependencies:

```bash
python -m PyInstaller \
	--noconfirm \
	--clean \
	--windowed \
	--onefolder \
	--name VisVerity \
	--collect-data visverity \
	src/visverity/__main__.py
```

Output files are written to:

- `dist/visverity` (Linux/macOS)
- `dist/visverity.exe` (Windows)

Optional: for easier debugging during packaging, remove `--onefile` to produce a folder-based build in `dist/`.

### Logging

Application, worker, and extension diagnostics are logged at INFO by default to
the platform-specific application-data directory under `logs/`. Logs are UTF-8
JSON Lines, with a separate file family per process/session, rotating at 10 MB
with five backups. Inactive sessions are pruned on startup/shutdown by age
(14 days), count (ten sessions), and total size (256 MB). Live-session file locks
protect running instances. The previous debug-trace flags and callbacks have been removed.

Enable debug logging and optional console output:

```bash
python -m visverity --log-level DEBUG --log-console
```

File logging remains enabled with or without a console. `--log-console` mirrors
logs to stderr when available; missing, closed, or disconnected console streams
do not interrupt file logging or extension sinks. Console availability depends
on packaging and launch method, not on PySide6 itself.

Enable detailed logging for a specific component without changing the global level:

```bash
python -m visverity --log-component visverity.sam=DEBUG
VISVERITY_LOG_LEVEL=DEBUG python -m visverity
```

### Reporting A Bug

Open **File > Settings > Diagnostics** to toggle persistent debug logging,
open the logs folder, or export a local diagnostics ZIP. Explicit CLI/environment
log levels override the saved preference at startup. Component overrides remain
independent of the global debug toggle.

Choose **Export Diagnostics** and select a destination. Export runs in the
background and does not upload anything. The ZIP contains recent sanitized logs,
application/OS/Python/Qt/package versions, loaded ONNX execution providers, and
approved extension metadata. It does not collect project files, images,
annotations, prompts, environment variables, or machine/user names.

Native crash traces are excluded by default. Selecting **Include sanitized native
crash traces** requires confirmation; only sanitized stack/header lines are
included, never the raw files. Review any archive before sharing: automatic
redaction cannot guarantee that arbitrary free-text diagnostics contain no
sensitive information.

Export limits are twenty files, 2 MB per file and 20 MB total log payload, plus
a manifest capped at 1 MB. Malformed or partially written records are skipped.
Existing destination archives are replaced atomically only after export succeeds.

### Exception And Crash Capture

Capture is installed before `QApplication` construction. Unhandled Python and
thread exceptions retain tracebacks, and Qt messages use the shared logging
system. Fatal Qt messages flush pending diagnostics and are written synchronously
before Qt aborts. Capture restores the previous hooks on normal shutdown.

Supported native faults use `faulthandler` with a separate
`crash-PID-SESSION.log` file when an existing native handler is not already active.
These raw stack traces can contain identifying paths; use the sanitized opt-in
export rather than sharing raw files. Native crash capture is best effort, not a guarantee
for every driver fault or forced process termination. Fatal/unhandled capture
bypasses extension sinks to avoid running extension code during failure handling.

Installer and Oxen diagnostics now use shared logging. Oxen worker stdout remains
reserved for its JSON protocol; stderr carries diagnostics captured by the parent.

SAM loading logs exceptions, CPU fallback failures, unexpected worker exits,
and timeouts rather than every loading step. Inference worker
diagnostics travel over stderr into the application log without affecting the
stdout control protocol.

On macOS, CoreML compiled models are cached under
`~/Library/Application Support/DabblingBadgerLLC/VisVerity/inference/runtimes/onnx/models/coreml/`,
alongside the downloaded SAM model data. Cache namespaces change when the model
or its external weights change, ONNX Runtime is upgraded, or the CoreML model
format, compute-unit selection, or static-shape requirement changes. Old cache
entries are not automatically deleted.

SAM3's loading indicator on macOS explains that the first load may take several
minutes while the model is compiled for CoreML execution. The model-load deadline
is five minutes; worker startup retains its separate 15-second deadline.
For failures, open **File > Settings > Diagnostics > Open Logs Folder**.
Timeout diagnostics include the worker state and recent stderr. CPU retry occurs
only after an initialization exception, not while the native call is still running.

### Extension Diagnostics

The host binds extension identity automatically. Use standard logging levels,
`exception()` inside an exception handler, and scalar structured fields:

```python
diagnostics = context.services.diagnostics
diagnostics.logger.info("Analysis started", extra={"fields": {"job_id": "analysis-1"}})
diagnostics.set_level("DEBUG", component="visverity.extensions.visverity.pro")
remove_sink = diagnostics.register_sink(on_log_event)
remove_provider = diagnostics.register_provider("version", lambda: {"version": "1.0"})
# Only after user approval, from a background worker:
diagnostics.export_bundle(destination)
```

Sinks receive immutable, sanitized events on the logging thread. They must return
promptly and must not access Qt widgets directly. A failing sink is disabled;
call the returned cleanup function to unregister it. Providers return small
dictionaries of scalar metadata and are called only on explicit export, in its
background worker. They must return promptly and must not access Qt widgets.
The host includes the extension's optional `version` attribute in the manifest,
or `unknown` when absent.

Provider export accepts `version`, `status`, `code`, `enabled`, `available`,
`count`, `duration_ms`, and fields ending in `_version`, `_count`, or `_enabled`.
String values must be short alphanumeric/version tokens, not arbitrary text.
Other fields are omitted. Registrations are limited to 32 providers and exported
contributions to 256 KB total. Unregister providers/sinks with their returned
cleanup functions when no longer needed. No automatic upload is implemented.

Do not log project contents, prompts, images, masks, credentials, or identifying
paths. Baseline redaction is defense in depth, not a guarantee that arbitrary
user text is safe. Pro sinks must not upload logs without explicit user consent.



## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```