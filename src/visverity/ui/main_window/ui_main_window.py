# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'main_window.ui'
##
## Created by: Qt User Interface Compiler version 6.11.0
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QAction, QBrush, QColor, QConicalGradient,
    QCursor, QFont, QFontDatabase, QGradient,
    QIcon, QImage, QKeySequence, QLinearGradient,
    QPainter, QPalette, QPixmap, QRadialGradient,
    QTransform)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDockWidget,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMenuBar,
    QPushButton, QRadioButton, QSizePolicy, QSlider,
    QSpacerItem, QStatusBar, QTabWidget, QToolButton,
    QVBoxLayout, QWidget)

from visverity.oxen.oxen_controller import OxenController
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView
from visverity.ui.main_window.annotations_dock_controller import AnnotationsDockController
from visverity.ui.main_window.media_dock_controller import MediaDockController
from visverity.ui.main_window.sam_dock_controller import SamDockController
from visverity.ui.main_window.sam_tableview_controller import SamTableViewController
from visverity.ui.main_window.toolbar_controller import ToolbarController
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.classes_tableview_controller import ClassesTableViewController
from visverity.ui.main_window.view_controllers.media_view_widget_controller import MediaViewWidgetController

class Ui_MainWindow(object):
    def setupUi(self, MainWindow):
        if not MainWindow.objectName():
            MainWindow.setObjectName(u"MainWindow")
        MainWindow.resize(1070, 813)
        MainWindow.setStyleSheet(u"/* ==================================================================== */\n"
"/* MODERN LIGHT SLATE THEME                                             */\n"
"/* ==================================================================== */\n"
"\n"
"/* --- Global & Main Window Layout --- */\n"
"QMainWindow {\n"
"    background-color: #f1f3f5; /* Light slate background */\n"
"}\n"
"\n"
"/* --- Splitters / Separator Lines between Panels --- */\n"
"QMainWindow::separator {\n"
"    background-color: #cbd5e1; /* Subtle border line between sections */\n"
"    width: 3px;                 /* Visible spacing thickness */\n"
"    height: 3px;\n"
"}\n"
"\n"
"QMainWindow::separator:hover {\n"
"    background-color: #3b82f6; /* Accent blue glow when dragging panels */\n"
"}\n"
"\n"
"/* --- Dock Widgets --- */\n"
"QDockWidget {\n"
"    color: #1e293b;            /* Deep charcoal text */\n"
"    font-size: 14px;\n"
"    font-weight: 500;\n"
"}\n"
"\n"
"/* The structural wrapper inside the dock */\n"
"QDockWidget > QWidget {\n"
"    "
                        "background-color: #ffffff; /* Clean white interior workspace */\n"
"    border: 1px solid #e2e8f0; /* Crisp outer edge border */\n"
"    border-radius: 6px;        /* Smooth modern corners */\n"
"}\n"
"\n"
"/* --- Standard Controls Inside Docks --- */\n"
"/* Text inputs, dropdowns, buttons */\n"
"QLineEdit, QComboBox, QSpinBox {\n"
"    background-color: #f8fafc;\n"
"    border: 1px solid #cbd5e1;\n"
"    border-radius: 4px;\n"
"    padding: 4px 8px;\n"
"    color: #1e293b;\n"
"}\n"
"\n"
"QLineEdit:focus, QComboBox:focus, QSpinBox:focus {\n"
"    border: 1px solid #3b82f6; /* Modern blue focus ring */\n"
"    background-color: #ffffff;\n"
"}\n"
"\n"
"QPushButton {\n"
"    background-color: #e2e8f0;\n"
"    color: #334155;\n"
"    border: 1px solid #cbd5e1;\n"
"    border-radius: 4px;\n"
"    padding: 5px 12px;\n"
"    font-weight: 500;\n"
"}\n"
"\n"
"QPushButton:hover {\n"
"    background-color: #cbd5e1;\n"
"}\n"
"\n"
"QPushButton:pressed {\n"
"    background-color: #94a3b8;\n"
"}\n"
"\n"
"*:focus {\n"
"    bo"
                        "rder: 2px solid #FF5500;\n"
"    background-color: #FFF8F5;\n"
"}\n"
"\n"
"QAbstractItemView:focus {\n"
"    border: 2px solid #FF5500;\n"
"    background-color: transparent;\n"
"}")
        MainWindow.setDockOptions(QMainWindow.DockOption.AllowTabbedDocks|QMainWindow.DockOption.AnimatedDocks)
        self.actionQuit = QAction(MainWindow)
        self.actionQuit.setObjectName(u"actionQuit")
        self.actionImport = QAction(MainWindow)
        self.actionImport.setObjectName(u"actionImport")
        self.actionNew = QAction(MainWindow)
        self.actionNew.setObjectName(u"actionNew")
        self.actionOpen = QAction(MainWindow)
        self.actionOpen.setObjectName(u"actionOpen")
        self.actionOpen_Recent = QAction(MainWindow)
        self.actionOpen_Recent.setObjectName(u"actionOpen_Recent")
        self.actionUndo = QAction(MainWindow)
        self.actionUndo.setObjectName(u"actionUndo")
        self.actionRedo = QAction(MainWindow)
        self.actionRedo.setObjectName(u"actionRedo")
        self.actionModePan = QAction(MainWindow)
        self.actionModePan.setObjectName(u"actionModePan")
        self.actionModePan.setCheckable(True)
        self.actionModePan.setChecked(True)
        self.actionModeSelect = QAction(MainWindow)
        self.actionModeSelect.setObjectName(u"actionModeSelect")
        self.actionModeSelect.setCheckable(True)
        self.actionModeBBox = QAction(MainWindow)
        self.actionModeBBox.setObjectName(u"actionModeBBox")
        self.actionModeBBox.setCheckable(True)
        self.actionModePoint = QAction(MainWindow)
        self.actionModePoint.setObjectName(u"actionModePoint")
        self.actionModePoint.setCheckable(True)
        self.actionModePolygon = QAction(MainWindow)
        self.actionModePolygon.setObjectName(u"actionModePolygon")
        self.actionModePolygon.setCheckable(True)
        self.actionModeBrush = QAction(MainWindow)
        self.actionModeBrush.setObjectName(u"actionModeBrush")
        self.actionModeBrush.setCheckable(True)
        self.actionModeEraser = QAction(MainWindow)
        self.actionModeEraser.setObjectName(u"actionModeEraser")
        self.actionModeEraser.setCheckable(True)
        self.actionModeSAM = QAction(MainWindow)
        self.actionModeSAM.setObjectName(u"actionModeSAM")
        self.actionModeSAM.setCheckable(True)
        self.actionExport = QAction(MainWindow)
        self.actionExport.setObjectName(u"actionExport")
        self.actionClose_project = QAction(MainWindow)
        self.actionClose_project.setObjectName(u"actionClose_project")
        self.actionShowAnnotations = QAction(MainWindow)
        self.actionShowAnnotations.setObjectName(u"actionShowAnnotations")
        self.actionShowAnnotations.setCheckable(True)
        self.actionShowAnnotations.setChecked(True)
        self.actionShowClasses = QAction(MainWindow)
        self.actionShowClasses.setObjectName(u"actionShowClasses")
        self.actionShowClasses.setCheckable(True)
        self.actionShowClasses.setChecked(True)
        self.actionShowMedia = QAction(MainWindow)
        self.actionShowMedia.setObjectName(u"actionShowMedia")
        self.actionShowMedia.setCheckable(True)
        self.actionShowMedia.setChecked(True)
        self.actionShowSAM = QAction(MainWindow)
        self.actionShowSAM.setObjectName(u"actionShowSAM")
        self.actionShowSAM.setCheckable(True)
        self.actionShowSAM.setChecked(True)
        self.actionTIDE = QAction(MainWindow)
        self.actionTIDE.setObjectName(u"actionTIDE")
        self.actionImage_Quality_Assessment = QAction(MainWindow)
        self.actionImage_Quality_Assessment.setObjectName(u"actionImage_Quality_Assessment")
        self.centralwidget = QWidget(MainWindow)
        self.centralwidget.setObjectName(u"centralwidget")
        self.verticalLayout = QVBoxLayout(self.centralwidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.annotationView = AnnotationView(self.centralwidget)
        self.annotationView.setObjectName(u"annotationView")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(2)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.annotationView.sizePolicy().hasHeightForWidth())
        self.annotationView.setSizePolicy(sizePolicy)

        self.verticalLayout.addWidget(self.annotationView)

        MainWindow.setCentralWidget(self.centralwidget)
        self.menubar = QMenuBar(MainWindow)
        self.menubar.setObjectName(u"menubar")
        self.menubar.setGeometry(QRect(0, 0, 1070, 22))
        self.menuFile = QMenu(self.menubar)
        self.menuFile.setObjectName(u"menuFile")
        self.menuEdit = QMenu(self.menubar)
        self.menuEdit.setObjectName(u"menuEdit")
        self.menuHelp = QMenu(self.menubar)
        self.menuHelp.setObjectName(u"menuHelp")
        self.menuTools = QMenu(self.menubar)
        self.menuTools.setObjectName(u"menuTools")
        self.menuModel_performance = QMenu(self.menuTools)
        self.menuModel_performance.setObjectName(u"menuModel_performance")
        self.menuView = QMenu(self.menubar)
        self.menuView.setObjectName(u"menuView")
        self.menuOxen = QMenu(self.menubar)
        self.menuOxen.setObjectName(u"menuOxen")
        MainWindow.setMenuBar(self.menubar)
        self.statusbar = QStatusBar(MainWindow)
        self.statusbar.setObjectName(u"statusbar")
        MainWindow.setStatusBar(self.statusbar)
        self.toolBarController = ToolbarController(MainWindow)
        self.toolBarController.setObjectName(u"toolBarController")
        self.toolBarController.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        MainWindow.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolBarController)
        self.annotationsDockController = AnnotationsDockController(MainWindow)
        self.annotationsDockController.setObjectName(u"annotationsDockController")
        font = QFont()
        font.setWeight(QFont.Medium)
        self.annotationsDockController.setFont(font)
        self.annotationsDockController.setDockLocation(Qt.DockWidgetArea.RightDockWidgetArea)
        self.dockWidgetContents = QWidget()
        self.dockWidgetContents.setObjectName(u"dockWidgetContents")
        self.verticalLayout_4 = QVBoxLayout(self.dockWidgetContents)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.annotationsGroupBox = QGroupBox(self.dockWidgetContents)
        self.annotationsGroupBox.setObjectName(u"annotationsGroupBox")
        font1 = QFont()
        font1.setBold(False)
        self.annotationsGroupBox.setFont(font1)
        self.annotationsGroupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_5 = QVBoxLayout(self.annotationsGroupBox)
        self.verticalLayout_5.setObjectName(u"verticalLayout_5")
        self.annotationsTableViewController = AnnotationTableViewController(self.annotationsGroupBox)
        self.annotationsTableViewController.setObjectName(u"annotationsTableViewController")
        self.annotationsTableViewController.horizontalHeader().setCascadingSectionResizes(False)

        self.verticalLayout_5.addWidget(self.annotationsTableViewController)

        self.showClassNamesCheckBox = QCheckBox(self.annotationsGroupBox)
        self.showClassNamesCheckBox.setObjectName(u"showClassNamesCheckBox")
        self.showClassNamesCheckBox.setChecked(True)

        self.verticalLayout_5.addWidget(self.showClassNamesCheckBox)

        self.showAnnoIdsCheckBox = QCheckBox(self.annotationsGroupBox)
        self.showAnnoIdsCheckBox.setObjectName(u"showAnnoIdsCheckBox")

        self.verticalLayout_5.addWidget(self.showAnnoIdsCheckBox)

        self.label = QLabel(self.annotationsGroupBox)
        self.label.setObjectName(u"label")

        self.verticalLayout_5.addWidget(self.label)

        self.markerOpacitySlider = QSlider(self.annotationsGroupBox)
        self.markerOpacitySlider.setObjectName(u"markerOpacitySlider")
        self.markerOpacitySlider.setMaximum(99)
        self.markerOpacitySlider.setValue(80)
        self.markerOpacitySlider.setOrientation(Qt.Orientation.Horizontal)

        self.verticalLayout_5.addWidget(self.markerOpacitySlider)

        self.annotationButtonsLayout = QHBoxLayout()
        self.annotationButtonsLayout.setObjectName(u"annotationButtonsLayout")
        self.showAllAnnotationsButton = QPushButton(self.annotationsGroupBox)
        self.showAllAnnotationsButton.setObjectName(u"showAllAnnotationsButton")

        self.annotationButtonsLayout.addWidget(self.showAllAnnotationsButton)

        self.hideAllAnnotationsButton = QPushButton(self.annotationsGroupBox)
        self.hideAllAnnotationsButton.setObjectName(u"hideAllAnnotationsButton")

        self.annotationButtonsLayout.addWidget(self.hideAllAnnotationsButton)

        self.changeAnnotationClassButton = QPushButton(self.annotationsGroupBox)
        self.changeAnnotationClassButton.setObjectName(u"changeAnnotationClassButton")

        self.annotationButtonsLayout.addWidget(self.changeAnnotationClassButton)


        self.verticalLayout_5.addLayout(self.annotationButtonsLayout)


        self.verticalLayout_4.addWidget(self.annotationsGroupBox)

        self.annotationsDockController.setWidget(self.dockWidgetContents)
        MainWindow.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.annotationsDockController)
        self.classesDockWidget = QDockWidget(MainWindow)
        self.classesDockWidget.setObjectName(u"classesDockWidget")
        self.classesDockWidget.setDockLocation(Qt.DockWidgetArea.LeftDockWidgetArea)
        self.dockWidgetContents_2 = QWidget()
        self.dockWidgetContents_2.setObjectName(u"dockWidgetContents_2")
        self.verticalLayout_7 = QVBoxLayout(self.dockWidgetContents_2)
        self.verticalLayout_7.setObjectName(u"verticalLayout_7")
        self.classesGroupBox = QGroupBox(self.dockWidgetContents_2)
        self.classesGroupBox.setObjectName(u"classesGroupBox")
        self.classesGroupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_2 = QVBoxLayout(self.classesGroupBox)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.classesTableViewController = ClassesTableViewController(self.classesGroupBox)
        self.classesTableViewController.setObjectName(u"classesTableViewController")

        self.verticalLayout_2.addWidget(self.classesTableViewController)

        self.classesButtonsLayout = QHBoxLayout()
        self.classesButtonsLayout.setObjectName(u"classesButtonsLayout")
        self.addClassButton = QPushButton(self.classesGroupBox)
        self.addClassButton.setObjectName(u"addClassButton")

        self.classesButtonsLayout.addWidget(self.addClassButton)

        self.removeClassButton = QPushButton(self.classesGroupBox)
        self.removeClassButton.setObjectName(u"removeClassButton")

        self.classesButtonsLayout.addWidget(self.removeClassButton)

        self.classesButtonsSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.classesButtonsLayout.addItem(self.classesButtonsSpacer)


        self.verticalLayout_2.addLayout(self.classesButtonsLayout)


        self.verticalLayout_7.addWidget(self.classesGroupBox)

        self.classesDockWidget.setWidget(self.dockWidgetContents_2)
        MainWindow.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.classesDockWidget)
        self.mediaDockWidget = MediaDockController(MainWindow)
        self.mediaDockWidget.setObjectName(u"mediaDockWidget")
        self.dockWidgetContents_3 = QWidget()
        self.dockWidgetContents_3.setObjectName(u"dockWidgetContents_3")
        self.verticalLayout_8 = QVBoxLayout(self.dockWidgetContents_3)
        self.verticalLayout_8.setObjectName(u"verticalLayout_8")
        self.mediaTabWidget = QTabWidget(self.dockWidgetContents_3)
        self.mediaTabWidget.setObjectName(u"mediaTabWidget")
        self.mediaTabWidget.setTabsClosable(False)
        self.mediaTabWidget.setMovable(False)
        self.mediaViewWidgetController = MediaViewWidgetController()
        self.mediaViewWidgetController.setObjectName(u"mediaViewWidgetController")
        self.mediaTabWidget.addTab(self.mediaViewWidgetController, "")
        self.oxenController = OxenController()
        self.oxenController.setObjectName(u"oxenController")
        self.mediaTabWidget.addTab(self.oxenController, "")

        self.verticalLayout_8.addWidget(self.mediaTabWidget)

        self.mediaDockWidget.setWidget(self.dockWidgetContents_3)
        MainWindow.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.mediaDockWidget)
        self.samDockController = SamDockController(MainWindow)
        self.samDockController.setObjectName(u"samDockController")
        self.dockWidgetContents_4 = QWidget()
        self.dockWidgetContents_4.setObjectName(u"dockWidgetContents_4")
        self.verticalLayout_6 = QVBoxLayout(self.dockWidgetContents_4)
        self.verticalLayout_6.setObjectName(u"verticalLayout_6")
        self.samGroupBox = QGroupBox(self.dockWidgetContents_4)
        self.samGroupBox.setObjectName(u"samGroupBox")
        self.samGroupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_9 = QVBoxLayout(self.samGroupBox)
        self.verticalLayout_9.setObjectName(u"verticalLayout_9")
        self.samModelLayout = QHBoxLayout()
        self.samModelLayout.setObjectName(u"samModelLayout")
        self.samModelLabel = QLabel(self.samGroupBox)
        self.samModelLabel.setObjectName(u"samModelLabel")

        self.samModelLayout.addWidget(self.samModelLabel)

        self.samModelComboBox = QComboBox(self.samGroupBox)
        self.samModelComboBox.setObjectName(u"samModelComboBox")
        self.samModelComboBox.setMinimumSize(QSize(160, 0))

        self.samModelLayout.addWidget(self.samModelComboBox)

        self.horizontalSpacer_3 = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.samModelLayout.addItem(self.horizontalSpacer_3)


        self.verticalLayout_9.addLayout(self.samModelLayout)

        self.samModeButtonsLayout = QHBoxLayout()
        self.samModeButtonsLayout.setSpacing(6)
        self.samModeButtonsLayout.setObjectName(u"samModeButtonsLayout")
        self.samModeButtonsLayout.setContentsMargins(4, -1, 4, -1)
        self.samPointModeButton = QToolButton(self.samGroupBox)
        self.samPointModeButton.setObjectName(u"samPointModeButton")
        self.samPointModeButton.setCheckable(True)
        self.samPointModeButton.setChecked(True)

        self.samModeButtonsLayout.addWidget(self.samPointModeButton)

        self.samBoxModeButton = QToolButton(self.samGroupBox)
        self.samBoxModeButton.setObjectName(u"samBoxModeButton")
        self.samBoxModeButton.setCheckable(True)

        self.samModeButtonsLayout.addWidget(self.samBoxModeButton)

        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.samModeButtonsLayout.addItem(self.horizontalSpacer)


        self.verticalLayout_9.addLayout(self.samModeButtonsLayout)

        self.samPointLabelLayout = QHBoxLayout()
        self.samPointLabelLayout.setSpacing(4)
        self.samPointLabelLayout.setObjectName(u"samPointLabelLayout")
        self.samPointLabelLayout.setContentsMargins(4, 0, 4, 0)
        self.samPointPosRadio = QRadioButton(self.samGroupBox)
        self.samPointPosRadio.setObjectName(u"samPointPosRadio")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.samPointPosRadio.sizePolicy().hasHeightForWidth())
        self.samPointPosRadio.setSizePolicy(sizePolicy1)
        self.samPointPosRadio.setChecked(True)

        self.samPointLabelLayout.addWidget(self.samPointPosRadio)

        self.samPointNegRadio = QRadioButton(self.samGroupBox)
        self.samPointNegRadio.setObjectName(u"samPointNegRadio")

        self.samPointLabelLayout.addWidget(self.samPointNegRadio)

        self.horizontalSpacer_2 = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.samPointLabelLayout.addItem(self.horizontalSpacer_2)


        self.verticalLayout_9.addLayout(self.samPointLabelLayout)

        self.samPromptLineEdit = QLineEdit(self.samGroupBox)
        self.samPromptLineEdit.setObjectName(u"samPromptLineEdit")
        self.samPromptLineEdit.setMinimumSize(QSize(0, 0))

        self.verticalLayout_9.addWidget(self.samPromptLineEdit)

        self.samScoreThresholdLabel = QLabel(self.samGroupBox)
        self.samScoreThresholdLabel.setObjectName(u"samScoreThresholdLabel")

        self.verticalLayout_9.addWidget(self.samScoreThresholdLabel)

        self.samScoreThresholdHorizontalSlider = QSlider(self.samGroupBox)
        self.samScoreThresholdHorizontalSlider.setObjectName(u"samScoreThresholdHorizontalSlider")
        self.samScoreThresholdHorizontalSlider.setMaximum(100)
        self.samScoreThresholdHorizontalSlider.setPageStep(11)
        self.samScoreThresholdHorizontalSlider.setValue(50)
        self.samScoreThresholdHorizontalSlider.setOrientation(Qt.Orientation.Horizontal)
        self.samScoreThresholdHorizontalSlider.setTickPosition(QSlider.TickPosition.TicksAbove)
        self.samScoreThresholdHorizontalSlider.setTickInterval(10)

        self.verticalLayout_9.addWidget(self.samScoreThresholdHorizontalSlider)

        self.samTableViewController = SamTableViewController(self.samGroupBox)
        self.samTableViewController.setObjectName(u"samTableViewController")

        self.verticalLayout_9.addWidget(self.samTableViewController)

        self.horizontalLayout = QHBoxLayout()
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.acceptSamPushButton = QPushButton(self.samGroupBox)
        self.acceptSamPushButton.setObjectName(u"acceptSamPushButton")

        self.horizontalLayout.addWidget(self.acceptSamPushButton)

        self.selectAllSamPushButton = QPushButton(self.samGroupBox)
        self.selectAllSamPushButton.setObjectName(u"selectAllSamPushButton")

        self.horizontalLayout.addWidget(self.selectAllSamPushButton)

        self.deselectAllSamPushButton = QPushButton(self.samGroupBox)
        self.deselectAllSamPushButton.setObjectName(u"deselectAllSamPushButton")

        self.horizontalLayout.addWidget(self.deselectAllSamPushButton)

        self.horizontalSpacer_4 = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.horizontalSpacer_4)


        self.verticalLayout_9.addLayout(self.horizontalLayout)


        self.verticalLayout_6.addWidget(self.samGroupBox)

        self.samDockController.setWidget(self.dockWidgetContents_4)
        MainWindow.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.samDockController)

        self.menubar.addAction(self.menuFile.menuAction())
        self.menubar.addAction(self.menuEdit.menuAction())
        self.menubar.addAction(self.menuView.menuAction())
        self.menubar.addAction(self.menuOxen.menuAction())
        self.menubar.addAction(self.menuTools.menuAction())
        self.menubar.addAction(self.menuHelp.menuAction())
        self.menuFile.addAction(self.actionNew)
        self.menuFile.addAction(self.actionOpen)
        self.menuFile.addAction(self.actionOpen_Recent)
        self.menuFile.addAction(self.actionClose_project)
        self.menuFile.addAction(self.actionImport)
        self.menuFile.addAction(self.actionExport)
        self.menuFile.addAction(self.actionQuit)
        self.menuEdit.addAction(self.actionUndo)
        self.menuEdit.addAction(self.actionRedo)
        self.menuTools.addAction(self.menuModel_performance.menuAction())
        self.menuTools.addAction(self.actionImage_Quality_Assessment)
        self.menuModel_performance.addAction(self.actionTIDE)
        self.menuView.addAction(self.actionShowMedia)
        self.menuView.addAction(self.actionShowClasses)
        self.menuView.addAction(self.actionShowAnnotations)
        self.menuView.addAction(self.actionShowSAM)
        self.toolBarController.addAction(self.actionNew)
        self.toolBarController.addAction(self.actionOpen)
        self.toolBarController.addAction(self.actionUndo)
        self.toolBarController.addAction(self.actionRedo)
        self.toolBarController.addSeparator()
        self.toolBarController.addAction(self.actionModePan)
        self.toolBarController.addAction(self.actionModeSelect)
        self.toolBarController.addAction(self.actionModeBBox)
        self.toolBarController.addAction(self.actionModePoint)
        self.toolBarController.addAction(self.actionModePolygon)
        self.toolBarController.addAction(self.actionModeBrush)
        self.toolBarController.addAction(self.actionModeEraser)
        self.toolBarController.addAction(self.actionModeSAM)

        self.retranslateUi(MainWindow)
        self.actionShowAnnotations.toggled.connect(self.annotationsDockController.setVisible)
        self.annotationsDockController.visibilityChanged.connect(self.actionShowAnnotations.setChecked)
        self.actionShowClasses.toggled.connect(self.classesDockWidget.setVisible)
        self.classesDockWidget.visibilityChanged.connect(self.actionShowClasses.setChecked)
        self.actionShowMedia.toggled.connect(self.mediaDockWidget.setVisible)
        self.mediaDockWidget.visibilityChanged.connect(self.actionShowMedia.setChecked)
        self.actionShowSAM.toggled.connect(self.samDockController.setVisible)
        self.samDockController.visibilityChanged.connect(self.actionShowSAM.setChecked)

        QMetaObject.connectSlotsByName(MainWindow)
    # setupUi

    def retranslateUi(self, MainWindow):
        MainWindow.setWindowTitle(QCoreApplication.translate("MainWindow", u"Visverity", None))
        self.actionQuit.setText(QCoreApplication.translate("MainWindow", u"Quit", None))
