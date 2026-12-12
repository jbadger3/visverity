# Extension API usage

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