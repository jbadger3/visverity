# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'oxen_dock.ui'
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
from PySide6.QtWidgets import (QApplication, QDockWidget, QHeaderView, QLineEdit,
    QPushButton, QSizePolicy, QTreeView, QVBoxLayout,
    QWidget)

class Ui_DockWidget(object):
    def setupUi(self, DockWidget):
        if not DockWidget.objectName():
            DockWidget.setObjectName(u"DockWidget")
        DockWidget.resize(400, 505)
        self.dockWidgetContents = QWidget()
        self.dockWidgetContents.setObjectName(u"dockWidgetContents")
        self.widget = QWidget(self.dockWidgetContents)
        self.widget.setObjectName(u"widget")
        self.widget.setGeometry(QRect(10, 10, 381, 461))
        self.verticalLayout = QVBoxLayout(self.widget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.verticalLayout.setContentsMargins(0, 0, 0, 0)
        self.messageLineEdit = QLineEdit(self.widget)
        self.messageLineEdit.setObjectName(u"messageLineEdit")

        self.verticalLayout.addWidget(self.messageLineEdit)

        self.commitPushButton = QPushButton(self.widget)
        self.commitPushButton.setObjectName(u"commitPushButton")

        self.verticalLayout.addWidget(self.commitPushButton)

        self.statusTreeView = QTreeView(self.widget)
        self.statusTreeView.setObjectName(u"statusTreeView")

        self.verticalLayout.addWidget(self.statusTreeView)

        DockWidget.setWidget(self.dockWidgetContents)

        self.retranslateUi(DockWidget)

        QMetaObject.connectSlotsByName(DockWidget)
    # setupUi

    def retranslateUi(self, DockWidget):
        DockWidget.setWindowTitle(QCoreApplication.translate("DockWidget", u"Oxen Version Control", None))
        self.messageLineEdit.setPlaceholderText(QCoreApplication.translate("DockWidget", u"Message", None))
        self.commitPushButton.setText(QCoreApplication.translate("DockWidget", u"Commit", None))
    # retranslateUi

