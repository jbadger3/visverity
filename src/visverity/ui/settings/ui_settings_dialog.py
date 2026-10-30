# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'settings_dialog.ui'
##
## Created by: Qt User Interface Compiler version 6.11.0
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QCheckBox,
    QDialog, QDialogButtonBox, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QRadioButton,
    QScrollArea, QSizePolicy, QSlider, QSpacerItem,
    QSpinBox, QSplitter, QStackedWidget, QToolButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

class Ui_SettingsDialog(object):
    def setupUi(self, SettingsDialog):
        if not SettingsDialog.objectName():
            SettingsDialog.setObjectName(u"SettingsDialog")
        SettingsDialog.resize(800, 540)
        SettingsDialog.setMinimumSize(QSize(620, 380))
        SettingsDialog.setModal(True)
        self.dialogLayout = QVBoxLayout(SettingsDialog)
        self.dialogLayout.setSpacing(12)
        self.dialogLayout.setObjectName(u"dialogLayout")
        self.dialogLayout.setContentsMargins(16, 16, 16, 16)
        self.settingsSplitter = QSplitter(SettingsDialog)
        self.settingsSplitter.setObjectName(u"settingsSplitter")
        self.settingsSplitter.setOrientation(Qt.Horizontal)
        self.settingsSplitter.setChildrenCollapsible(False)
        self.categoryTree = QTreeWidget(self.settingsSplitter)
        __qtreewidgetitem = QTreeWidgetItem(self.categoryTree)
        QTreeWidgetItem(__qtreewidgetitem)
        QTreeWidgetItem(__qtreewidgetitem)
        QTreeWidgetItem(self.categoryTree)
        __qtreewidgetitem1 = QTreeWidgetItem(self.categoryTree)
        QTreeWidgetItem(__qtreewidgetitem1)
        self.categoryTree.setObjectName(u"categoryTree")
        self.categoryTree.setMinimumSize(QSize(170, 0))
        self.categoryTree.setFrameShape(QFrame.NoFrame)
        self.categoryTree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.categoryTree.setHeaderHidden(True)
        self.settingsSplitter.addWidget(self.categoryTree)
        self.settingsPages = QStackedWidget(self.settingsSplitter)
        self.settingsPages.setObjectName(u"settingsPages")
        self.displayPage = QWidget()
        self.displayPage.setObjectName(u"displayPage")
        self.displayPageLayout = QVBoxLayout(self.displayPage)
        self.displayPageLayout.setObjectName(u"displayPageLayout")
        self.displayPageLayout.setContentsMargins(12, 0, 0, 0)
        self.displayScrollArea = QScrollArea(self.displayPage)
        self.displayScrollArea.setObjectName(u"displayScrollArea")
        self.displayScrollArea.setFrameShape(QFrame.NoFrame)
        self.displayScrollArea.setWidgetResizable(True)
        self.displayContents = QWidget()
        self.displayContents.setObjectName(u"displayContents")
        self.displayLayout = QVBoxLayout(self.displayContents)
        self.displayLayout.setSpacing(20)
        self.displayLayout.setObjectName(u"displayLayout")
        self.displayHeading = QLabel(self.displayContents)
        self.displayHeading.setObjectName(u"displayHeading")
        font = QFont()
        font.setPointSize(14)
        font.setBold(True)
        self.displayHeading.setFont(font)
        self.displayHeading.setWordWrap(True)

        self.displayLayout.addWidget(self.displayHeading)

        self.classNamesLayout = QHBoxLayout()
        self.classNamesLayout.setObjectName(u"classNamesLayout")
        self.showClassNamesCheckBox = QCheckBox(self.displayContents)
        self.showClassNamesCheckBox.setObjectName(u"showClassNamesCheckBox")

        self.classNamesLayout.addWidget(self.showClassNamesCheckBox)

        self.resetClassNamesButton = QToolButton(self.displayContents)
        self.resetClassNamesButton.setObjectName(u"resetClassNamesButton")

        self.classNamesLayout.addWidget(self.resetClassNamesButton)


        self.displayLayout.addLayout(self.classNamesLayout)

        self.annotationIdsLayout = QHBoxLayout()
        self.annotationIdsLayout.setObjectName(u"annotationIdsLayout")
        self.showAnnotationIdsCheckBox = QCheckBox(self.displayContents)
        self.showAnnotationIdsCheckBox.setObjectName(u"showAnnotationIdsCheckBox")

        self.annotationIdsLayout.addWidget(self.showAnnotationIdsCheckBox)

        self.resetAnnotationIdsButton = QToolButton(self.displayContents)
        self.resetAnnotationIdsButton.setObjectName(u"resetAnnotationIdsButton")

        self.annotationIdsLayout.addWidget(self.resetAnnotationIdsButton)


        self.displayLayout.addLayout(self.annotationIdsLayout)

        self.opacityLabel = QLabel(self.displayContents)
        self.opacityLabel.setObjectName(u"opacityLabel")

        self.displayLayout.addWidget(self.opacityLabel)

        self.opacityLayout = QHBoxLayout()
        self.opacityLayout.setObjectName(u"opacityLayout")
        self.markerOpacitySlider = QSlider(self.displayContents)
        self.markerOpacitySlider.setObjectName(u"markerOpacitySlider")
        self.markerOpacitySlider.setMaximum(99)
        self.markerOpacitySlider.setOrientation(Qt.Horizontal)

        self.opacityLayout.addWidget(self.markerOpacitySlider)

        self.markerOpacitySpinBox = QSpinBox(self.displayContents)
        self.markerOpacitySpinBox.setObjectName(u"markerOpacitySpinBox")
        self.markerOpacitySpinBox.setKeyboardTracking(False)
        self.markerOpacitySpinBox.setMaximum(99)

        self.opacityLayout.addWidget(self.markerOpacitySpinBox)

        self.resetOpacityButton = QToolButton(self.displayContents)
        self.resetOpacityButton.setObjectName(u"resetOpacityButton")

        self.opacityLayout.addWidget(self.resetOpacityButton)


        self.displayLayout.addLayout(self.opacityLayout)

        self.paletteHeaderLayout = QHBoxLayout()
        self.paletteHeaderLayout.setObjectName(u"paletteHeaderLayout")
        self.colorPaletteLabel = QLabel(self.displayContents)
        self.colorPaletteLabel.setObjectName(u"colorPaletteLabel")

        self.paletteHeaderLayout.addWidget(self.colorPaletteLabel)

        self.resetPaletteButton = QToolButton(self.displayContents)
        self.resetPaletteButton.setObjectName(u"resetPaletteButton")

        self.paletteHeaderLayout.addWidget(self.resetPaletteButton)


        self.displayLayout.addLayout(self.paletteHeaderLayout)

        self.paletteOptions = QWidget(self.displayContents)
        self.paletteOptions.setObjectName(u"paletteOptions")
        self.paletteLayout = QVBoxLayout(self.paletteOptions)
        self.paletteLayout.setObjectName(u"paletteLayout")
        self.paletteLayout.setContentsMargins(0, 0, 0, 0)
        self.glasbyRadioButton = QRadioButton(self.paletteOptions)
        self.glasbyRadioButton.setObjectName(u"glasbyRadioButton")

        self.paletteLayout.addWidget(self.glasbyRadioButton)

        self.glasbyCoolRadioButton = QRadioButton(self.paletteOptions)
        self.glasbyCoolRadioButton.setObjectName(u"glasbyCoolRadioButton")

        self.paletteLayout.addWidget(self.glasbyCoolRadioButton)

        self.glasbyWarmRadioButton = QRadioButton(self.paletteOptions)
        self.glasbyWarmRadioButton.setObjectName(u"glasbyWarmRadioButton")

        self.paletteLayout.addWidget(self.glasbyWarmRadioButton)

        self.glasbyDarkRadioButton = QRadioButton(self.paletteOptions)
        self.glasbyDarkRadioButton.setObjectName(u"glasbyDarkRadioButton")

        self.paletteLayout.addWidget(self.glasbyDarkRadioButton)

        self.glasbyLightRadioButton = QRadioButton(self.paletteOptions)
        self.glasbyLightRadioButton.setObjectName(u"glasbyLightRadioButton")

        self.paletteLayout.addWidget(self.glasbyLightRadioButton)


        self.displayLayout.addWidget(self.paletteOptions)

        self.displaySpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.displayLayout.addItem(self.displaySpacer)

        self.displayScrollArea.setWidget(self.displayContents)

        self.displayPageLayout.addWidget(self.displayScrollArea)

        self.settingsPages.addWidget(self.displayPage)
        self.toolsPage = QWidget()
        self.toolsPage.setObjectName(u"toolsPage")
        self.toolsPageLayout = QVBoxLayout(self.toolsPage)
        self.toolsPageLayout.setObjectName(u"toolsPageLayout")
        self.toolsPageLayout.setContentsMargins(12, 0, 0, 0)
        self.toolsScrollArea = QScrollArea(self.toolsPage)
        self.toolsScrollArea.setObjectName(u"toolsScrollArea")
        self.toolsScrollArea.setFrameShape(QFrame.NoFrame)
        self.toolsScrollArea.setWidgetResizable(True)
        self.toolsContents = QWidget()
        self.toolsContents.setObjectName(u"toolsContents")
        self.toolsLayout = QVBoxLayout(self.toolsContents)
        self.toolsLayout.setSpacing(20)
        self.toolsLayout.setObjectName(u"toolsLayout")
        self.toolsHeading = QLabel(self.toolsContents)
        self.toolsHeading.setObjectName(u"toolsHeading")
        self.toolsHeading.setFont(font)
        self.toolsHeading.setWordWrap(True)

        self.toolsLayout.addWidget(self.toolsHeading)

        self.toolsForm = QFormLayout()
        self.toolsForm.setObjectName(u"toolsForm")
        self.toolsForm.setVerticalSpacing(20)
        self.brushSizeLabel = QLabel(self.toolsContents)
        self.brushSizeLabel.setObjectName(u"brushSizeLabel")

        self.toolsForm.setWidget(0, QFormLayout.ItemRole.LabelRole, self.brushSizeLabel)

        self.brushSizeLayout = QHBoxLayout()
        self.brushSizeLayout.setObjectName(u"brushSizeLayout")
        self.brushSizeSpinBox = QSpinBox(self.toolsContents)
        self.brushSizeSpinBox.setObjectName(u"brushSizeSpinBox")
        self.brushSizeSpinBox.setKeyboardTracking(False)
        self.brushSizeSpinBox.setMinimum(1)
        self.brushSizeSpinBox.setMaximum(120)

        self.brushSizeLayout.addWidget(self.brushSizeSpinBox)

        self.resetBrushSizeButton = QToolButton(self.toolsContents)
        self.resetBrushSizeButton.setObjectName(u"resetBrushSizeButton")

        self.brushSizeLayout.addWidget(self.resetBrushSizeButton)


        self.toolsForm.setLayout(0, QFormLayout.ItemRole.FieldRole, self.brushSizeLayout)

        self.eraserSizeLabel = QLabel(self.toolsContents)
        self.eraserSizeLabel.setObjectName(u"eraserSizeLabel")

        self.toolsForm.setWidget(1, QFormLayout.ItemRole.LabelRole, self.eraserSizeLabel)

        self.eraserSizeLayout = QHBoxLayout()
        self.eraserSizeLayout.setObjectName(u"eraserSizeLayout")
        self.eraserSizeSpinBox = QSpinBox(self.toolsContents)
        self.eraserSizeSpinBox.setObjectName(u"eraserSizeSpinBox")
        self.eraserSizeSpinBox.setKeyboardTracking(False)
        self.eraserSizeSpinBox.setMinimum(1)
        self.eraserSizeSpinBox.setMaximum(120)

        self.eraserSizeLayout.addWidget(self.eraserSizeSpinBox)

        self.resetEraserSizeButton = QToolButton(self.toolsContents)
        self.resetEraserSizeButton.setObjectName(u"resetEraserSizeButton")

        self.eraserSizeLayout.addWidget(self.resetEraserSizeButton)


        self.toolsForm.setLayout(1, QFormLayout.ItemRole.FieldRole, self.eraserSizeLayout)


        self.toolsLayout.addLayout(self.toolsForm)

        self.toolsSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.toolsLayout.addItem(self.toolsSpacer)

        self.toolsScrollArea.setWidget(self.toolsContents)

        self.toolsPageLayout.addWidget(self.toolsScrollArea)

        self.settingsPages.addWidget(self.toolsPage)
        self.backendPage = QWidget()
        self.backendPage.setObjectName(u"backendPage")
        self.backendPageLayout = QVBoxLayout(self.backendPage)
        self.backendPageLayout.setObjectName(u"backendPageLayout")
        self.backendPageLayout.setContentsMargins(12, 0, 0, 0)
        self.backendScrollArea = QScrollArea(self.backendPage)
        self.backendScrollArea.setObjectName(u"backendScrollArea")
        self.backendScrollArea.setFrameShape(QFrame.NoFrame)
        self.backendScrollArea.setWidgetResizable(True)
        self.backendContents = QWidget()
        self.backendContents.setObjectName(u"backendContents")
        self.backendLayout = QVBoxLayout(self.backendContents)
        self.backendLayout.setSpacing(20)
        self.backendLayout.setObjectName(u"backendLayout")
        self.backendHeaderLayout = QHBoxLayout()
        self.backendHeaderLayout.setObjectName(u"backendHeaderLayout")
        self.backendHeading = QLabel(self.backendContents)
        self.backendHeading.setObjectName(u"backendHeading")
        self.backendHeading.setFont(font)

        self.backendHeaderLayout.addWidget(self.backendHeading)

        self.resetBackendButton = QToolButton(self.backendContents)
        self.resetBackendButton.setObjectName(u"resetBackendButton")

        self.backendHeaderLayout.addWidget(self.resetBackendButton)


        self.backendLayout.addLayout(self.backendHeaderLayout)

        self.onnxRadioButton = QRadioButton(self.backendContents)
        self.onnxRadioButton.setObjectName(u"onnxRadioButton")

        self.backendLayout.addWidget(self.onnxRadioButton)

        self.pytorchRadioButton = QRadioButton(self.backendContents)
        self.pytorchRadioButton.setObjectName(u"pytorchRadioButton")

        self.backendLayout.addWidget(self.pytorchRadioButton)

        self.backendSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.backendLayout.addItem(self.backendSpacer)

        self.backendScrollArea.setWidget(self.backendContents)

        self.backendPageLayout.addWidget(self.backendScrollArea)

        self.settingsPages.addWidget(self.backendPage)
        self.oxenUserPage = QWidget()
        self.oxenUserPage.setObjectName(u"oxenUserPage")
        self.oxenUserLayout = QVBoxLayout(self.oxenUserPage)
        self.oxenUserLayout.setObjectName(u"oxenUserLayout")
        self.oxenUserLayout.setContentsMargins(24, 9, -1, -1)
        self.oxenUserHeading = QLabel(self.oxenUserPage)
        self.oxenUserHeading.setObjectName(u"oxenUserHeading")
        self.oxenUserHeading.setFont(font)
        self.oxenUserHeading.setWordWrap(True)

        self.oxenUserLayout.addWidget(self.oxenUserHeading)

        self.oxenUserSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.oxenUserLayout.addItem(self.oxenUserSpacer)

        self.settingsPages.addWidget(self.oxenUserPage)
        self.settingsSplitter.addWidget(self.settingsPages)

        self.dialogLayout.addWidget(self.settingsSplitter)

        self.buttonBox = QDialogButtonBox(SettingsDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Close)

        self.dialogLayout.addWidget(self.buttonBox)

