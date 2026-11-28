"""Update/recovery orchestration independent of Qt, with injectable checks."""

from pathlib import Path
import time

from . import recovery, strategies, testrunner, updater, winutil, listmerge, maintenance


def wait_for_process(timeout=10):
    deadline = time.monotonic() + timeout
    while True:
        if winutil.winws_running():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def stop(log):
    if not winutil.stop_service():
        raise recovery.RecoveryError("Не удалось остановить службу zapret; файлы не заменены.")
    if winutil.winws_running():
        log("[monitor] Завершаю оставшиеся процессы winws.exe / winws2.exe…")
        winutil.kill_winws()
    if winutil.winws_running():
        raise recovery.RecoveryError("Процесс winws.exe / winws2.exe всё ещё работает; файлы не заменены.")


def resume(manifest, root, log):
    strategy = manifest["strategy"]
    if strategy:
        if not strategies.find_strategy_file(root, strategy):
            raise recovery.RecoveryError(f"Не найдена сохранённая стратегия: {strategy}")
        # Upstream renames its binary (winws.exe -> winws2.exe), so a service
        # created by an older build may point at a file the update just removed.
        if winutil.service_needs_reinstall(root):
            log(
                "[monitor] Служба ссылается на отсутствующий файл "
                f"{winutil.service_binary()}. Переустанавливаю её на {strategy}…"
            )
            testrunner.install_strategy(root, strategy, log)
        elif strategies.normalize(winutil.installed_strategy()) != strategies.normalize(strategy):
            testrunner.install_strategy(root, strategy, log)
    if manifest["was_running"]:
        if not winutil.start_service() or not wait_for_process() or winutil.service_state() != "RUNNING":
            raise recovery.RecoveryError("Файлы восстановлены, но службу zapret не удалось запустить.")
    else:
        stop(log)


def restore_point(backup, root, log, phase=lambda text: None):
    # Validate every byte before stopping a working service.
    manifest = recovery.inspect(backup, root)
    phase("Восстановление: останавливаем службу")
    stop(log)
    driver_stopped = winutil.stop_driver()
    try:
        phase("Восстановление: возвращаем файлы, настройки и списки")
        recovery.restore(backup, root, log)
    finally:
        if driver_stopped and not winutil.start_driver():
            log("[WARN] Драйвер не запущен отдельно; пробуем запуск через службу.")
    phase("Восстановление: возвращаем прежнее состояние службы")
    resume(manifest, root, log)
    return manifest


