"""Файловый lock индексации: MCP-сервер и CLI не должны индексировать одновременно."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def index_lock(db_path: str | Path) -> Iterator[None]:
    """Сериализует переиндексацию одного проекта через `<db>.lock`."""
    path = Path(db_path)
    try:
        import fcntl
    except ImportError:  # pragma: no cover — Windows
        yield
        return

    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