#if QT_CONFIG(shortcut)
        self.actionQuit.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+Q", None))
#endif // QT_CONFIG(shortcut)
        self.actionImport.setText(QCoreApplication.translate("MainWindow", u"Import...", None))
#if QT_CONFIG(shortcut)
        self.actionImport.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+I", None))
#endif // QT_CONFIG(shortcut)
        self.actionNew.setText(QCoreApplication.translate("MainWindow", u"New...", None))
#if QT_CONFIG(shortcut)
        self.actionNew.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+N", None))
#endif // QT_CONFIG(shortcut)
        self.actionOpen.setText(QCoreApplication.translate("MainWindow", u"Open...", None))
#if QT_CONFIG(shortcut)
        self.actionOpen.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+O", None))
#endif // QT_CONFIG(shortcut)
        self.actionOpen_Recent.setText(QCoreApplication.translate("MainWindow", u"Open Recent", None))
        self.actionUndo.setText(QCoreApplication.translate("MainWindow", u"Undo", None))
#if QT_CONFIG(shortcut)
        self.actionUndo.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+Z", None))
#endif // QT_CONFIG(shortcut)
        self.actionRedo.setText(QCoreApplication.translate("MainWindow", u"Redo", None))
#if QT_CONFIG(shortcut)
        self.actionRedo.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+Shift+Z", None))
