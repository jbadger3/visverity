from PySide6.QtWidgets import (
    QDialog, QFormLayout, QLineEdit,
    QDialogButtonBox, QVBoxLayout
)

class OxenUserConfigInputDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Enter Details")
        
        # 1. Force the dialog to be modal
        self.setModal(True)
        
        # 2. Create the form fields
        self.name_input = QLineEdit(self)
        self.name_input.setPlaceholderText("Your Name")
        
        self.email_input = QLineEdit(self)
        self.email_input.setPlaceholderText("youremail@example.com")
        
        # 3. Arrange fields in a form layout
        form_layout = QFormLayout()
        form_layout.addRow("Name:", self.name_input)
        form_layout.addRow("Email:", self.email_input)
        
        # 4. Add standard OK and Cancel buttons
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        
        # 5. Assemble the final layout
        main_layout = QVBoxLayout(self)
        main_layout.addLayout(form_layout)
        main_layout.addWidget(self.button_box)

    def get_data(self):
        """Helper method to return the entered data."""
        return self.name_input.text().strip(), self.email_input.text().strip()