# simplylabel

Cross platform computer vision labeling tool.

## Development setup

Install in editable mode so the CLI command is available:

```bash
/home/jonathan/.pyenv/versions/3.13.3/bin/python -m pip install -e .
```

## Run

Start the desktop app:

```bash
simplylabel
```

### Debug Tracing

Enable trace logging for development with a CLI flag:

```bash
python -m simplylabel --debug-trace
```

You can also control this with an environment variable:

```bash
SIMPLYLABEL_DEBUG_TRACE=1 python -m simplylabel
```

## Current status

- Loads the main application window from `src/simplylabel/ui/main_window.ui`
- Package entry point is wired to `simplylabel.app:main`

## Loading the Qt Widgets Designer

```bash
$(find $VIRTUAL_ENV -type f -executable -name "designer" | head -n 1)
```