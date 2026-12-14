"""Small, reusable widgets shared by pages and dialogs."""

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStyle,
)


def scroll_page(content):
    content.setObjectName("page")
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(content)
    return scroll


def fit_window(window, width, height):
    screen = window.screen().availableGeometry()
    window.resize(min(width, screen.width() - 40), min(height, screen.height() - 60))


def close_buttons(parent, handler=None):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent)
    buttons.button(QDialogButtonBox.StandardButton.Close).setText("Закрыть")
    buttons.rejected.connect(handler or parent.reject)
    return buttons


class NoticeBar(QFrame):
    """Inline, dismissible feedback. No nested event loop or focus stealing."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("notice")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        self.text = QLabel()
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setAccessibleName("Результат операции")
        layout.addWidget(self.text, 1)
        dismiss = QPushButton()
        dismiss.setObjectName("iconButton")
        dismiss.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton)
        )
        dismiss.setIconSize(QSize(12, 12))
        dismiss.setAccessibleName("Закрыть сообщение")
        dismiss.setToolTip("Закрыть сообщение")
        dismiss.setFixedWidth(32)
        dismiss.clicked.connect(self.dismiss)
        layout.addWidget(dismiss)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, title, message, duration=12000):
        self.text.setText(f"{title}\n{message}" if title else message)
        self.timer.stop()
        self.show()
        if duration > 0:
            self.timer.start(duration)

    def dismiss(self):
        self.timer.stop()
        self.hide()
