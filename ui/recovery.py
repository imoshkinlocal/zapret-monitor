"""Plain-language help and recovery selection; no Windows operations here."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QTextEdit, QVBoxLayout,
)

from .components import close_buttons, fit_window


class RecoveryDialog(QDialog):
    def __init__(self, points, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Вернуться к сохранённой версии")
        fit_window(self, 700, 480)
        self.points = points
        layout = QVBoxLayout(self)
        intro = QLabel(
            "1. Выберите копию.\n2. Проверьте, что будет восстановлено.\n"
            "3. Нажмите «Восстановить». Текущее состояние сначала сохранится отдельно."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.choice = QComboBox()
        self.choice.setAccessibleName("Резервная копия для восстановления")
        for path, info in points:
            kind = {"update": "перед обновлением", "manual": "ручная копия", "safety": "страховочная копия"}.get(info.get("kind"), "копия")
            self.choice.addItem(f"{info['created']} · {info.get('version', '—')} · {kind}")
        layout.addWidget(self.choice)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        warning = QLabel(
            "Вернутся файлы zapret, настройки приложения, оформление и пользовательские списки "
            "на момент копии. Файлы, добавленные в папку zapret позже, будут удалены "
            "(но останутся в страховочной копии). История проверок и журналы сохранятся.\n\n"
            "Если копия содержит блок zapret в системном hosts, он тоже восстановится. "
            "Остальные записи hosts сохранятся. Доступность сайтов зависит также от сети: "
            "восстановление файлов само по себе её не гарантирует."
        )
        warning.setObjectName("sub")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        restore = buttons.addButton("Восстановить", QDialogButtonBox.ButtonRole.AcceptRole)
        restore.setObjectName("danger")
        restore.setAutoDefault(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.choice.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        path, info = self.points[self.choice.currentIndex()]
        self.details.setText(
            f"Папка: {info['root']}\nСтратегия: {info['strategy'] or 'не установлена'}\n"
            f"После восстановления служба: {'будет запущена' if info['was_running'] else 'останется остановленной'}\n"
            f"Блок hosts в копии: {'есть' if 'system/zapret-hosts-block.txt' in info.get('files', {}) else 'нет'}\n"
            f"Копия: {path.name}"
        )

    def selected_backup(self):
        return self.points[self.choice.currentIndex()][0]


class UsageDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Как пользоваться Zapret Monitor")
        fit_window(self, 740, 600)
        layout = QVBoxLayout(self)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setHtml("""
<h2>Начните с вкладки «Обзор»</h2>
<p><b>1. Укажите папку zapret.</b> В настройках выберите папку, где лежит service.bat.
Для проверок и изменений запустите приложение от имени администратора.</p>
<p><b>2. Проверьте текущую стратегию.</b> «Быстрая проверка» проверяет один установленный
вариант обхода. Во время теста обход DPI временно выключается.</p>
<p><b>3. Если сайты работают плохо — «Полная проверка».</b> Она сравнивает все варианты
и занимает несколько минут. На вкладке «Стратегии» выберите подходящий результат
и нажмите «Сделать текущей». Метка «Лучшая» — рекомендация, а не уже включённая стратегия.</p>
<h3>Как обновляться без потери настроек</h3>
<p>«Проверить обновления» ищет новую версию. Перед установкой приложение попросит
подтверждение. Затем само сохранит копию, установит обновление, проверит доступность
целей и вернёт службу в прежнее состояние. Если проверка или запуск не удались,
начнётся автоматический откат. Не закрывайте приложение до результата.</p>
<p>Настройка «Проверять все стратегии» управляет объёмом теста. Если она выключена,
текущая стратегия всё равно проверяется. Проверка подтверждает наличие успешных
ответов, но не гарантирует работу каждого сайта.</p>
<h3>Что происходит с моими списками</h3>
<p>Обычные текстовые списки в папке lists объединяются с новой версией:
ваши добавления и удаления сохраняются, независимые изменения автора добавляются.
Hosts и IPSet внутри папки zapret заменяются версиями из обновления; режим IPSet
после этого соответствует новому файлу. Системный hosts Windows не заменяется целиком.</p>
<p>Если исходной версии нет или изменения конфликтуют, остаётся ваш файл.
Откройте «Обзор → Изменения списков…»: сравните версии и выберите «Оставить мою»
или «Принять из обновления». «Решить позже» ничего не меняет.
Перед сохранением решения создаётся резервная копия.</p>
<p>В «Настройки → Обновления» по умолчанию включены обновление hosts/IPSet из
источников service.bat и удаление копии успешного обновления. Свежие списки
загружаются перед тестами. В системном hosts заменяется только блок zapret,
ваши дополнительные записи сохраняются. При ошибке прежний блок возвращается.</p>
<p>Копия удаляется только при ≥85% успешных целей текущей стратегии,
успешном запуске службы и отсутствии конфликтов списков. Если хотите сохранить
возможность ручного отката даже после успеха, выключите удаление копии.
Ручные и страховочные копии не удаляются автоматически.</p>
<h3>Как вернуться назад</h3>
<p>В блоке «Резервные копии и восстановление» можно сохранить копию вручную,
открыть папку копий или нажать «Восстановить версию…». Выберите дату и подтвердите.
Перед восстановлением создаётся ещё одна, страховочная копия текущего состояния.</p>
<p>Если копия содержит блок zapret в hosts, он восстанавливается вместе с файлами.
Для старых копий записи можно применить в «Настройки → Обслуживание → Hosts».</p>
<h3>Остановить, посмотреть подробности, закрыть</h3>
<p>«Стратегии → Отключить стратегию» останавливает обход без удаления настроек.
Для включения снова нажмите «Сделать текущей». После перезагрузки служба может
запуститься по настройке Windows. Подробности операций находятся в «История и журнал».</p>
<p>Закрытие окна обычно сворачивает приложение в трей. Для полного выхода
используйте меню значка рядом с часами.</p>
""")
        layout.addWidget(text)
        layout.addWidget(close_buttons(self))
