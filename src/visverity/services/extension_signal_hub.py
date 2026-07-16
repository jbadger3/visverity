from PySide6.QtCore import QObject, Signal

class ExtensionSignalHub(QObject):
    """Central hub for extension signals."""

    # Signal emitted when an extension requests to replace the current image annotations with new ones.
    requestReplaceImageAnnotations = Signal(object)  # list[dict[str, Any]] 
    
    def __init__(self, parent=None):
        super().__init__(parent)