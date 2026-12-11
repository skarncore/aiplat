from __future__ import annotations

import json

from aiplat.cli import main
from aiplat.codeintel import CodeIntel
from aiplat.storage import Database


def _prepare(tmp_path):
    root = tmp_path / "brief"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    assert main(["--root", str(root), "index"]) == 0
    return root


def _fail_check_stale(*args, **kwargs):
    raise AssertionError("brief must not call check_stale")


def test_cli_brief_uses_snapshot_without_check_stale(tmp_path, capsys, monkeypatch):
    root = _prepare(tmp_path)
    capsys.readouterr()

    monkeypatch.setattr(CodeIntel, "check_stale", _fail_check_stale)

    assert main(["--root", str(root), "brief"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["index"]["stale"] is False
    assert payload["index"]["coverage"] == 1.0


def test_cli_brief_stale_snapshot_reports_null_coverage(tmp_path, capsys, monkeypatch):
    root = _prepare(tmp_path)
    capsys.readouterr()

    db = Database(root / ".aiplat" / "state.db")
    db.conn.execute("UPDATE index_meta SET stale = 1")
    db.close()

    monkeypatch.setattr(CodeIntel, "check_stale", _fail_check_stale)

    assert main(["--root", str(root), "brief"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["index"]["stale"] is True
    assert payload["index"]["coverage"] is None