def update(root, target, *, strategy, full_check, run_tests, log, cancel,
           progress=None, phase=lambda text: None, refresh_network_lists=False,
           cleanup_backup=False):
    root = Path(root)
    was_running = winutil.service_state() == "RUNNING"
    phase("1 из 4 · Создаём и проверяем резервную копию")
    backup = recovery.create(root, strategy=strategy, was_running=was_running,
                             capture_hosts=refresh_network_lists)
    log(f"[monitor] Точка восстановления: {backup}")
    changed = False
    hosts_state: str | None = None
    try:
        if cancel.is_set():
            raise recovery.RecoveryError("Обновление отменено до установки.")
        phase("2 из 4 · Останавливаем zapret и устанавливаем обновление")
        # From here even a failed stop may have changed the service state.
        changed = True
        stop(log)
        outcome = updater.update_files(root, target, log=log, progress=progress,
                                       backup=backup, restore_on_error=False)
        if refresh_network_lists:
            phase("2 из 4 · Обновляем hosts и IPSet из источников service.bat")
            hosts = maintenance.fetch_hosts()
            if not maintenance._mapping_lines(hosts):
                raise recovery.RecoveryError("В скачанном hosts нет записей IP → домен.")
            count = maintenance.update_ipset(root, log)
            updater._refresh_ipset_backup(root)
            maintenance.apply_hosts(hosts)
            if maintenance.hosts_state(hosts) != "current":
                raise recovery.RecoveryError("Не удалось проверить новый блок zapret в hosts.")
            hosts_state = "current"
            maintenance.flush_dns()
            log(f"[monitor] Обновлены блок zapret в hosts и IPSet ({count} адресов).")
        if cancel.is_set():
            raise recovery.RecoveryError("Обновление отменено. Возвращаем прежнюю версию.")
        if strategy and not strategies.find_strategy_file(root, strategy):
            raise recovery.RecoveryError(
                f"В новой версии отсутствует ваша стратегия {strategy}. "
                "Для безопасного обновления сначала выберите другую стратегию."
            )
        phase("3 из 4 · Проверяем " + ("все стратегии" if full_check or not strategy else "текущую стратегию"))
        check_all = full_check or not strategy
        run = run_tests(log, cancel, "all" if check_all else "select",
                        None if check_all else [strategy], show_progress=True)
        if run.cancelled or cancel.is_set():
            raise recovery.RecoveryError("Проверка отменена. Возвращаем прежнюю версию.")
        if run.exit_code != 0 or run.result is None:
            raise recovery.RecoveryError("Проверка новой версии завершилась ошибкой или не дала результатов.")
        score = run.result.score_for(strategy) if strategy else run.result.best_score
        if score is None or score.total == 0 or score.ok == 0:
            raise recovery.RecoveryError(
                "Новая версия не подтвердила доступность целей "
                "для текущей стратегии. Возможны также проблемы сети."
            )
        phase("4 из 4 · Возвращаем службу и проверяем запуск")
        recovery.verify_user_data(backup, root, outcome.list_hashes)
        listmerge.verify(root, outcome.list_hashes)
        stop(log)  # Test processes must not interfere with the real service.
        resume({"strategy": strategy, "was_running": was_running}, root, log)
        if hosts_state is None:
            # The option was off: report what is actually in the file instead
            # of implying that the block was updated.
            hosts_state = maintenance.hosts_state()
        data = {"outcome": outcome, "run": run, "full_check": check_all,
                "old_strategy": strategy, "old_exists": bool(strategy),
                "was_running": was_running, "backup": backup, "rolled_back": False,
                "network_lists_refreshed": refresh_network_lists,
                "hosts_state": hosts_state,
                "hosts_checked": bool(refresh_network_lists),
                "backup_deleted": False}
    except Exception as exc:
        if not changed:
            return {"rolled_back": True, "backup": backup, "error": str(exc), "unchanged": True}
        log(f"[ERROR] Обновление не принято: {exc}")
        phase("Обновление не удалось · Возвращаем прежнюю версию")
        try:
            restore_point(backup, root, log, phase)
        except Exception as restore_error:
            raise recovery.RecoveryError(
                f"Обновление не удалось: {exc}\n\n"
                f"Автоматическое восстановление не завершено: {restore_error}\n"
                f"Резервная копия: {backup}\n"
                "Закройте программы, использующие zapret, и повторите через «Восстановить версию…»."
            ) from restore_error
        return {"rolled_back": True, "backup": backup, "error": str(exc)}

    # Cleanup is deliberately outside the rollback handler: failing to delete
    # a ZIP must never undo a healthy update, nor try to restore a deleted ZIP.
    if cleanup_backup:
        if strategy and was_running and score.health >= .85 and not outcome.list_conflicts:
            try:
                recovery.delete_update_copy(backup, root)
                data["backup_deleted"] = True
                log("[monitor] Проверки успешны, служба работает. Копия этого обновления удалена.")
            except (OSError, recovery.RecoveryError) as exc:
                data["backup_kept_reason"] = f"Не удалось удалить копию: {exc}"
                log(f"[WARN] {data['backup_kept_reason']}")
        else:
            data["backup_kept_reason"] = (
                "Копия сохранена: для удаления нужны ≥85% успешных целей текущей стратегии, "
                "успешный запуск службы и отсутствие конфликтов списков."
            )
    return data


def manual_restore(backup, root, *, strategy, log, phase=lambda text: None):
    selected = recovery.inspect(backup, root)
    phase("Создаём страховочную копию текущего состояния")
    safety = recovery.create(root, strategy=strategy,
                              was_running=winutil.service_state() == "RUNNING", kind="safety",
                              capture_hosts="system/zapret-hosts-block.txt" in selected["files"])
    try:
        manifest = restore_point(backup, root, log, phase)
    except Exception as exc:
        try:
            restore_point(safety, root, log, phase)
        except Exception as safety_error:
            raise recovery.RecoveryError(
                f"Восстановление не завершено: {exc}\n"
                f"Не удалось вернуть исходное состояние: {safety_error}\n"
                f"Страховочная копия: {safety}"
            ) from safety_error
        raise recovery.RecoveryError(
            f"Выбранная копия не восстановлена: {exc}\n"
            f"Возвращено состояние перед попыткой восстановления. Копия: {safety}"
        ) from exc
    return {"manifest": manifest, "backup": Path(backup), "safety": safety}
