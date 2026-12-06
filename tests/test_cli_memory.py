from __future__ import annotations

import json

from aiplat.cli import main


def test_cli_memory_get_list_supersede_stale(tmp_path, capsys):
    root = tmp_path / "memory"
    root.mkdir()

    assert (
        main(
            [
                "--root",
                str(root),
                "memory",
                "add",
                "D-001: выбран SQLite",
                "--kind",
                "decision",
                "--confirmed",
                "--ref",
                "docs/DECISIONS.md#d-001",
                "--decision-id",
                "D-001",
                "--meta",
                '{"area": "storage"}',
            ]
        )
        == 0
    )
    added = json.loads(capsys.readouterr().out)
    old_id = added["id"]
    assert added["meta"]["decision_id"] == "D-001"
    assert added["meta"]["area"] == "storage"

    assert main(["--root", str(root), "memory", "get", "--id", old_id]) == 0
    assert json.loads(capsys.readouterr().out)["statement"].startswith("D-001")

    assert (
        main(
            [
                "--root",
                str(root),
                "memory",
                "list",
                "--decision-id",
                "D-001",
            ]
        )
        == 0
    )
    listed = json.loads(capsys.readouterr().out)
    assert listed["count"] == 1
    assert listed["items"][0]["id"] == old_id

    assert (
        main(
            [
                "--root",
                str(root),
                "memory",
                "supersede",
                "--id",
                old_id,
                "--text",
                "D-001: выбран SQLite в WAL",
                "--reason",
                "уточнение",
                "--confirmed",
                "--ref",
                "session:test",
            ]
        )
        == 0
    )
    replaced = json.loads(capsys.readouterr().out)
    new_id = replaced["id"]
    assert replaced["superseded"] == old_id
    assert replaced["meta"]["supersedes"] == old_id
    assert replaced["meta"]["supersede_reason"] == "уточнение"

    assert main(["--root", str(root), "memory", "get", "--id", old_id]) == 0
    old = json.loads(capsys.readouterr().out)
    assert old["status"] == "stale"
    assert old["superseded_by"] == new_id

    assert (
        main(
            [
                "--root",
                str(root),
                "memory",
                "stale",
                "--id",
                new_id,
                "--reason",
                "передумали",
            ]
        )
        == 0
    )
    stale = json.loads(capsys.readouterr().out)
    assert stale["status"] == "stale"
    assert stale["meta"]["stale_reason"] == "передумали"
    assert stale["marked_stale"] is True
