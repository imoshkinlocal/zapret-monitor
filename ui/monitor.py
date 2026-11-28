"""Compact resource monitor, separated from the main application window."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QProgressBar, QVBoxLayout,
)

from core import sysmon
from .components import fit_window
from .theme import set_tone


def _format_rate(value: float) -> str:
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} МБ/с"
    return f"{value / 1024:.1f} КБ/с"


class MiniMonitorDialog(QDialog):
    """Small always-on-top window with resource usage of ``winws``/``winws2``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Zapret Monitor — ресурсы")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMinimumWidth(360)
        fit_window(self, 440, 340)
        self._sampler = sysmon.ProcessSampler()
        self._ram_total = sysmon.total_ram_mb()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_title = QLabel("winws")
        self.lbl_title.setObjectName("miniTitle")
        head.addWidget(self.lbl_title)
        head.addStretch(1)
        self.lbl_state = QLabel("проверка…")
        self.lbl_state.setObjectName("miniHint")
        head.addWidget(self.lbl_state)
        layout.addLayout(head)

        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 16, 16, 16)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)

        def caption(text: str) -> QLabel:
            label = QLabel(text)
            label.setObjectName("miniCaption")
            return label

        def value(text: str = "—") -> QLabel:
            label = QLabel(text)
            label.setObjectName("miniValue")
            label.setAlignment(Qt.AlignmentFlag.AlignRight)
            return label

        grid.addWidget(caption("Процессор"), 0, 0)
        self.lbl_cpu = value()
        grid.addWidget(self.lbl_cpu, 0, 1)
        self.cpu_bar = QProgressBar()
        self.cpu_bar.setObjectName("miniBar")
        self.cpu_bar.setRange(0, 100)
        self.cpu_bar.setValue(0)
        self.cpu_bar.setTextVisible(False)
        self.cpu_bar.setFixedHeight(6)
        grid.addWidget(self.cpu_bar, 1, 0, 1, 2)

        grid.addWidget(caption("Память"), 2, 0)
        self.lbl_ram = value()
        grid.addWidget(self.lbl_ram, 2, 1)
        grid.addWidget(caption("Чтение диска"), 3, 0)
        self.lbl_read = value()
        grid.addWidget(self.lbl_read, 3, 1)
        grid.addWidget(caption("Запись на диск"), 4, 0)
        self.lbl_write = value()
        grid.addWidget(self.lbl_write, 4, 1)
        grid.setColumnStretch(0, 1)
        layout.addWidget(card)

        self.lbl_totals = QLabel()
        self.lbl_totals.setObjectName("miniHint")
        self.lbl_totals.setWordWrap(True)
        layout.addWidget(self.lbl_totals)

        footer = QHBoxLayout()
        self.top_toggle = QCheckBox("Поверх окон")
        self.top_toggle.setChecked(True)
        self.top_toggle.toggled.connect(self._set_on_top)
        footer.addWidget(self.top_toggle)
        footer.addStretch(1)
        hint = QLabel("обновление раз в секунду")
        hint.setObjectName("miniHint")
        footer.addWidget(hint)
        layout.addLayout(footer)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def _set_on_top(self, enabled: bool) -> None:
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if visible:
            self.show()

    def _set_bar_color(self, percent: float) -> None:
        set_tone(self.cpu_bar, "success" if percent < 50 else "warning" if percent < 85 else "error")

    def _refresh(self) -> None:
        stats = self._sampler.sample()
        if not stats.running:
            self.lbl_title.setText("winws")
            self.lbl_state.setText("не запущен")
            set_tone(self.lbl_state, "warning")
            self.lbl_cpu.setText("—")
            self.cpu_bar.setValue(0)
            self._set_bar_color(0)
            self.lbl_ram.setText("—")
            self.lbl_read.setText("—")
            self.lbl_write.setText("—")
            self.lbl_totals.setText(
                "Служба zapret остановлена или процессы winws.exe / winws2.exe не найдены."
            )
            return

        self.lbl_title.setText(getattr(stats, "exe_name", "") or "winws")
        pids = ", ".join(str(pid) for pid in stats.pids[:3])
        if len(stats.pids) > 3:
            pids += "…"
        self.lbl_state.setText(f"PID {pids}")
        if stats.denied:
            self.lbl_state.setText("нет доступа")
            set_tone(self.lbl_state, "warning")
            self.lbl_cpu.setText("—")
            self.cpu_bar.setValue(0)
            self.lbl_ram.setText("—")
            self.lbl_read.setText("—")
            self.lbl_write.setText("—")
            self.lbl_totals.setText(
                "Нужны права администратора, чтобы читать счётчики процесса winws."
            )
            return

        set_tone(self.lbl_state, "success")
        if stats.measured:
            self.lbl_cpu.setText(f"{stats.cpu_percent:.1f} %")
            self.cpu_bar.setValue(int(round(stats.cpu_percent)))
            self._set_bar_color(stats.cpu_percent)
        else:
            self.lbl_cpu.setText("…")
            self.cpu_bar.setValue(0)

        ram = f"{stats.working_set_mb:.1f} МБ"
        if self._ram_total > 0:
            share = stats.working_set_mb / self._ram_total * 100
            ram += f"  ({share:.1f} % ОЗУ)"
        self.lbl_ram.setText(ram)
        self.lbl_ram.setToolTip(
            f"Рабочий набор: {stats.working_set_mb:.1f} МБ\n"
            f"Частная память: {stats.private_mb:.1f} МБ"
        )
        self.lbl_cpu.setToolTip("Нагрузка на процессор в процентах от всех ядер (как в диспетчере задач).")
        if stats.measured:
            self.lbl_read.setText(_format_rate(stats.read_bps))
            self.lbl_write.setText(_format_rate(stats.write_bps))
        else:
            self.lbl_read.setText("…")
            self.lbl_write.setText("…")
        self.lbl_totals.setText(
            f"Всего: прочитано {stats.read_total_mb:.1f} МБ · "
            f"записано {stats.write_total_mb:.1f} МБ · "
            f"потоков {stats.threads} · дескрипторов {stats.handles}"
        )

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
