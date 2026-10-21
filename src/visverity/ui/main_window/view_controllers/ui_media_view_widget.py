# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'media_view_widget.ui'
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
from PySide6.QtWidgets import (QApplication, QGroupBox, QLineEdit, QSizePolicy,
    QVBoxLayout, QWidget)

from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController

class Ui_MediaViewWidgetController(object):
    def setupUi(self, mediaViewWidgetController):
        if not mediaViewWidgetController.objectName():
            mediaViewWidgetController.setObjectName(u"mediaViewWidgetController")
        mediaViewWidgetController.resize(320, 480)
        self.verticalLayout_3 = QVBoxLayout(mediaViewWidgetController)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.mediaGroupBox = QGroupBox(mediaViewWidgetController)
        self.mediaGroupBox.setObjectName(u"mediaGroupBox")
        self.mediaGroupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_4 = QVBoxLayout(self.mediaGroupBox)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.searchLineEdit = QLineEdit(self.mediaGroupBox)
        self.searchLineEdit.setObjectName(u"searchLineEdit")
        self.searchLineEdit.setClearButtonEnabled(True)

        self.verticalLayout_4.addWidget(self.searchLineEdit)

        self.mediaListViewController = MediaListViewController(self.mediaGroupBox)
        self.mediaListViewController.setObjectName(u"mediaListViewController")
        self.mediaListViewController.setAlternatingRowColors(True)

        self.verticalLayout_4.addWidget(self.mediaListViewController)


        self.verticalLayout_3.addWidget(self.mediaGroupBox)


        self.retranslateUi(mediaViewWidgetController)

        QMetaObject.connectSlotsByName(mediaViewWidgetController)
    # setupUi

    def retranslateUi(self, mediaViewWidgetController):
        self.mediaGroupBox.setTitle("")
#if QT_CONFIG(tooltip)
        self.searchLineEdit.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Search file names, paths and tags", None))
#endif // QT_CONFIG(tooltip)
        self.searchLineEdit.setPlaceholderText(QCoreApplication.translate("MediaViewWidgetController", u"Search files, tags...", None))
        pass
    # retranslateUi