#if QT_CONFIG(shortcut)
        self.opacityLabel.setBuddy(self.markerOpacitySpinBox)
        self.brushSizeLabel.setBuddy(self.brushSizeSpinBox)
        self.eraserSizeLabel.setBuddy(self.eraserSizeSpinBox)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.categoryTree, self.showClassNamesCheckBox)
        QWidget.setTabOrder(self.showClassNamesCheckBox, self.resetClassNamesButton)
        QWidget.setTabOrder(self.resetClassNamesButton, self.showAnnotationIdsCheckBox)
        QWidget.setTabOrder(self.showAnnotationIdsCheckBox, self.resetAnnotationIdsButton)
        QWidget.setTabOrder(self.resetAnnotationIdsButton, self.markerOpacitySlider)
        QWidget.setTabOrder(self.markerOpacitySlider, self.markerOpacitySpinBox)
        QWidget.setTabOrder(self.markerOpacitySpinBox, self.resetOpacityButton)
        QWidget.setTabOrder(self.resetOpacityButton, self.brushSizeSpinBox)
        QWidget.setTabOrder(self.brushSizeSpinBox, self.resetBrushSizeButton)
        QWidget.setTabOrder(self.resetBrushSizeButton, self.eraserSizeSpinBox)
        QWidget.setTabOrder(self.eraserSizeSpinBox, self.resetEraserSizeButton)
        QWidget.setTabOrder(self.resetEraserSizeButton, self.glasbyRadioButton)
        QWidget.setTabOrder(self.glasbyRadioButton, self.glasbyCoolRadioButton)
        QWidget.setTabOrder(self.glasbyCoolRadioButton, self.glasbyWarmRadioButton)
        QWidget.setTabOrder(self.glasbyWarmRadioButton, self.glasbyDarkRadioButton)
        QWidget.setTabOrder(self.glasbyDarkRadioButton, self.glasbyLightRadioButton)
        QWidget.setTabOrder(self.glasbyLightRadioButton, self.resetPaletteButton)
        QWidget.setTabOrder(self.resetPaletteButton, self.onnxRadioButton)
        QWidget.setTabOrder(self.onnxRadioButton, self.pytorchRadioButton)
        QWidget.setTabOrder(self.pytorchRadioButton, self.resetBackendButton)

        self.retranslateUi(SettingsDialog)

        QMetaObject.connectSlotsByName(SettingsDialog)
    # setupUi

    def retranslateUi(self, SettingsDialog):
        SettingsDialog.setWindowTitle(QCoreApplication.translate("SettingsDialog", u"Settings", None))
        ___qtreewidgetitem = self.categoryTree.headerItem()
        ___qtreewidgetitem.setText(0, QCoreApplication.translate("SettingsDialog", u"Category", None))

        __sortingEnabled = self.categoryTree.isSortingEnabled()
        self.categoryTree.setSortingEnabled(False)
        ___qtreewidgetitem1 = self.categoryTree.topLevelItem(0)
        ___qtreewidgetitem1.setText(0, QCoreApplication.translate("SettingsDialog", u"Annotation", None))
        ___qtreewidgetitem2 = ___qtreewidgetitem1.child(0)
        ___qtreewidgetitem2.setText(0, QCoreApplication.translate("SettingsDialog", u"Display", None))
        ___qtreewidgetitem3 = ___qtreewidgetitem1.child(1)
        ___qtreewidgetitem3.setText(0, QCoreApplication.translate("SettingsDialog", u"Tools", None))
        ___qtreewidgetitem4 = self.categoryTree.topLevelItem(1)
        ___qtreewidgetitem4.setText(0, QCoreApplication.translate("SettingsDialog", u"Backend", None))
        ___qtreewidgetitem5 = self.categoryTree.topLevelItem(2)
        ___qtreewidgetitem5.setText(0, QCoreApplication.translate("SettingsDialog", u"Oxen", None))
        ___qtreewidgetitem6 = ___qtreewidgetitem5.child(0)
        ___qtreewidgetitem6.setText(0, QCoreApplication.translate("SettingsDialog", u"User", None))
        self.categoryTree.setSortingEnabled(__sortingEnabled)

