# VisVerity

Cross platform computer vision labeling tool.

## Development setup

Install in editable mode so the CLI command is available:

```bash
python -m pip install -e .
```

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