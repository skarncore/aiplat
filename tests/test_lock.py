from __future__ import annotations

from pathlib import Path

from aiplat.codeintel.lock import index_lock


def test_index_lock_creates_lock_file(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    db_path.write_bytes(b"")

    with index_lock(db_path):
        assert (tmp_path / "state.db.lock").is_file()

    assert db_path.exists()
