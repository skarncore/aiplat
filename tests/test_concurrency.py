from __future__ import annotations

import threading

from aiplat import Plan, StepSpec
from aiplat.storage import Database
from aiplat.tasks import TaskRepository


def test_concurrent_connections_do_not_hit_database_locked(tmp_path):
    path = tmp_path / "state.db"
    db = Database(path)
    repo = TaskRepository(db)
    project = repo.create_project("shared", str(tmp_path))
    db.close()

    workers = 8
    per_worker = 5
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            local = Database(path)
            try:
                local_repo = TaskRepository(local)
                barrier.wait(timeout=10)
                for item in range(per_worker):
                    local_repo.create_task(
                        project.id,
                        f"w{index}-{item}",
                        Plan((StepSpec("s", "s"),)),
                    )
            finally:
                local.close()
        except BaseException as error:  # noqa: BLE001 — ошибку проверяем утверждением
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []

    check = Database(path)
    try:
        tasks = TaskRepository(check).list_tasks(project.id)
    finally:
        check.close()

    assert len(tasks) == workers * per_worker
    assert len({task.id for task in tasks}) == workers * per_worker
