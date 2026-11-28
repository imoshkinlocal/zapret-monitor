"""Update orchestration independent of Qt, with injectable checks."""

from pathlib import Path
import time

from . import strategies, testrunner, updater, winutil, listmerge, maintenance


class UpdateError(RuntimeError):
    pass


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
        raise UpdateError("Не удалось остановить службу zapret.")
    if winutil.winws_running():
        log("[monitor] Завершаю оставшиеся процессы winws.exe / winws2.exe…")
        winutil.kill_winws()
    if winutil.winws_running():
        raise UpdateError("Процесс winws.exe / winws2.exe всё ещё работает.")


def resume(manifest, root, log):
    strategy = manifest["strategy"]
    if strategy:
        if not strategies.find_strategy_file(root, strategy):
            raise UpdateError(f"Не найдена сохранённая стратегия: {strategy}")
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
            raise UpdateError("Не удалось запустить службу zapret.")
    else:
        stop(log)


def update(
    root,
    target,
    *,
    strategy,
    full_check,
    run_tests,
    log,
    cancel,
    progress=None,
    phase=lambda text: None,
    refresh_network_lists=False,
):
    root = Path(root)
    was_running = winutil.service_state() == "RUNNING"
    check_all = bool(full_check or not strategy)
    total = 4 if refresh_network_lists else 3
    step = 0

    def next_phase(text):
        nonlocal step
        step += 1
        phase(f"{step} из {total} · {text}")

    data = {
        "outcome": None,
        "run": None,
        "full_check": check_all,
        "old_strategy": strategy,
        "old_exists": bool(strategy),
        "was_running": was_running,
        "error": None,
        "changed": False,
        "network_lists_refreshed": False,
        "hosts_state": None,
        "hosts_checked": bool(refresh_network_lists),
    }
    changed = False
    try:
        if cancel.is_set():
            raise UpdateError("Обновление отменено до установки.")
        next_phase("Останавливаем zapret и устанавливаем обновление")
        # From here even a failed stop may have changed the service state.
        changed = True
        stop(log)
        outcome = updater.update_files(root, target, log=log, progress=progress)
        data["outcome"] = outcome
        if refresh_network_lists:
            next_phase("Обновляем hosts и IPSet из источников service.bat")
            hosts = maintenance.fetch_hosts()
            if not maintenance._mapping_lines(hosts):
                raise UpdateError("В скачанном hosts нет записей IP → домен.")
            count = maintenance.update_ipset(root, log)
            updater._refresh_ipset_backup(root)
            maintenance.apply_hosts(hosts)
            if maintenance.hosts_state(hosts) != "current":
                raise UpdateError("Не удалось проверить новый блок zapret в hosts.")
            data["network_lists_refreshed"] = True
            data["hosts_state"] = "current"
            maintenance.flush_dns()
            log(f"[monitor] Обновлены блок zapret в hosts и IPSet ({count} адресов).")
        if cancel.is_set():
            raise UpdateError("Обновление отменено после установки файлов.")
        if strategy and not strategies.find_strategy_file(root, strategy):
            raise UpdateError(
                f"В новой версии отсутствует ваша стратегия {strategy}. "
                "Выберите другую стратегию на вкладке «Стратегии»."
            )
        next_phase("Проверяем " + ("все стратегии" if check_all else "текущую стратегию"))
        run = run_tests(log, cancel, "all" if check_all else "select",
                        None if check_all else [strategy], show_progress=True)
        data["run"] = run
        if run.cancelled or cancel.is_set():
            raise UpdateError("Проверка отменена. Новая версия установлена, но не проверена.")
        if run.exit_code != 0 or run.result is None:
            raise UpdateError("Проверка новой версии завершилась ошибкой или не дала результатов.")
        score = run.result.score_for(strategy) if strategy else run.result.best_score
        if score is None or score.total == 0 or score.ok == 0:
            raise UpdateError(
                "Новая версия не подтвердила доступность целей "
                "для текущей стратегии. Возможны также проблемы сети."
            )
        listmerge.verify(root, outcome.list_hashes)
    except Exception as exc:
        data["error"] = str(exc)
        log(f"[ERROR] {data['error']}")
    finally:
        if changed:
            try:
                next_phase("Возвращаем службу и проверяем запуск")
                stop(log)  # Test processes must not interfere with the real service.
                resume({"strategy": strategy, "was_running": was_running}, root, log)
            except Exception as exc:
                log(f"[ERROR] Не удалось вернуть службу: {exc}")
                if data["error"]:
                    data["error"] += f"\nСлужба не восстановлена: {exc}"
                else:
                    data["error"] = f"Служба не восстановлена: {exc}"

    data["changed"] = changed
    if data["hosts_state"] is None:
        # The option was off or the refresh failed: report what is actually in
        # the file instead of implying that the block was updated.
        try:
            data["hosts_state"] = maintenance.hosts_state()
        except Exception:
            data["hosts_state"] = None
    return data
