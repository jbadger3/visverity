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
from PySide6.QtWidgets import (QApplication, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSplitter, QTreeView,
    QVBoxLayout, QWidget)

class Ui_OxenController(object):
    def setupUi(self, oxenController):
        if not oxenController.objectName():
            oxenController.setObjectName(u"oxenController")
        oxenController.resize(400, 505)
        self.verticalLayout = QVBoxLayout(oxenController)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.messageLineEdit = QLineEdit(oxenController)
        self.messageLineEdit.setObjectName(u"messageLineEdit")

        self.verticalLayout.addWidget(self.messageLineEdit)

        self.commitPushButton = QPushButton(oxenController)
        self.commitPushButton.setObjectName(u"commitPushButton")

        self.verticalLayout.addWidget(self.commitPushButton)

        self.historySplitter = QSplitter(oxenController)
        self.historySplitter.setObjectName(u"historySplitter")
        self.historySplitter.setOrientation(Qt.Orientation.Vertical)
        self.historySplitter.setChildrenCollapsible(False)
        self.statusTreeView = QTreeView(self.historySplitter)
        self.statusTreeView.setObjectName(u"statusTreeView")
        self.historySplitter.addWidget(self.statusTreeView)
        self.historyContainer = QWidget(self.historySplitter)
        self.historyContainer.setObjectName(u"historyContainer")
        self.historyLayout = QVBoxLayout(self.historyContainer)
        self.historyLayout.setSpacing(2)
        self.historyLayout.setObjectName(u"historyLayout")
        self.historyLayout.setContentsMargins(0, 0, 0, 0)
        self.historyTitleLabel = QLabel(self.historyContainer)
        self.historyTitleLabel.setObjectName(u"historyTitleLabel")

        self.historyLayout.addWidget(self.historyTitleLabel)

        self.historyTreeView = QTreeView(self.historyContainer)
        self.historyTreeView.setObjectName(u"historyTreeView")

        self.historyLayout.addWidget(self.historyTreeView)

        self.historySplitter.addWidget(self.historyContainer)

        self.verticalLayout.addWidget(self.historySplitter)


        self.retranslateUi(oxenController)

        QMetaObject.connectSlotsByName(oxenController)
    # setupUi

    def retranslateUi(self, oxenController):
        self.messageLineEdit.setPlaceholderText(QCoreApplication.translate("OxenController", u"Message", None))
        self.commitPushButton.setText(QCoreApplication.translate("OxenController", u"Commit", None))
        self.historyTitleLabel.setText(QCoreApplication.translate("OxenController", u"Graph", None))
        pass
    # retranslateUi

