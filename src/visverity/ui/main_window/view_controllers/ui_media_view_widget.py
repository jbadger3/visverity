# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'media_view_widget.ui'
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
from PySide6.QtWidgets import (QApplication, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QScrollArea, QSizePolicy,
    QSpacerItem, QToolButton, QVBoxLayout, QWidget)

from visverity.ui.main_window.view_controllers.media_filter_row import FilterGroupBox
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController

class Ui_MediaViewWidgetController(object):
    def setupUi(self, mediaViewWidgetController):
        if not mediaViewWidgetController.objectName():
            mediaViewWidgetController.setObjectName(u"mediaViewWidgetController")
        mediaViewWidgetController.resize(320, 480)
        self.verticalLayout_3 = QVBoxLayout(mediaViewWidgetController)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.searchLayout = QHBoxLayout()
        self.searchLayout.setObjectName(u"searchLayout")
        self.searchIconLabel = QLabel(mediaViewWidgetController)
        self.searchIconLabel.setObjectName(u"searchIconLabel")

        self.searchLayout.addWidget(self.searchIconLabel)

        self.searchLineEdit = QLineEdit(mediaViewWidgetController)
        self.searchLineEdit.setObjectName(u"searchLineEdit")
        self.searchLineEdit.setClearButtonEnabled(True)

        self.searchLayout.addWidget(self.searchLineEdit)


        self.verticalLayout_3.addLayout(self.searchLayout)

        self.splitGroupBox = QGroupBox(mediaViewWidgetController)
        self.splitGroupBox.setObjectName(u"splitGroupBox")
        self.splitLayout = QHBoxLayout(self.splitGroupBox)
        self.splitLayout.setSpacing(0)
        self.splitLayout.setObjectName(u"splitLayout")
        self.allSplitButton = QToolButton(self.splitGroupBox)
        self.allSplitButton.setObjectName(u"allSplitButton")
        self.allSplitButton.setCheckable(True)
        self.allSplitButton.setChecked(True)

        self.splitLayout.addWidget(self.allSplitButton)

        self.trainSplitButton = QToolButton(self.splitGroupBox)
        self.trainSplitButton.setObjectName(u"trainSplitButton")
        self.trainSplitButton.setCheckable(True)

        self.splitLayout.addWidget(self.trainSplitButton)

        self.valSplitButton = QToolButton(self.splitGroupBox)
        self.valSplitButton.setObjectName(u"valSplitButton")
        self.valSplitButton.setCheckable(True)

        self.splitLayout.addWidget(self.valSplitButton)

        self.testSplitButton = QToolButton(self.splitGroupBox)
        self.testSplitButton.setObjectName(u"testSplitButton")
        self.testSplitButton.setCheckable(True)

        self.splitLayout.addWidget(self.testSplitButton)

        self.unassignedSplitButton = QToolButton(self.splitGroupBox)
        self.unassignedSplitButton.setObjectName(u"unassignedSplitButton")
        self.unassignedSplitButton.setCheckable(True)

        self.splitLayout.addWidget(self.unassignedSplitButton)


        self.verticalLayout_3.addWidget(self.splitGroupBox)

        self.filtersGroupBox = FilterGroupBox(mediaViewWidgetController)
        self.filtersGroupBox.setObjectName(u"filtersGroupBox")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.filtersGroupBox.sizePolicy().hasHeightForWidth())
        self.filtersGroupBox.setSizePolicy(sizePolicy)
        self.filtersLayout = QVBoxLayout(self.filtersGroupBox)
        self.filtersLayout.setSpacing(4)
        self.filtersLayout.setObjectName(u"filtersLayout")
        self.filterRowsArea = QScrollArea(self.filtersGroupBox)
        self.filterRowsArea.setObjectName(u"filterRowsArea")
        self.filterRowsArea.setFrameShape(QFrame.Shape.NoFrame)
        self.filterRowsArea.setWidgetResizable(True)
        self.filterRowsArea.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.filterRowsWidget = QWidget()
        self.filterRowsWidget.setObjectName(u"filterRowsWidget")
        self.filterRowsLayout = QVBoxLayout(self.filterRowsWidget)
        self.filterRowsLayout.setObjectName(u"filterRowsLayout")
        self.filterRowsLayout.setContentsMargins(0, 0, 0, 0)
        self.filterRowsArea.setWidget(self.filterRowsWidget)

        self.filtersLayout.addWidget(self.filterRowsArea)

        self.filterButtonsLayout = QHBoxLayout()
        self.filterButtonsLayout.setObjectName(u"filterButtonsLayout")
        self.addFilterButton = QToolButton(self.filtersGroupBox)
        self.addFilterButton.setObjectName(u"addFilterButton")
        self.addFilterButton.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.addFilterButton.setIconSize(QSize(18, 18))
        self.addFilterButton.setAutoRaise(True)

        self.filterButtonsLayout.addWidget(self.addFilterButton)

        self.filterButtonsSpacer = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.filterButtonsLayout.addItem(self.filterButtonsSpacer)

        self.clearFiltersButton = QToolButton(self.filtersGroupBox)
        self.clearFiltersButton.setObjectName(u"clearFiltersButton")
        self.clearFiltersButton.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clearFiltersButton.setIconSize(QSize(18, 18))
        self.clearFiltersButton.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.clearFiltersButton.setAutoRaise(True)

        self.filterButtonsLayout.addWidget(self.clearFiltersButton)


        self.filtersLayout.addLayout(self.filterButtonsLayout)


        self.verticalLayout_3.addWidget(self.filtersGroupBox)

        self.mediaListViewController = MediaListViewController(mediaViewWidgetController)
        self.mediaListViewController.setObjectName(u"mediaListViewController")
        self.mediaListViewController.setAlternatingRowColors(True)

        self.verticalLayout_3.addWidget(self.mediaListViewController)

        self.footerLayout = QHBoxLayout()
        self.footerLayout.setObjectName(u"footerLayout")
        self.mediaCountLabel = QLabel(mediaViewWidgetController)
        self.mediaCountLabel.setObjectName(u"mediaCountLabel")

        self.footerLayout.addWidget(self.mediaCountLabel)

        self.footerSpacer = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.footerLayout.addItem(self.footerSpacer)

        self.tagsButton = QToolButton(mediaViewWidgetController)
        self.tagsButton.setObjectName(u"tagsButton")
        self.tagsButton.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.tagsButton.setAutoRaise(True)
        self.tagsButton.setEnabled(False)

        self.footerLayout.addWidget(self.tagsButton)


        self.verticalLayout_3.addLayout(self.footerLayout)

        self.verticalLayout_3.setStretch(3, 1)

        self.retranslateUi(mediaViewWidgetController)

        QMetaObject.connectSlotsByName(mediaViewWidgetController)
    # setupUi

    def retranslateUi(self, mediaViewWidgetController):
        self.searchIconLabel.setText("")
