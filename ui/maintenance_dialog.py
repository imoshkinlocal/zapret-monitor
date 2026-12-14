"""Maintenance dialog: filters, hosts, fakes and diagnostics."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import maintenance, winutil
from ui.theme import theme_colors
from ui.components import NoticeBar, close_buttons, fit_window, scroll_page
from ui.envcheck import EnvironmentDialog
from ui.hosts_preview import HostsPreviewDialog


class MaintenanceDialog(QDialog):
    """service.bat parity: ipset/hosts updates, filters, fakes, diagnostics."""

    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Обслуживание zapret")
        fit_window(self, 860, 680)
        self._root = Path(zapret_dir)
        self._hosts_payload: str | None = None

        self._diagnostic_report = []
        manager = getattr(QApplication.instance(), "_zapret_theme_manager", None)
        if manager:
            manager.changed.connect(self._render_diagnostics)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        self.tabs = QTabWidget()
        self.tabs.addTab(scroll_page(self._build_filters_tab()), "Фильтры")
        self.tabs.addTab(scroll_page(self._build_hosts_tab()), "Hosts")
        self.tabs.addTab(scroll_page(self._build_fakes_tab()), "Фейки")
        self.tabs.addTab(scroll_page(self._build_diagnostics_tab()), "Диагностика")
        layout.addWidget(self.tabs, 1)
        self.notice = NoticeBar()
        layout.addWidget(self.notice)

        note = QLabel(
            "Фильтры и списки применяются после перезапуска службы "
            "(«Стратегии» → «Сделать текущей»)."
        )
        note.setWordWrap(True)
        note.setObjectName("sub")
        layout.addWidget(note)

        layout.addWidget(close_buttons(self))

        self._refresh_filters()

    # ---------------------------------------------------------- filters tab
    def _build_filters_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(10)

        ipset_box = QGroupBox("IPSet-фильтр")
        ipset_layout = QVBoxLayout(ipset_box)
        self.ipset_status = QLabel("—")
        self.ipset_status.setObjectName("sub")
        self.ipset_status.setWordWrap(True)
        ipset_layout.addWidget(self.ipset_status)
        self.ipset_radios = {
            "loaded": QRadioButton("Загруженный список (lists\\ipset-all.txt)"),
            "none": QRadioButton("Отключён — заглушка 203.0.113.113/32"),
            "any": QRadioButton("Пустой файл — фильтр всех адресов"),
        }
        for radio in self.ipset_radios.values():
            ipset_layout.addWidget(radio)
        ipset_buttons = QHBoxLayout()
        apply_ipset = QPushButton("Применить режим")
        apply_ipset.clicked.connect(self._apply_ipset_mode)
        ipset_buttons.addWidget(apply_ipset)
        update_ipset = QPushButton("Обновить ipset с GitHub")
        update_ipset.clicked.connect(self._update_ipset)
        ipset_buttons.addWidget(update_ipset)
        ipset_buttons.addStretch(1)
        ipset_layout.addLayout(ipset_buttons)
        layout.addWidget(ipset_box)

        game_box = QGroupBox("Игровой фильтр")
        game_layout = QGridLayout(game_box)
        game_layout.setHorizontalSpacing(10)
        game_layout.setVerticalSpacing(8)
        game_layout.addWidget(QLabel("Режим:"), 0, 0)
        self.game_mode = QComboBox()
        for key, label in maintenance.GAME_MODES.items():
            self.game_mode.addItem(label, key)
        game_layout.addWidget(self.game_mode, 0, 1)
        game_layout.addWidget(QLabel("TCP-порты:"), 1, 0)
        self.game_tcp = QLineEdit()
        self.game_tcp.setPlaceholderText("1024-65535 или 1024-1934,1936-65535")
        game_layout.addWidget(self.game_tcp, 1, 1)
        game_layout.addWidget(QLabel("UDP-порты:"), 2, 0)
        self.game_udp = QLineEdit()
        self.game_udp.setPlaceholderText("1024-65535")
        game_layout.addWidget(self.game_udp, 2, 1)
        apply_game = QPushButton("Сохранить игровой фильтр")
        apply_game.clicked.connect(self._apply_game_filter)
        game_layout.addWidget(apply_game, 3, 1)
        layout.addWidget(game_box)

        youtube_box = QGroupBox("YouTube WS")
        youtube_layout = QGridLayout(youtube_box)
        youtube_layout.setHorizontalSpacing(10)
        youtube_layout.setVerticalSpacing(8)
        self.youtube_ws_status = QLabel("—")
        self.youtube_ws_status.setObjectName("sub")
        self.youtube_ws_status.setWordWrap(True)
        youtube_layout.addWidget(self.youtube_ws_status, 0, 0, 1, 2)
        youtube_layout.addWidget(QLabel("Режим:"), 1, 0)
        self.youtube_ws_mode = QComboBox()
        for key, label in maintenance.YOUTUBE_WS_MODES.items():
            self.youtube_ws_mode.addItem(label, key)
        youtube_layout.addWidget(self.youtube_ws_mode, 1, 1)
        youtube_hint = QLabel(
            "Дополнительный профиль zapret для загрузки видео YouTube "
            "(googlevideo.com): меняет размер TCP-окна (wssize) и обходит DPI. "
            "В zapret 2.0.0 по умолчанию включён ws-disorder. Пока режим "
            "включён, статус YouTube Video Redirect в тестах может быть "
            "неточным — проверяйте воспроизведение видео вручную."
        )
        youtube_hint.setWordWrap(True)
        youtube_hint.setObjectName("sub")
        youtube_layout.addWidget(youtube_hint, 2, 0, 1, 2)
        self.youtube_ws_save = QPushButton("Сохранить YouTube WS")
        self.youtube_ws_save.clicked.connect(self._apply_youtube_ws)
        youtube_layout.addWidget(self.youtube_ws_save, 3, 1)
        layout.addWidget(youtube_box)

        updates_box = QGroupBox("Проверка обновлений zapret")
        updates_layout = QVBoxLayout(updates_box)
        self.check_updates_box = QCheckBox(
            "service.bat проверяет обновления при запуске стратегии"
        )
        self.check_updates_box.toggled.connect(self._toggle_check_updates)
        updates_layout.addWidget(self.check_updates_box)
        layout.addWidget(updates_box)

        layout.addStretch(1)
        return page

    def _refresh_filters(self) -> None:
        status = maintenance.ipset_status(self._root)
        labels = {
            "loaded": "загруженный список",
            "none": "отключён (заглушка)",
            "any": "пустой файл (все адреса)",
            "missing": "файл не найден",
        }
        self.ipset_status.setText(f"Сейчас: {labels.get(status, status)}")
        radio = self.ipset_radios.get(status)
        if radio is not None:
            radio.setChecked(True)

        data = maintenance.game_filter_status(self._root)
        index = self.game_mode.findData(data["mode"])
        self.game_mode.setCurrentIndex(max(0, index))
        self.game_tcp.setText(data["tcp"])
        self.game_udp.setText(data["udp"])

        supported = maintenance.youtube_ws_supported(self._root)
        self.youtube_ws_mode.setEnabled(supported)
        self.youtube_ws_save.setEnabled(supported)
        if supported:
            mode = maintenance.youtube_ws_status(self._root)
            index = self.youtube_ws_mode.findData(mode)
            self.youtube_ws_mode.setCurrentIndex(max(0, index))
            self.youtube_ws_status.setText(f"Сейчас: {mode}")
        else:
            self.youtube_ws_status.setText(
                "Недоступно: установленная версия zapret не поддерживает YouTube WS."
            )

        self.check_updates_box.blockSignals(True)
        self.check_updates_box.setChecked(
            maintenance.check_updates_enabled(self._root)
        )
        self.check_updates_box.blockSignals(False)

    def _apply_ipset_mode(self) -> None:
        mode = next(
            (key for key, radio in self.ipset_radios.items() if radio.isChecked()),
            "",
        )
        if not mode:
            return
        try:
            maintenance.set_ipset_mode(self._root, mode)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "IPSet", str(exc))
            return
        self._refresh_filters()

        self.notice.show_message("IPSet", "Режим сохранён. Перезапустите службу, чтобы применить.")

    def _update_ipset(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            count = maintenance.update_ipset(self._root)
        except maintenance.MaintenanceError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "IPSet", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._refresh_filters()
        self.notice.show_message("IPSet", f"Список обновлён: {count} адресов.")

    def _apply_game_filter(self) -> None:
        try:
            maintenance.save_game_filter(
                self._root,
                str(self.game_mode.currentData()),
                self.game_tcp.text().strip(),
                self.game_udp.text().strip(),
            )
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Игровой фильтр", str(exc))
            return
        self._refresh_filters()
        self.notice.show_message(
            "Игровой фильтр",
            "Сохранено. Перезапустите службу, чтобы применить.",
        )

    def _apply_youtube_ws(self) -> None:
        mode = str(self.youtube_ws_mode.currentData())
        try:
            maintenance.set_youtube_ws_mode(self._root, mode)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "YouTube WS", str(exc))
            return
        self._refresh_filters()
        self.notice.show_message(
            "YouTube WS",
            "Режим сохранён. Перезапустите службу, чтобы применить.",
        )

    def _toggle_check_updates(self, enabled: bool) -> None:
        try:
            maintenance.set_check_updates(self._root, enabled)
        except OSError as exc:
            QMessageBox.warning(self, "Обновления", str(exc))
            self._refresh_filters()

    # ------------------------------------------------------------ hosts tab
    def _build_hosts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        path_label = QLabel(f"Файл: {maintenance.HOSTS_PATH}")
        path_label.setWordWrap(True)
        path_label.setObjectName("sub")
        layout.addWidget(path_label)

        self.hosts_status = QLabel("—")
        layout.addWidget(self.hosts_status)

        hint = QLabel(
            "Блок zapret добавляется между маркерами, остальные строки hosts "
            "не изменяются. Если запись запрещена, приложение восстановит "
            "стандартные права администратора и повторит попытку. "
            "Дополнительные записи ниже хранятся отдельно и добавляются в блок "
            "при каждом обновлении списка."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        self.hosts_preview = QPlainTextEdit()
        self.hosts_preview.setMinimumHeight(140)
        self.hosts_preview.setReadOnly(True)
        self.hosts_preview.setPlaceholderText(
            "Нажмите «Проверить обновление», чтобы скачать список с GitHub."
        )
        layout.addWidget(self.hosts_preview, 1)

        extras_box = QGroupBox("Дополнительные записи")
        extras_layout = QVBoxLayout(extras_box)
        extras_layout.setSpacing(8)
        self.extra_hosts_status = QLabel("—")
        self.extra_hosts_status.setObjectName("sub")
        self.extra_hosts_status.setWordWrap(True)
        extras_layout.addWidget(self.extra_hosts_status)
        self.extra_hosts_edit = QPlainTextEdit()
        self.extra_hosts_edit.setMinimumHeight(140)
        self.extra_hosts_edit.setPlaceholderText(
            "По одной записи в строке, например:\n"
            "104.25.158.178 finland10000.discord.media"
        )
        extras_layout.addWidget(self.extra_hosts_edit, 1)
        extras_row = QHBoxLayout()
        extras_save = QPushButton("Сохранить и применить")
        extras_save.clicked.connect(self._save_extra_hosts)
        extras_row.addWidget(extras_save)
        extras_import = QPushButton("Загрузить из файла…")
        extras_import.clicked.connect(self._import_extra_hosts)
        extras_row.addWidget(extras_import)
        extras_discord = QPushButton("Discord voice (200)")
        extras_discord.clicked.connect(self._add_discord_voice)
        extras_row.addWidget(extras_discord)
        extras_clear = QPushButton("Очистить")
        extras_clear.clicked.connect(self.extra_hosts_edit.clear)
        extras_row.addWidget(extras_clear)
        extras_row.addStretch(1)
        extras_layout.addLayout(extras_row)
        layout.addWidget(extras_box, 1)

        row = QHBoxLayout()
        check = QPushButton("Проверить обновление")
        check.clicked.connect(self._check_hosts)
        row.addWidget(check)
        self.apply_hosts_button = QPushButton("Записать в hosts")
        self.apply_hosts_button.setEnabled(False)
        self.apply_hosts_button.clicked.connect(self._apply_hosts)
        row.addWidget(self.apply_hosts_button)
        remove = QPushButton("Удалить блок zapret")
        remove.clicked.connect(self._remove_hosts)
        row.addWidget(remove)
        open_button = QPushButton("Открыть hosts")
        open_button.clicked.connect(self._open_hosts)
        row.addWidget(open_button)
        row.addStretch(1)
        layout.addLayout(row)
        self._refresh_hosts_status()
        self._refresh_extra_hosts()
        return page

    def _refresh_extra_hosts(self) -> None:
        text = maintenance.read_extra_hosts()
        self.extra_hosts_edit.setPlainText(text)
        count = sum(
            1 for line in text.splitlines() if line.strip() and not line.startswith("#")
        )
        self.extra_hosts_status.setText(
            f"Записей: {count} · файл: {maintenance.EXTRA_HOSTS_FILE}"
        )

    def _save_extra_hosts(self) -> None:
        try:
            count = maintenance.apply_extra_hosts(
                self.extra_hosts_edit.toPlainText()
            )
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        maintenance.flush_dns()
        self.extra_hosts_edit.setPlainText(maintenance.read_extra_hosts())
        self._refresh_extra_hosts()
        self._refresh_hosts_status()
        self.notice.show_message(
            "Hosts",
            f"Сохранено записей: {count}. Блок zapret обновлён, кэш DNS сброшен.",
        )

    def _import_extra_hosts(self) -> None:
        start = str(Path.home() / "Documents")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Загрузить записи hosts",
            start,
            "Файлы hosts (*.txt *.hosts hosts);;Все файлы (*)",
        )
        if not path:
            return
        try:
            imported = maintenance.import_extra_hosts(path)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        if not imported:
            self.notice.show_message("Hosts", "В файле не найдено записей вида «IP имя».")
            return
        merged = maintenance.merge_hosts(
            self.extra_hosts_edit.toPlainText(), imported
        )
        self.extra_hosts_edit.setPlainText(merged)
        self.notice.show_message(
            "Hosts",
            f"Загружено записей: {len(imported.splitlines())}. "
            "Проверьте список и нажмите «Сохранить и применить».",
        )

    def _add_discord_voice(self) -> None:
        merged = maintenance.merge_hosts(
            self.extra_hosts_edit.toPlainText(),
            maintenance.discord_voice_entries(),
        )
        self.extra_hosts_edit.setPlainText(merged)
        self.notice.show_message(
            "Hosts",
            "Добавлены записи finland10000–finland10199.discord.media. "
            "Нажмите «Сохранить и применить».",
        )

    def _refresh_hosts_status(self) -> None:
        try:
            state = maintenance.hosts_state()
        except maintenance.MaintenanceError as exc:
            self.hosts_status.setText(str(exc))
            return
        labels = {
            "missing": "В hosts нет блока zapret (маркеров Zapret Monitor) — можно добавить.",
            "current": "Блок zapret есть в hosts.",
        }
        self.hosts_status.setText(labels.get(state, state))

    def _check_hosts(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            fetch = maintenance.fetch_hosts()
            effective = maintenance.merge_hosts(
                fetch, self.extra_hosts_edit.toPlainText()
            )
            state = maintenance.hosts_state(effective)
        except maintenance.MaintenanceError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._hosts_payload = fetch
        self.hosts_preview.setPlainText(effective)
        if state == "current":
            self.hosts_status.setText("Hosts уже актуален — обновление не нужно.")
            self.apply_hosts_button.setEnabled(False)
        elif maintenance.hosts_mappings_without_block(fetch):
            self.hosts_status.setText(
                "Записи из списка уже есть в hosts, но без маркеров Zapret Monitor. "
                "«Записать в hosts» добавит маркеры и не продублирует строки; "
                "дополнительные записи тоже будут добавлены."
            )
            self.apply_hosts_button.setEnabled(True)
        else:
            self.hosts_status.setText(
                "Доступно обновление hosts — проверьте список и нажмите "
                "«Записать в hosts»."
            )
            self.apply_hosts_button.setEnabled(True)

    def _hosts_error(self, exc: Exception) -> None:
        """Explain a hosts write failure and offer a restart with rights."""
        if not isinstance(exc, maintenance.HostsPermissionError):
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        if not winutil.is_admin():
            answer = QMessageBox.question(
                self,
                "Hosts",
                "Для записи в hosts нужны права администратора.\n\n"
                "Перезапустить Zapret Monitor с этими правами?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                if winutil.relaunch_as_admin():
                    QApplication.quit()
                    return
                QMessageBox.warning(
                    self,
                    "Hosts",
                    "Не удалось запросить права администратора. "
                    "Запустите приложение вручную через «Запуск от имени администратора».",
                )
                return
        QMessageBox.warning(self, "Hosts", str(exc))

    def _apply_hosts(self) -> None:
        if not self._hosts_payload:
            return
        try:
            current = maintenance.read_hosts()
            proposed = maintenance.merged_hosts_text(
                self._hosts_payload, extra=self.extra_hosts_edit.toPlainText()
            )
        except maintenance.MaintenanceError as exc:
            self._hosts_error(exc)
            return
        if proposed == current:
            self.notice.show_message("Hosts", "Изменений нет, файл уже актуален.")
            return
        preview = HostsPreviewDialog(current, proposed, parent=self)
        if preview.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            maintenance.save_extra_hosts(self.extra_hosts_edit.toPlainText())
            maintenance.apply_hosts(self._hosts_payload)
        except maintenance.MaintenanceError as exc:
            self._hosts_error(exc)
            return
        maintenance.flush_dns()
        self.extra_hosts_edit.setPlainText(maintenance.read_extra_hosts())
        self.apply_hosts_button.setEnabled(False)
        self._refresh_extra_hosts()
        self._refresh_hosts_status()
        self.hosts_status.setText("Блок zapret записан в hosts, кэш DNS сброшен.")
        self.notice.show_message("Hosts", "Hosts обновлён.")

    def _remove_hosts(self) -> None:
        try:
            current = maintenance.read_hosts()
            proposed = maintenance.hosts_without_block_text()
        except maintenance.MaintenanceError as exc:
            self._hosts_error(exc)
            return
        if proposed == current:
            self.notice.show_message("Hosts", "Блока zapret в hosts не было.")
            return
        preview = HostsPreviewDialog(
            current,
            proposed,
            title="Удаление блока zapret",
            accept_label="Удалить блок",
            note="Проверьте, какие строки исчезнут из hosts. Остальные записи "
            "останутся на месте.",
            parent=self,
        )
        if preview.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            maintenance.remove_hosts_block()
        except maintenance.MaintenanceError as exc:
            self._hosts_error(exc)
            return
        maintenance.flush_dns()
        self._refresh_hosts_status()
        self.notice.show_message("Hosts", "Блок zapret удалён, кэш DNS сброшен.")

    def _open_hosts(self) -> None:
        import subprocess

        path = str(maintenance.HOSTS_PATH)
        if winutil.is_admin() or maintenance.hosts_writable():
            subprocess.Popen(["notepad.exe", path])
            return
        if not winutil.run_elevated("notepad.exe", [path]):
            QMessageBox.warning(
                self,
                "Hosts",
                "Без прав администратора Notepad не сохранит изменения. "
                "Перезапустите приложение от имени администратора.",
            )

    # ------------------------------------------------------------ fakes tab
    def _build_fakes_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        hint = QLabel(
            "ACTIVE_DISCORD_UDP.bin и ACTIVE_GAME_UDP.bin — файлы, которые "
            "подставляют стратегии. Можно заменить их на любой фейк из bin."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("Фейк для Discord:"), 0, 0)
        self.discord_fake = QComboBox()
        grid.addWidget(self.discord_fake, 0, 1)
        grid.addWidget(QLabel("Фейк для игр:"), 1, 0)
        self.game_fake = QComboBox()
        grid.addWidget(self.game_fake, 1, 1)
        layout.addLayout(grid)

        self.fake_status = QLabel("—")
        self.fake_status.setObjectName("sub")
        self.fake_status.setWordWrap(True)
        layout.addWidget(self.fake_status)

        apply_button = QPushButton("Применить и перезапустить службу")
        apply_button.clicked.connect(self._apply_fakes)
        layout.addWidget(apply_button)
        layout.addStretch(1)
        self._refresh_fakes()
        return page

    def _refresh_fakes(self) -> None:
        candidates = maintenance.fake_candidates(self._root)
        active = maintenance.active_fakes(self._root)
        for combo, key in ((self.discord_fake, "discord"), (self.game_fake, "game")):
            combo.clear()
            combo.addItem("— не менять —", "")
            for path in candidates:
                combo.addItem(path.name, path.name)
            index = combo.findData(active.get(key) or "")
            combo.setCurrentIndex(max(0, index))
        self.fake_status.setText(
            "Сейчас: Discord — {0}, игры — {1}".format(
                active.get("discord") or "не определён",
                active.get("game") or "не определён",
            )
        )

    def _apply_fakes(self) -> None:
        discord = self.discord_fake.currentData() or None
        game = self.game_fake.currentData() or None
        if not discord and not game:
            return
        try:
            maintenance.set_active_fakes(self._root, discord, game)
        except (OSError, maintenance.MaintenanceError) as exc:
            QMessageBox.warning(self, "Фейки", str(exc))
            return
        self._refresh_fakes()
        if winutil.service_state() != "RUNNING":
            self.notice.show_message(
                "Фейки",
                "Файлы заменены. Служба не запущена — изменения применятся "
                "при следующем запуске.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Фейки",
            "Файлы заменены. Перезапустить службу zapret сейчас, чтобы "
            "применить изменения?\n\nОбход DPI на несколько секунд прервётся.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if winutil.stop_service() and winutil.start_service():
            self.notice.show_message("Фейки", "Служба перезапущена с новыми фейками.")
        else:
            QMessageBox.warning(
                self,
                "Фейки",
                "Не удалось перезапустить службу. Переустановите стратегию "
                "кнопкой «Сделать текущей».",
            )

    # ------------------------------------------------------ diagnostics tab
    def _build_diagnostics_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        self.diag_text = QTextEdit()
        self.diag_text.setMinimumHeight(240)
        self.diag_text.setReadOnly(True)
        self.diag_text.setPlaceholderText(
            "Нажмите «Проверить», чтобы увидеть состояние zapret."
        )
        layout.addWidget(self.diag_text, 1)

        row = QHBoxLayout()
        run_button = QPushButton("Проверить")
        run_button.setObjectName("primary")
        run_button.clicked.connect(self._run_diagnostics)
        row.addWidget(run_button)
        environment = QPushButton("Проверка окружения…")
        environment.clicked.connect(self._open_environment)
        row.addWidget(environment)
        timestamps = QPushButton("Включить метки времени TCP")
        timestamps.clicked.connect(self._enable_timestamps)
        row.addWidget(timestamps)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _open_environment(self) -> None:
        dialog = EnvironmentDialog(self._root, self)
        dialog.exec()
        dialog.deleteLater()

    def _run_diagnostics(self) -> None:
        self._diagnostic_report = maintenance.diagnostics(self._root)
        self._render_diagnostics()

    def _render_diagnostics(self, *_args) -> None:
        if not self._diagnostic_report:
            return
        theme = theme_colors()
        colors = {
            "ok": theme["success"],
            "warn": theme["warning"],
            "error": theme["error"],
            "info": theme["muted"],
        }
        marks = {"ok": "✓", "warn": "!", "error": "✕", "info": "·"}
        parts = []
        for level, text in self._diagnostic_report:
            parts.append(
                f"<p style='margin:4px 0;color:{colors.get(level, theme['text'])}'>"
                f"{marks.get(level, '·')} {html.escape(text)}</p>"
            )
        self.diag_text.setHtml("".join(parts))

    def _enable_timestamps(self) -> None:
        ok, output = maintenance.enable_tcp_timestamps()
        if ok:
            self.notice.show_message("Диагностика", "Метки времени TCP включены.")
            self._run_diagnostics()
        else:
            QMessageBox.warning(
                self,
                "Диагностика",
                "Не удалось включить метки времени TCP.\n" + output,
            )