#if QT_CONFIG(accessibility)
        self.categoryTree.setAccessibleName(QCoreApplication.translate("SettingsDialog", u"Settings categories", None))
#endif // QT_CONFIG(accessibility)
        self.displayHeading.setText(QCoreApplication.translate("SettingsDialog", u"Annotation Display", None))
        self.showClassNamesCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Show class names", None))
        self.resetClassNamesButton.setText("")
        self.showAnnotationIdsCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Show annotation IDs", None))
        self.resetAnnotationIdsButton.setText("")
        self.opacityLabel.setText(QCoreApplication.translate("SettingsDialog", u"Marker opacity", None))
#if QT_CONFIG(accessibility)
        self.markerOpacitySlider.setAccessibleName(QCoreApplication.translate("SettingsDialog", u"Marker opacity", None))
#endif // QT_CONFIG(accessibility)
        self.markerOpacitySpinBox.setSuffix(QCoreApplication.translate("SettingsDialog", u"%", None))
        self.resetOpacityButton.setText("")
        self.colorPaletteLabel.setText(QCoreApplication.translate("SettingsDialog", u"Color Pallet", None))
        self.resetPaletteButton.setText("")
        self.glasbyRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"glasby", None))
        self.glasbyCoolRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"glasby-cool", None))
        self.glasbyWarmRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"glasby-warm", None))
        self.glasbyDarkRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"glasby-dark", None))
        self.glasbyLightRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"glasby-light", None))
        self.toolsHeading.setText(QCoreApplication.translate("SettingsDialog", u"Annotation Tools", None))
        self.brushSizeLabel.setText(QCoreApplication.translate("SettingsDialog", u"Brush size", None))
        self.brushSizeSpinBox.setSuffix(QCoreApplication.translate("SettingsDialog", u" px", None))
        self.resetBrushSizeButton.setText("")
        self.eraserSizeLabel.setText(QCoreApplication.translate("SettingsDialog", u"Eraser size", None))
        self.eraserSizeSpinBox.setSuffix(QCoreApplication.translate("SettingsDialog", u" px", None))
        self.resetEraserSizeButton.setText("")
        self.backendHeading.setText(QCoreApplication.translate("SettingsDialog", u"Backend", None))
        self.resetBackendButton.setText("")
        self.onnxRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"ONNX", None))
        self.pytorchRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"PyTorch", None))
        self.oxenUserHeading.setText(QCoreApplication.translate("SettingsDialog", u"Oxen User", None))
    # retranslateUi
