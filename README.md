# VisVerity

Cross platform computer vision labeling tool.

## Development setup

Install in editable mode with the development tools so the CLI command and
test dependencies are available:

```bash
python -m pip install -e ".[dev]"
```

Run tests with `python -m pytest`. Some Oxen integration tests create commits
and require an Oxen user name and email; configure these in VisVerity when
creating or opening a project before running those tests.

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
			on_triggered=lambda: context.services.log_message("Example clicked"),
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

## Regenerate Qt resources

Rebuild the generated Qt resource module after changing `src/visverity/resources/resources.qrc`
or any referenced icon files:

```bash
pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

This compiles the `.qrc` manifest into Python so Qt can resolve bundled paths like
`:/icons/undo.svg` at runtime.

For UI changes run the following to regenerate the main_window.py file.

```bash
pyside6-uic src/visverity/ui/main_window/main_window.ui -o src/visverity/ui/main_window/main_window.py
```

## Run

Start the desktop app:

```bash
visverity
```

When creating or opening a project for the first time, VisVerity prompts for
an Oxen user name and email if they have not already been configured. These
are used to identify commits; an Oxen account is not required for local work.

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

Run these commands from the project root using the Python environment you want
to build with. On macOS, install the Xcode command line tools first. The current
macOS configuration targets macOS 15 or newer and builds for the host
architecture only (Apple Silicon when built on an Apple Silicon Mac).

Install the app and Briefcase:

```bash
python -m pip install -e ".[build]"
```

Generate the platform application icons from `assets/icon.svg` and rebuild the
Qt resources. These commands regenerate files in `src/visverity/resources/`:

```bash
python scripts/generate_app_icons.py
pyside6-rcc src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

If `pyside6-rcc` is not on your PATH, use the executable in the selected Python
environment (on macOS/Linux):

```bash
"$(python -c 'import sysconfig; print(sysconfig.get_path("scripts"))')/pyside6-rcc" src/visverity/resources/resources.qrc -o src/visverity/resources/resources_rc.py
```

Create the app once, then build it with the current source, dependencies, and
icons:

```bash
python -m briefcase create
python -m briefcase build -r --update-resources
python -m briefcase run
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

### Debug Tracing

Enable trace logging for development with a CLI flag:

```bash
python -m visverity --debug-trace
```

You can also control this with an environment variable:

```bash
VISVERITY_DEBUG_TRACE=1 python -m visverity
```

## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```