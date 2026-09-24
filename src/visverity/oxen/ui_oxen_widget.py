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
from PySide6.QtWidgets import (QApplication, QHeaderView, QLineEdit, QPushButton,
    QSizePolicy, QTreeView, QVBoxLayout, QWidget)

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

        self.statusTreeView = QTreeView(oxenController)
        self.statusTreeView.setObjectName(u"statusTreeView")

        self.verticalLayout.addWidget(self.statusTreeView)


        self.retranslateUi(oxenController)

        QMetaObject.connectSlotsByName(oxenController)
    # setupUi

    def retranslateUi(self, oxenController):
        self.messageLineEdit.setPlaceholderText(QCoreApplication.translate("OxenController", u"Message", None))
        self.commitPushButton.setText(QCoreApplication.translate("OxenController", u"Commit", None))
        pass
    # retranslateUi