#if QT_CONFIG(tooltip)
        self.searchLineEdit.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Search file names, paths and tags", None))
#endif // QT_CONFIG(tooltip)
        self.searchLineEdit.setPlaceholderText(QCoreApplication.translate("MediaViewWidgetController", u"Search files, class names, tags...", None))
        self.splitGroupBox.setTitle(QCoreApplication.translate("MediaViewWidgetController", u"Split", None))
        self.allSplitButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"All", None))
        self.trainSplitButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Train", None))
#if QT_CONFIG(tooltip)
        self.valSplitButton.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Validation", None))
#endif // QT_CONFIG(tooltip)
        self.valSplitButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Val", None))
        self.testSplitButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Test", None))
        self.unassignedSplitButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Unassigned", None))
        self.filtersGroupBox.setTitle(QCoreApplication.translate("MediaViewWidgetController", u"Filter", None))
#if QT_CONFIG(accessibility)
        self.filtersGroupBox.setAccessibleName(QCoreApplication.translate("MediaViewWidgetController", u"Filter", None))
#endif // QT_CONFIG(accessibility)
#if QT_CONFIG(accessibility)
        self.addFilterButton.setAccessibleName(QCoreApplication.translate("MediaViewWidgetController", u"Add filter", None))
#endif // QT_CONFIG(accessibility)
#if QT_CONFIG(tooltip)
        self.addFilterButton.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Add filter", None))
#endif // QT_CONFIG(tooltip)
        self.clearFiltersButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Clear all", None))
#if QT_CONFIG(accessibility)
        self.clearFiltersButton.setAccessibleName(QCoreApplication.translate("MediaViewWidgetController", u"Clear all filters", None))
#endif // QT_CONFIG(accessibility)
#if QT_CONFIG(tooltip)
        self.clearFiltersButton.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Clear all filters", None))
#endif // QT_CONFIG(tooltip)
        self.mediaCountLabel.setText(QCoreApplication.translate("MediaViewWidgetController", u"Files: 0 of 0", None))
#if QT_CONFIG(tooltip)
        self.mediaCountLabel.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Matching files out of active dataset files. Views including deleted media show only the matching count.", None))
#endif // QT_CONFIG(tooltip)
        self.tagsButton.setText(QCoreApplication.translate("MediaViewWidgetController", u"Tags", None))
#if QT_CONFIG(accessibility)
        self.tagsButton.setAccessibleName(QCoreApplication.translate("MediaViewWidgetController", u"Edit selected file tags", None))
#endif // QT_CONFIG(accessibility)
        pass
    # retranslateUi

