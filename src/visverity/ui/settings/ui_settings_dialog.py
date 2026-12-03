# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'settings_dialog.ui'
##
## Created by: Qt User Interface Compiler version 6.12.0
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
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QRadioButton, QScrollArea,
    QSizePolicy, QSlider, QSpacerItem, QSpinBox,
    QSplitter, QStackedWidget, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget)

class Ui_SettingsDialog(object):
    def setupUi(self, SettingsDialog):
        if not SettingsDialog.objectName():
            SettingsDialog.setObjectName(u"SettingsDialog")
        SettingsDialog.resize(1056, 540)
        SettingsDialog.setMinimumSize(QSize(936, 380))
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
        QTreeWidgetItem(__qtreewidgetitem1)
        QTreeWidgetItem(self.categoryTree)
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

        self.bboxBorderWidthLayout = QHBoxLayout()
        self.bboxBorderWidthLayout.setObjectName(u"bboxBorderWidthLayout")
        self.bboxBorderWidthLabel = QLabel(self.displayContents)
        self.bboxBorderWidthLabel.setObjectName(u"bboxBorderWidthLabel")

        self.bboxBorderWidthLayout.addWidget(self.bboxBorderWidthLabel)

        self.bboxBorderWidthSpinBox = QDoubleSpinBox(self.displayContents)
        self.bboxBorderWidthSpinBox.setObjectName(u"bboxBorderWidthSpinBox")
        self.bboxBorderWidthSpinBox.setKeyboardTracking(False)
        self.bboxBorderWidthSpinBox.setDecimals(1)
        self.bboxBorderWidthSpinBox.setMinimum(0.500000000000000)
        self.bboxBorderWidthSpinBox.setMaximum(4.000000000000000)
        self.bboxBorderWidthSpinBox.setSingleStep(0.500000000000000)

        self.bboxBorderWidthLayout.addWidget(self.bboxBorderWidthSpinBox)

        self.resetBboxBorderWidthButton = QToolButton(self.displayContents)
        self.resetBboxBorderWidthButton.setObjectName(u"resetBboxBorderWidthButton")

        self.bboxBorderWidthLayout.addWidget(self.resetBboxBorderWidthButton)


        self.displayLayout.addLayout(self.bboxBorderWidthLayout)

        self.maskBordersLayout = QHBoxLayout()
        self.maskBordersLayout.setObjectName(u"maskBordersLayout")
        self.showMaskBordersCheckBox = QCheckBox(self.displayContents)
        self.showMaskBordersCheckBox.setObjectName(u"showMaskBordersCheckBox")

        self.maskBordersLayout.addWidget(self.showMaskBordersCheckBox)

        self.resetMaskBordersButton = QToolButton(self.displayContents)
        self.resetMaskBordersButton.setObjectName(u"resetMaskBordersButton")

        self.maskBordersLayout.addWidget(self.resetMaskBordersButton)


        self.displayLayout.addLayout(self.maskBordersLayout)

        self.maskBorderWidthLayout = QHBoxLayout()
        self.maskBorderWidthLayout.setObjectName(u"maskBorderWidthLayout")
        self.maskBorderWidthLabel = QLabel(self.displayContents)
        self.maskBorderWidthLabel.setObjectName(u"maskBorderWidthLabel")

        self.maskBorderWidthLayout.addWidget(self.maskBorderWidthLabel)

        self.maskBorderWidthSpinBox = QDoubleSpinBox(self.displayContents)
        self.maskBorderWidthSpinBox.setObjectName(u"maskBorderWidthSpinBox")
        self.maskBorderWidthSpinBox.setKeyboardTracking(False)
        self.maskBorderWidthSpinBox.setDecimals(1)
        self.maskBorderWidthSpinBox.setMinimum(1.000000000000000)
        self.maskBorderWidthSpinBox.setMaximum(8.000000000000000)
        self.maskBorderWidthSpinBox.setSingleStep(0.500000000000000)

        self.maskBorderWidthLayout.addWidget(self.maskBorderWidthSpinBox)

        self.resetMaskBorderWidthButton = QToolButton(self.displayContents)
        self.resetMaskBorderWidthButton.setObjectName(u"resetMaskBorderWidthButton")

        self.maskBorderWidthLayout.addWidget(self.resetMaskBorderWidthButton)


        self.displayLayout.addLayout(self.maskBorderWidthLayout)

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
        self.paletteLayout = QGridLayout(self.paletteOptions)
        self.paletteLayout.setObjectName(u"paletteLayout")
        self.paletteLayout.setContentsMargins(0, 0, 0, 0)
        self.glasbeyRadioButton = QRadioButton(self.paletteOptions)
        self.glasbeyRadioButton.setObjectName(u"glasbeyRadioButton")

        self.paletteLayout.addWidget(self.glasbeyRadioButton, 0, 0, 1, 1)

        self.glasbeyPreview = QLabel(self.paletteOptions)
        self.glasbeyPreview.setObjectName(u"glasbeyPreview")

        self.paletteLayout.addWidget(self.glasbeyPreview, 0, 1, 1, 1)

        self.glasbeyCoolRadioButton = QRadioButton(self.paletteOptions)
        self.glasbeyCoolRadioButton.setObjectName(u"glasbeyCoolRadioButton")

        self.paletteLayout.addWidget(self.glasbeyCoolRadioButton, 1, 0, 1, 1)

        self.glasbeyCoolPreview = QLabel(self.paletteOptions)
        self.glasbeyCoolPreview.setObjectName(u"glasbeyCoolPreview")

        self.paletteLayout.addWidget(self.glasbeyCoolPreview, 1, 1, 1, 1)

        self.glasbeyWarmRadioButton = QRadioButton(self.paletteOptions)
        self.glasbeyWarmRadioButton.setObjectName(u"glasbeyWarmRadioButton")

        self.paletteLayout.addWidget(self.glasbeyWarmRadioButton, 2, 0, 1, 1)

        self.glasbeyWarmPreview = QLabel(self.paletteOptions)
        self.glasbeyWarmPreview.setObjectName(u"glasbeyWarmPreview")

        self.paletteLayout.addWidget(self.glasbeyWarmPreview, 2, 1, 1, 1)

        self.glasbeyDarkRadioButton = QRadioButton(self.paletteOptions)
        self.glasbeyDarkRadioButton.setObjectName(u"glasbeyDarkRadioButton")

        self.paletteLayout.addWidget(self.glasbeyDarkRadioButton, 3, 0, 1, 1)

        self.glasbeyDarkPreview = QLabel(self.paletteOptions)
        self.glasbeyDarkPreview.setObjectName(u"glasbeyDarkPreview")

        self.paletteLayout.addWidget(self.glasbeyDarkPreview, 3, 1, 1, 1)

        self.glasbeyLightRadioButton = QRadioButton(self.paletteOptions)
        self.glasbeyLightRadioButton.setObjectName(u"glasbeyLightRadioButton")

        self.paletteLayout.addWidget(self.glasbeyLightRadioButton, 4, 0, 1, 1)

        self.glasbeyLightPreview = QLabel(self.paletteOptions)
        self.glasbeyLightPreview.setObjectName(u"glasbeyLightPreview")

        self.paletteLayout.addWidget(self.glasbeyLightPreview, 4, 1, 1, 1)


        self.displayLayout.addWidget(self.paletteOptions)

        self.mapClassesToPaletteButton = QPushButton(self.displayContents)
        self.mapClassesToPaletteButton.setObjectName(u"mapClassesToPaletteButton")
        self.mapClassesToPaletteButton.setEnabled(False)
        self.mapClassesToPaletteButton.setAutoDefault(False)

        self.displayLayout.addWidget(self.mapClassesToPaletteButton, 0, Qt.AlignLeft)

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
        self.oxenGeneralPage = QWidget()
        self.oxenGeneralPage.setObjectName(u"oxenGeneralPage")
        self.oxenGeneralLayout = QVBoxLayout(self.oxenGeneralPage)
        self.oxenGeneralLayout.setSpacing(20)
        self.oxenGeneralLayout.setObjectName(u"oxenGeneralLayout")
        self.oxenGeneralLayout.setContentsMargins(24, 9, -1, -1)
        self.oxenGeneralHeading = QLabel(self.oxenGeneralPage)
        self.oxenGeneralHeading.setObjectName(u"oxenGeneralHeading")
        self.oxenGeneralHeading.setFont(font)

        self.oxenGeneralLayout.addWidget(self.oxenGeneralHeading)

        self.versionNewDatasetsLayout = QHBoxLayout()
        self.versionNewDatasetsLayout.setObjectName(u"versionNewDatasetsLayout")
        self.versionNewDatasetsUsingOxenCheckBox = QCheckBox(self.oxenGeneralPage)
        self.versionNewDatasetsUsingOxenCheckBox.setObjectName(u"versionNewDatasetsUsingOxenCheckBox")

        self.versionNewDatasetsLayout.addWidget(self.versionNewDatasetsUsingOxenCheckBox)

        self.resetVersionNewDatasetsUsingOxenButton = QToolButton(self.oxenGeneralPage)
        self.resetVersionNewDatasetsUsingOxenButton.setObjectName(u"resetVersionNewDatasetsUsingOxenButton")

        self.versionNewDatasetsLayout.addWidget(self.resetVersionNewDatasetsUsingOxenButton)


        self.oxenGeneralLayout.addLayout(self.versionNewDatasetsLayout)

        self.oxenGeneralSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.oxenGeneralLayout.addItem(self.oxenGeneralSpacer)

        self.settingsPages.addWidget(self.oxenGeneralPage)
        self.diagnosticsPage = QWidget()
        self.diagnosticsPage.setObjectName(u"diagnosticsPage")
        self.diagnosticsLayout = QVBoxLayout(self.diagnosticsPage)
        self.diagnosticsLayout.setSpacing(20)
        self.diagnosticsLayout.setObjectName(u"diagnosticsLayout")
        self.diagnosticsLayout.setContentsMargins(24, 9, -1, -1)
        self.diagnosticsHeading = QLabel(self.diagnosticsPage)
        self.diagnosticsHeading.setObjectName(u"diagnosticsHeading")
        self.diagnosticsHeading.setFont(font)

        self.diagnosticsLayout.addWidget(self.diagnosticsHeading)

        self.debugLoggingLayout = QHBoxLayout()
        self.debugLoggingLayout.setObjectName(u"debugLoggingLayout")
        self.debugLoggingCheckBox = QCheckBox(self.diagnosticsPage)
        self.debugLoggingCheckBox.setObjectName(u"debugLoggingCheckBox")

        self.debugLoggingLayout.addWidget(self.debugLoggingCheckBox)

        self.resetDebugLoggingButton = QToolButton(self.diagnosticsPage)
        self.resetDebugLoggingButton.setObjectName(u"resetDebugLoggingButton")

        self.debugLoggingLayout.addWidget(self.resetDebugLoggingButton)


        self.diagnosticsLayout.addLayout(self.debugLoggingLayout)

        self.openLogsButton = QPushButton(self.diagnosticsPage)
        self.openLogsButton.setObjectName(u"openLogsButton")
        self.openLogsButton.setAutoDefault(False)

        self.diagnosticsLayout.addWidget(self.openLogsButton)

        self.includeCrashTracesCheckBox = QCheckBox(self.diagnosticsPage)
        self.includeCrashTracesCheckBox.setObjectName(u"includeCrashTracesCheckBox")

        self.diagnosticsLayout.addWidget(self.includeCrashTracesCheckBox)

        self.exportDiagnosticsButton = QPushButton(self.diagnosticsPage)
        self.exportDiagnosticsButton.setObjectName(u"exportDiagnosticsButton")
        self.exportDiagnosticsButton.setAutoDefault(False)

        self.diagnosticsLayout.addWidget(self.exportDiagnosticsButton)

        self.diagnosticsStatusLabel = QLabel(self.diagnosticsPage)
        self.diagnosticsStatusLabel.setObjectName(u"diagnosticsStatusLabel")
        self.diagnosticsStatusLabel.setWordWrap(True)

        self.diagnosticsLayout.addWidget(self.diagnosticsStatusLabel)

        self.diagnosticsSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.diagnosticsLayout.addItem(self.diagnosticsSpacer)

        self.settingsPages.addWidget(self.diagnosticsPage)
        self.settingsSplitter.addWidget(self.settingsPages)

        self.dialogLayout.addWidget(self.settingsSplitter)

        self.buttonBox = QDialogButtonBox(SettingsDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setStandardButtons(QDialogButtonBox.Close)

        self.dialogLayout.addWidget(self.buttonBox)

#if QT_CONFIG(shortcut)
        self.opacityLabel.setBuddy(self.markerOpacitySpinBox)
        self.bboxBorderWidthLabel.setBuddy(self.bboxBorderWidthSpinBox)
        self.maskBorderWidthLabel.setBuddy(self.maskBorderWidthSpinBox)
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
        QWidget.setTabOrder(self.resetOpacityButton, self.bboxBorderWidthSpinBox)
        QWidget.setTabOrder(self.bboxBorderWidthSpinBox, self.resetBboxBorderWidthButton)
        QWidget.setTabOrder(self.resetBboxBorderWidthButton, self.showMaskBordersCheckBox)
        QWidget.setTabOrder(self.showMaskBordersCheckBox, self.resetMaskBordersButton)
        QWidget.setTabOrder(self.resetMaskBordersButton, self.maskBorderWidthSpinBox)
        QWidget.setTabOrder(self.maskBorderWidthSpinBox, self.resetMaskBorderWidthButton)
        QWidget.setTabOrder(self.resetMaskBorderWidthButton, self.brushSizeSpinBox)
        QWidget.setTabOrder(self.brushSizeSpinBox, self.resetBrushSizeButton)
        QWidget.setTabOrder(self.resetBrushSizeButton, self.eraserSizeSpinBox)
        QWidget.setTabOrder(self.eraserSizeSpinBox, self.resetEraserSizeButton)
        QWidget.setTabOrder(self.resetEraserSizeButton, self.glasbeyRadioButton)
        QWidget.setTabOrder(self.glasbeyRadioButton, self.glasbeyCoolRadioButton)
        QWidget.setTabOrder(self.glasbeyCoolRadioButton, self.glasbeyWarmRadioButton)
        QWidget.setTabOrder(self.glasbeyWarmRadioButton, self.glasbeyDarkRadioButton)
        QWidget.setTabOrder(self.glasbeyDarkRadioButton, self.glasbeyLightRadioButton)
        QWidget.setTabOrder(self.glasbeyLightRadioButton, self.mapClassesToPaletteButton)
        QWidget.setTabOrder(self.mapClassesToPaletteButton, self.resetPaletteButton)
        QWidget.setTabOrder(self.resetPaletteButton, self.onnxRadioButton)
        QWidget.setTabOrder(self.onnxRadioButton, self.pytorchRadioButton)
        QWidget.setTabOrder(self.pytorchRadioButton, self.resetBackendButton)
        QWidget.setTabOrder(self.resetBackendButton, self.versionNewDatasetsUsingOxenCheckBox)
        QWidget.setTabOrder(self.versionNewDatasetsUsingOxenCheckBox, self.resetVersionNewDatasetsUsingOxenButton)
        QWidget.setTabOrder(self.resetVersionNewDatasetsUsingOxenButton, self.debugLoggingCheckBox)
        QWidget.setTabOrder(self.debugLoggingCheckBox, self.resetDebugLoggingButton)
        QWidget.setTabOrder(self.resetDebugLoggingButton, self.openLogsButton)
        QWidget.setTabOrder(self.openLogsButton, self.includeCrashTracesCheckBox)
        QWidget.setTabOrder(self.includeCrashTracesCheckBox, self.exportDiagnosticsButton)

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
        ___qtreewidgetitem7 = ___qtreewidgetitem5.child(1)
        ___qtreewidgetitem7.setText(0, QCoreApplication.translate("SettingsDialog", u"General", None))
        ___qtreewidgetitem8 = self.categoryTree.topLevelItem(3)
        ___qtreewidgetitem8.setText(0, QCoreApplication.translate("SettingsDialog", u"Diagnostics", None))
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
        self.bboxBorderWidthLabel.setText(QCoreApplication.translate("SettingsDialog", u"Bounding-box border width", None))
        self.bboxBorderWidthSpinBox.setSuffix(QCoreApplication.translate("SettingsDialog", u" px", None))
        self.resetBboxBorderWidthButton.setText("")
        self.showMaskBordersCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Show mask borders", None))
        self.resetMaskBordersButton.setText("")
        self.maskBorderWidthLabel.setText(QCoreApplication.translate("SettingsDialog", u"Mask border width", None))
        self.maskBorderWidthSpinBox.setSuffix(QCoreApplication.translate("SettingsDialog", u" px", None))
        self.resetMaskBorderWidthButton.setText("")
        self.colorPaletteLabel.setText(QCoreApplication.translate("SettingsDialog", u"Color Palette", None))
        self.resetPaletteButton.setText("")
        self.glasbeyRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"Glasbey", None))
        self.glasbeyPreview.setText("")
        self.glasbeyCoolRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"Glasbey Cool", None))
        self.glasbeyCoolPreview.setText("")
        self.glasbeyWarmRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"Glasbey Warm", None))
        self.glasbeyWarmPreview.setText("")
        self.glasbeyDarkRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"Glasbey Dark", None))
        self.glasbeyDarkPreview.setText("")
        self.glasbeyLightRadioButton.setText(QCoreApplication.translate("SettingsDialog", u"Glasbey Light", None))
        self.glasbeyLightPreview.setText("")
        self.mapClassesToPaletteButton.setText(QCoreApplication.translate("SettingsDialog", u"Map classes to palette", None))
#if QT_CONFIG(tooltip)
        self.mapClassesToPaletteButton.setToolTip(QCoreApplication.translate("SettingsDialog", u"Replace all current class colors, including custom colors, with the selected palette.", None))
#endif // QT_CONFIG(tooltip)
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
        self.oxenGeneralHeading.setText(QCoreApplication.translate("SettingsDialog", u"Oxen", None))
        self.versionNewDatasetsUsingOxenCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Version new datasets using Oxen", None))
        self.resetVersionNewDatasetsUsingOxenButton.setText("")
        self.diagnosticsHeading.setText(QCoreApplication.translate("SettingsDialog", u"Diagnostics", None))
        self.debugLoggingCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Debug logging", None))
        self.resetDebugLoggingButton.setText("")
        self.openLogsButton.setText(QCoreApplication.translate("SettingsDialog", u"Open Logs Folder", None))
        self.includeCrashTracesCheckBox.setText(QCoreApplication.translate("SettingsDialog", u"Include sanitized native crash traces", None))
        self.exportDiagnosticsButton.setText(QCoreApplication.translate("SettingsDialog", u"Export Diagnostics", None))
        self.diagnosticsStatusLabel.setText("")
    # retranslateUi

