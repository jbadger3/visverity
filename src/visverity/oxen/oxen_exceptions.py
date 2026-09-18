class OxenException(Exception):
    """Base class for Oxen-related exceptions."""
    def __init__(self, title: str, user_message: str, technical_details: str = ""):
        super().__init__(user_message)
        self.title = title
        self.user_message = user_message
        self.technical_details = technical_details

class OxenInitializationError(OxenException):
    def __init__(self, repo_path: str, reason: str):
        super().__init__(
            title="Oxen Repository Initialization Failed",
            user_message=(
                f"Could not set up an Oxen repository at '{repo_path}'."
            ),
            technical_details=reason,
    )

class OxenRepoNotSetError(OxenException):
    def __init__(self):
        super().__init__(
            title="Oxen Repository Not Set",
            user_message="The Oxen repository has not been initialized or set.",
            technical_details="Attempted to access the Oxen repository before it was set."
        )

class OxenNoUserConfiguredError(OxenException):
    def __init__(self):
        super().__init__(
            title="Oxen No User Configured",
            user_message="No Oxen user is currently configured.",
            technical_details="Attempted to access the Oxen user configuration before it was set."
        )