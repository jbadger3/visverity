# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'oxen_widget.ui'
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
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QScrollArea,
    QSizePolicy, QSpacerItem, QToolButton, QTreeView,
    QVBoxLayout, QWidget)

class Ui_OxenController(object):
    def setupUi(self, oxenController):
        if not oxenController.objectName():
            oxenController.setObjectName(u"oxenController")
        oxenController.resize(400, 505)
        self.verticalLayout = QVBoxLayout(oxenController)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.messageRowLayout = QHBoxLayout()
        self.messageRowLayout.setObjectName(u"messageRowLayout")
        self.messageLineEdit = QLineEdit(oxenController)
        self.messageLineEdit.setObjectName(u"messageLineEdit")

        self.messageRowLayout.addWidget(self.messageLineEdit)

        self.refreshToolButton = QToolButton(oxenController)
        self.refreshToolButton.setObjectName(u"refreshToolButton")
        self.refreshToolButton.setAutoRaise(True)

        self.messageRowLayout.addWidget(self.refreshToolButton)


        self.verticalLayout.addLayout(self.messageRowLayout)

        self.commitPushButton = QPushButton(oxenController)
        self.commitPushButton.setObjectName(u"commitPushButton")

        self.verticalLayout.addWidget(self.commitPushButton)

        self.detachedBanner = QWidget(oxenController)
        self.detachedBanner.setObjectName(u"detachedBanner")
        self.detachedBannerLayout = QHBoxLayout(self.detachedBanner)
        self.detachedBannerLayout.setObjectName(u"detachedBannerLayout")
        self.detachedBannerLayout.setContentsMargins(0, 0, 0, 0)
        self.detachedLabel = QLabel(self.detachedBanner)
        self.detachedLabel.setObjectName(u"detachedLabel")

        self.detachedBannerLayout.addWidget(self.detachedLabel)

        self.detachedBannerSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.detachedBannerLayout.addItem(self.detachedBannerSpacer)

        self.returnToBranchButton = QPushButton(self.detachedBanner)
        self.returnToBranchButton.setObjectName(u"returnToBranchButton")

        self.detachedBannerLayout.addWidget(self.returnToBranchButton)


        self.verticalLayout.addWidget(self.detachedBanner)

        self.mergeBanner = QWidget(oxenController)
        self.mergeBanner.setObjectName(u"mergeBanner")
        self.mergeBannerLayout = QHBoxLayout(self.mergeBanner)
        self.mergeBannerLayout.setObjectName(u"mergeBannerLayout")
        self.mergeBannerLayout.setContentsMargins(0, 0, 0, 0)
        self.mergeLabel = QLabel(self.mergeBanner)
        self.mergeLabel.setObjectName(u"mergeLabel")

        self.mergeBannerLayout.addWidget(self.mergeLabel)

        self.mergeBannerSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.mergeBannerLayout.addItem(self.mergeBannerSpacer)

        self.abortMergeButton = QPushButton(self.mergeBanner)
        self.abortMergeButton.setObjectName(u"abortMergeButton")

        self.mergeBannerLayout.addWidget(self.abortMergeButton)


        self.verticalLayout.addWidget(self.mergeBanner)

        self.sectionsScrollArea = QScrollArea(oxenController)
        self.sectionsScrollArea.setObjectName(u"sectionsScrollArea")
        self.sectionsScrollArea.setFrameShape(QFrame.Shape.NoFrame)
        self.sectionsScrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sectionsScrollArea.setWidgetResizable(True)
        self.sectionsContents = QWidget()
        self.sectionsContents.setObjectName(u"sectionsContents")
        self.sectionsLayout = QVBoxLayout(self.sectionsContents)
        self.sectionsLayout.setObjectName(u"sectionsLayout")
        self.sectionsLayout.setContentsMargins(0, 0, 0, 0)
        self.statusTreeView = QTreeView(self.sectionsContents)
        self.statusTreeView.setObjectName(u"statusTreeView")
        self.statusTreeView.setMinimumSize(QSize(0, 250))

        self.sectionsLayout.addWidget(self.statusTreeView)

        self.historyContainer = QWidget(self.sectionsContents)
        self.historyContainer.setObjectName(u"historyContainer")
        self.historyLayout = QVBoxLayout(self.historyContainer)
        self.historyLayout.setSpacing(2)
        self.historyLayout.setObjectName(u"historyLayout")
        self.historyLayout.setContentsMargins(0, 0, 0, 0)
        self.historyToggleToolButton = QToolButton(self.historyContainer)
        self.historyToggleToolButton.setObjectName(u"historyToggleToolButton")
        self.historyToggleToolButton.setCheckable(True)
        self.historyToggleToolButton.setAutoRaise(True)
        self.historyToggleToolButton.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.historyToggleToolButton.setArrowType(Qt.ArrowType.RightArrow)

        self.historyLayout.addWidget(self.historyToggleToolButton)

        self.historyTreeView = QTreeView(self.historyContainer)
        self.historyTreeView.setObjectName(u"historyTreeView")
        self.historyTreeView.setMinimumSize(QSize(0, 200))

        self.historyLayout.addWidget(self.historyTreeView)


        self.sectionsLayout.addWidget(self.historyContainer)

        self.branchesContainer = QWidget(self.sectionsContents)
        self.branchesContainer.setObjectName(u"branchesContainer")
        self.branchesLayout = QVBoxLayout(self.branchesContainer)
        self.branchesLayout.setSpacing(2)
        self.branchesLayout.setObjectName(u"branchesLayout")
        self.branchesLayout.setContentsMargins(0, 0, 0, 0)
        self.branchesHeaderLayout = QHBoxLayout()
        self.branchesHeaderLayout.setObjectName(u"branchesHeaderLayout")
        self.branchesHeaderLayout.setContentsMargins(-1, -1, 8, -1)
        self.branchesToggleToolButton = QToolButton(self.branchesContainer)
        self.branchesToggleToolButton.setObjectName(u"branchesToggleToolButton")
        self.branchesToggleToolButton.setCheckable(True)
        self.branchesToggleToolButton.setAutoRaise(True)
        self.branchesToggleToolButton.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.branchesToggleToolButton.setArrowType(Qt.ArrowType.RightArrow)

        self.branchesHeaderLayout.addWidget(self.branchesToggleToolButton)

        self.branchesHeaderSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.branchesHeaderLayout.addItem(self.branchesHeaderSpacer)

        self.newBranchToolButton = QToolButton(self.branchesContainer)
        self.newBranchToolButton.setObjectName(u"newBranchToolButton")
        font = QFont()
        font.setPointSize(20)
        self.newBranchToolButton.setFont(font)
        self.newBranchToolButton.setAutoRaise(True)

        self.branchesHeaderLayout.addWidget(self.newBranchToolButton)


        self.branchesLayout.addLayout(self.branchesHeaderLayout)

        self.branchesTreeView = QTreeView(self.branchesContainer)
        self.branchesTreeView.setObjectName(u"branchesTreeView")
        self.branchesTreeView.setMinimumSize(QSize(0, 200))

        self.branchesLayout.addWidget(self.branchesTreeView)


        self.sectionsLayout.addWidget(self.branchesContainer)

        self.sectionsSpacer = QSpacerItem(20, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.sectionsLayout.addItem(self.sectionsSpacer)

        self.sectionsScrollArea.setWidget(self.sectionsContents)

        self.verticalLayout.addWidget(self.sectionsScrollArea)


        self.retranslateUi(oxenController)

        QMetaObject.connectSlotsByName(oxenController)
    # setupUi

    def retranslateUi(self, oxenController):
        self.messageLineEdit.setPlaceholderText(QCoreApplication.translate("OxenController", u"Message", None))
#if QT_CONFIG(tooltip)
        self.refreshToolButton.setToolTip(QCoreApplication.translate("OxenController", u"Refresh status", None))
#endif // QT_CONFIG(tooltip)
        self.refreshToolButton.setText(QCoreApplication.translate("OxenController", u"Refresh", None))
        self.commitPushButton.setText(QCoreApplication.translate("OxenController", u"Commit", None))
        self.detachedLabel.setText(QCoreApplication.translate("OxenController", u"HEAD detached", None))
        self.returnToBranchButton.setText(QCoreApplication.translate("OxenController", u"Return to branch", None))
        self.mergeLabel.setText(QCoreApplication.translate("OxenController", u"Merge in progress", None))
        self.abortMergeButton.setText(QCoreApplication.translate("OxenController", u"Abort merge", None))
        self.historyToggleToolButton.setText(QCoreApplication.translate("OxenController", u"Graph", None))
        self.branchesToggleToolButton.setText(QCoreApplication.translate("OxenController", u"Branches", None))
#if QT_CONFIG(tooltip)
        self.newBranchToolButton.setToolTip(QCoreApplication.translate("OxenController", u"Create a new branch", None))
#endif // QT_CONFIG(tooltip)
        self.newBranchToolButton.setText(QCoreApplication.translate("OxenController", u"+", None))
        pass
    # retranslateUi