#endif // QT_CONFIG(shortcut)
        self.actionModePan.setText(QCoreApplication.translate("MainWindow", u"Pan", None))
#if QT_CONFIG(tooltip)
        self.actionModePan.setToolTip(QCoreApplication.translate("MainWindow", u"Pan / Hand (H)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModeSelect.setText(QCoreApplication.translate("MainWindow", u"Select", None))
#if QT_CONFIG(tooltip)
        self.actionModeSelect.setToolTip(QCoreApplication.translate("MainWindow", u"Select (V)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModeBBox.setText(QCoreApplication.translate("MainWindow", u"BBox", None))
#if QT_CONFIG(tooltip)
        self.actionModeBBox.setToolTip(QCoreApplication.translate("MainWindow", u"Bounding Box (R)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModePoint.setText(QCoreApplication.translate("MainWindow", u"Point", None))
#if QT_CONFIG(tooltip)
        self.actionModePoint.setToolTip(QCoreApplication.translate("MainWindow", u"Keypoint Skeleton (K) - K for Keypoint (CVAT and Label Studio standard).", None))
#endif // QT_CONFIG(tooltip)
        self.actionModePolygon.setText(QCoreApplication.translate("MainWindow", u"Polygon", None))
#if QT_CONFIG(tooltip)
        self.actionModePolygon.setToolTip(QCoreApplication.translate("MainWindow", u"Polygon (P)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModeBrush.setText(QCoreApplication.translate("MainWindow", u"Brush", None))
#if QT_CONFIG(tooltip)
        self.actionModeBrush.setToolTip(QCoreApplication.translate("MainWindow", u"Brush (B)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModeEraser.setText(QCoreApplication.translate("MainWindow", u"Eraser", None))
#if QT_CONFIG(tooltip)
        self.actionModeEraser.setToolTip(QCoreApplication.translate("MainWindow", u"Eraser (E)", None))
#endif // QT_CONFIG(tooltip)
        self.actionModeSAM.setText(QCoreApplication.translate("MainWindow", u"SAM", None))
#if QT_CONFIG(tooltip)
        self.actionModeSAM.setToolTip(QCoreApplication.translate("MainWindow", u"SAM (S)", None))
#endif // QT_CONFIG(tooltip)
        self.actionExport.setText(QCoreApplication.translate("MainWindow", u"Export...", None))
#if QT_CONFIG(shortcut)
        self.actionExport.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+E", None))
#endif // QT_CONFIG(shortcut)
        self.actionClose_project.setText(QCoreApplication.translate("MainWindow", u"Close project...", None))
#if QT_CONFIG(shortcut)
        self.actionClose_project.setShortcut(QCoreApplication.translate("MainWindow", u"Ctrl+C", None))
#endif // QT_CONFIG(shortcut)
        self.actionShowAnnotations.setText(QCoreApplication.translate("MainWindow", u"annotations", None))
        self.actionShowClasses.setText(QCoreApplication.translate("MainWindow", u"classes", None))
        self.actionShowMedia.setText(QCoreApplication.translate("MainWindow", u"media", None))
        self.actionShowSAM.setText(QCoreApplication.translate("MainWindow", u"SAM", None))
        self.actionTIDE.setText(QCoreApplication.translate("MainWindow", u"TIDE...", None))
        self.actionImage_Quality_Assessment.setText(QCoreApplication.translate("MainWindow", u"Image Quality Assessment", None))
        self.menuFile.setTitle(QCoreApplication.translate("MainWindow", u"&File", None))
        self.menuEdit.setTitle(QCoreApplication.translate("MainWindow", u"&Edit", None))
        self.menuHelp.setTitle(QCoreApplication.translate("MainWindow", u"&Help", None))
        self.menuTools.setTitle(QCoreApplication.translate("MainWindow", u"&Tools", None))
        self.menuModel_performance.setTitle(QCoreApplication.translate("MainWindow", u"Model performance", None))
        self.menuView.setTitle(QCoreApplication.translate("MainWindow", u"&View", None))
        self.menuOxen.setTitle(QCoreApplication.translate("MainWindow", u"&Oxen", None))
        self.toolBarController.setWindowTitle(QCoreApplication.translate("MainWindow", u"toolBar", None))
        self.annotationsDockController.setWindowTitle(QCoreApplication.translate("MainWindow", u"Annotations", None))
        self.annotationsGroupBox.setTitle("")
        self.showClassNamesCheckBox.setText(QCoreApplication.translate("MainWindow", u"Show class names", None))
        self.showAnnoIdsCheckBox.setText(QCoreApplication.translate("MainWindow", u"Show anno IDs", None))
        self.label.setText(QCoreApplication.translate("MainWindow", u"Marker Opacity", None))
        self.showAllAnnotationsButton.setText(QCoreApplication.translate("MainWindow", u"Show all", None))
        self.hideAllAnnotationsButton.setText(QCoreApplication.translate("MainWindow", u"Hide all", None))
        self.changeAnnotationClassButton.setText(QCoreApplication.translate("MainWindow", u"Change class", None))
        self.classesDockWidget.setWindowTitle(QCoreApplication.translate("MainWindow", u"Classes", None))
        self.classesGroupBox.setTitle("")
        self.addClassButton.setText(QCoreApplication.translate("MainWindow", u"+", None))
        self.removeClassButton.setText(QCoreApplication.translate("MainWindow", u"-", None))
        self.mediaDockWidget.setWindowTitle(QCoreApplication.translate("MainWindow", u"Media", None))
        self.mediaTabWidget.setTabText(self.mediaTabWidget.indexOf(self.mediaViewWidgetController), QCoreApplication.translate("MainWindow", u"Files", None))
        self.mediaTabWidget.setTabText(self.mediaTabWidget.indexOf(self.oxenController), QCoreApplication.translate("MainWindow", u"Oxen", None))
        self.samDockController.setWindowTitle(QCoreApplication.translate("MainWindow", u"SAM", None))
        self.samGroupBox.setTitle("")
        self.samModelLabel.setText(QCoreApplication.translate("MainWindow", u"Model:", None))
#if QT_CONFIG(tooltip)
        self.samPointModeButton.setToolTip(QCoreApplication.translate("MainWindow", u"SAM point prompt mode", None))
#endif // QT_CONFIG(tooltip)
        self.samPointModeButton.setText(QCoreApplication.translate("MainWindow", u"Point", None))
#if QT_CONFIG(tooltip)
        self.samBoxModeButton.setToolTip(QCoreApplication.translate("MainWindow", u"SAM box prompt mode", None))
#endif // QT_CONFIG(tooltip)
        self.samBoxModeButton.setText(QCoreApplication.translate("MainWindow", u"Box", None))
        self.samPointPosRadio.setText(QCoreApplication.translate("MainWindow", u"Pos", None))
        self.samPointNegRadio.setText(QCoreApplication.translate("MainWindow", u"Neg", None))
        self.samPromptLineEdit.setPlaceholderText(QCoreApplication.translate("MainWindow", u"Prompt (SAM 3)", None))
        self.samScoreThresholdLabel.setText(QCoreApplication.translate("MainWindow", u"Score Threshold", None))
        self.acceptSamPushButton.setText(QCoreApplication.translate("MainWindow", u"Accept", None))
        self.selectAllSamPushButton.setText(QCoreApplication.translate("MainWindow", u"Select all", None))
        self.deselectAllSamPushButton.setText(QCoreApplication.translate("MainWindow", u"Deselect all", None))
    # retranslateUi

