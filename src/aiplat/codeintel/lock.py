"""Файловый lock индексации: MCP-сервер и CLI не должны индексировать одновременно."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def _lock_posix(handle) -> None:
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_posix(handle) -> None:
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _lock_windows(handle) -> None:
    import msvcrt

    # msvcrt.locking требует ненулевой диапазон; файл lock может быть пустым.
    handle.seek(0, 2)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)


def _unlock_windows(handle) -> None:
    import msvcrt

    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def index_lock(db_path: str | Path) -> Iterator[None]:
    """Сериализует переиндексацию одного проекта через `<db>.lock`.

    На POSIX используется ``fcntl.flock``, на Windows — ``msvcrt.locking``.
    Без платформенного API блокировка невозможна; в этом случае поведение
    остаётся прежним (no-op), но на поддерживаемых платформах гонки нет.
    """
    path = Path(db_path)
    try:
        import fcntl  # noqa: F401
    except ImportError:
        try:
            import msvcrt  # noqa: F401
        except ImportError:  # pragma: no cover — экзотическая платформа
            yield
            return
        windows = True
    else:
        windows = False

    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if windows:
            _lock_windows(handle)
        else:
            _lock_posix(handle)
        try:
            yield
        finally:
            if windows:
                _unlock_windows(handle)
            else:
                _unlock_posix(handle)
