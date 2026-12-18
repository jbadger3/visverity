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
from PySide6.QtWidgets import (QApplication, QCheckBox, QLineEdit, QSizePolicy,
    QVBoxLayout, QWidget)

from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController

class Ui_MediaViewWidgetController(object):
    def setupUi(self, mediaViewWidgetController):
        if not mediaViewWidgetController.objectName():
            mediaViewWidgetController.setObjectName(u"mediaViewWidgetController")
        mediaViewWidgetController.resize(320, 480)
        self.verticalLayout_3 = QVBoxLayout(mediaViewWidgetController)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.searchLineEdit = QLineEdit(mediaViewWidgetController)
        self.searchLineEdit.setObjectName(u"searchLineEdit")
        self.searchLineEdit.setClearButtonEnabled(True)

        self.verticalLayout_3.addWidget(self.searchLineEdit)

        self.showDeletedCheckBox = QCheckBox(mediaViewWidgetController)
        self.showDeletedCheckBox.setObjectName(u"showDeletedCheckBox")

        self.verticalLayout_3.addWidget(self.showDeletedCheckBox)

        self.mediaListViewController = MediaListViewController(mediaViewWidgetController)
        self.mediaListViewController.setObjectName(u"mediaListViewController")
        self.mediaListViewController.setAlternatingRowColors(True)

        self.verticalLayout_3.addWidget(self.mediaListViewController)


        self.retranslateUi(mediaViewWidgetController)

        QMetaObject.connectSlotsByName(mediaViewWidgetController)
    # setupUi

    def retranslateUi(self, mediaViewWidgetController):
#if QT_CONFIG(tooltip)
        self.searchLineEdit.setToolTip(QCoreApplication.translate("MediaViewWidgetController", u"Search file names, paths and tags", None))
#endif // QT_CONFIG(tooltip)
        self.searchLineEdit.setPlaceholderText(QCoreApplication.translate("MediaViewWidgetController", u"Search files, class names, tags...", None))
        self.showDeletedCheckBox.setText(QCoreApplication.translate("MediaViewWidgetController", u"Show deleted", None))
        pass
    # retranslateUi

