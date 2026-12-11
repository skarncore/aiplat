from __future__ import annotations

import pytest

from aiplat.memory import CONFIRMED, HYPOTHESIS, STALE, SqliteMemory


@pytest.fixture
def memory(db):
    return SqliteMemory(db)


def test_knowledge_is_project_scoped(repo, project, memory, tmp_path):
    other = repo.create_project("other", str(tmp_path / "other"))

    saved = memory.add(
        project.id,
        "События публикуются через outbox-таблицу",
        kind="decision",
        status=CONFIRMED,
        source_type="human",
        source_ref="docs/adr-001.md",
    )

    assert [item.id for item in memory.search(project.id, "outbox")] == [saved.id]
    assert memory.search(other.id, "outbox") == []
    with pytest.raises(KeyError):
        memory.get(other.id, saved.id)


def test_hypothesis_differs_from_confirmed(memory, project):
    hypothesis = memory.add(project.id, "Возможно, кеш стоит заменить", status=HYPOTHESIS)
    fact = memory.add(project.id, "Кеш инвалидируется по TTL", status=CONFIRMED, source_type="code")

    assert hypothesis.confidence < fact.confidence
    statuses = {item.status for item in memory.search(project.id)}
    assert statuses == {HYPOTHESIS, CONFIRMED}


def test_stale_knowledge_is_hidden_but_recoverable(memory, project):
    saved = memory.add(project.id, "Сборка идёт через Gradle", status=CONFIRMED)
    memory.mark_stale(project.id, saved.id)

    assert memory.search(project.id) == []
    stale = memory.search(project.id, include_stale=True)
    assert stale[0].status == STALE
    assert stale[0].valid_to is not None


def test_supersede_links_versions(memory, project):
    old = memory.add(project.id, "Сборка идёт через Gradle", status=CONFIRMED)
    new = memory.supersede(
        project.id,
        old.id,
        "Сборка переехала на Maven",
        status=CONFIRMED,
        source_type="human",
    )

    assert memory.get(project.id, old.id).superseded_by == new.id
    assert memory.get(project.id, old.id).status == STALE
    assert [item.id for item in memory.search(project.id)] == [new.id]


def test_rejects_invalid_input(memory, project):
    with pytest.raises(ValueError):
        memory.add(project.id, "   ")
    with pytest.raises(ValueError):
        memory.add(project.id, "факт", status="maybe")
    with pytest.raises(ValueError):
        memory.add(project.id, "факт", confidence=2.0)
    with pytest.raises(KeyError):
        memory.add("prj_missing", "факт")


def _symbol(db, project_id, symbol_id="pkg.Service.save"):
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO code_symbols(project_id, symbol_id, language, kind, name, "
            "qualified_name, file_path, start_line, end_line, module) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project_id,
                symbol_id,
                "python",
                "method",
                "save",
                "pkg.Service.save",
                "pkg/service.py",
                1,
                2,
                "pkg",
            ),
        )
    return symbol_id


def test_knowledge_links_to_symbol_and_filters(memory, db, project):
    symbol_id = _symbol(db, project.id)
    linked = memory.add(
        project.id,
        "save валидирует входные данные",
        status=CONFIRMED,
        symbol_id=symbol_id,
    )
    memory.add(project.id, "Проект использует SQLite", status=CONFIRMED)

    assert linked.symbol_ids == (symbol_id,)
    assert memory.get(project.id, linked.id).symbol_ids == (symbol_id,)
    assert linked.to_dict()["symbol_ids"] == [symbol_id]

    found = memory.search(project.id, symbol_id=symbol_id)
    assert [item.id for item in found] == [linked.id]
    assert found[0].symbol_ids == (symbol_id,)
    assert len(memory.search(project.id)) == 2


def test_symbol_filter_is_project_scoped(memory, repo, db, project, tmp_path):
    symbol_id = _symbol(db, project.id)
    mine = memory.add(project.id, "моё знание", status=CONFIRMED, symbol_id=symbol_id)

    other = repo.create_project("other", str(tmp_path / "other"))
    foreign = memory.add(
        other.id, "чужое знание", status=CONFIRMED, symbol_id=symbol_id
    )

    assert [
        item.id for item in memory.search(project.id, symbol_id=symbol_id)
    ] == [mine.id]
    assert [
        item.id for item in memory.search(other.id, symbol_id=symbol_id)
    ] == [foreign.id]


def test_supersede_keeps_symbol_link(memory, db, project):
    symbol_id = _symbol(db, project.id)
    old = memory.add(project.id, "старое правило", status=CONFIRMED, symbol_id=symbol_id)
    new = memory.supersede(
        project.id,
        old.id,
        "новое правило",
        status=CONFIRMED,
        source_type="human",
    )

    assert new.symbol_ids == (symbol_id,)
    assert memory.get(project.id, old.id).status == STALE
    assert [item.id for item in memory.search(project.id, symbol_id=symbol_id)] == [new.id]
    stale = memory.search(project.id, symbol_id=symbol_id, include_stale=True)
    assert {item.id for item in stale} == {old.id, new.id}


def test_stale_knowledge_keeps_symbol_link(memory, db, project):
    symbol_id = _symbol(db, project.id)
    saved = memory.add(project.id, "устаревшее правило", status=CONFIRMED, symbol_id=symbol_id)
    memory.mark_stale(project.id, saved.id)

    assert memory.search(project.id, symbol_id=symbol_id) == []
    stale = memory.search(project.id, symbol_id=symbol_id, include_stale=True)
    assert [item.id for item in stale] == [saved.id]
    assert stale[0].symbol_ids == (symbol_id,)


def test_old_database_gets_symbol_link_table(tmp_path):
    from aiplat.storage import Database

    path = tmp_path / "old.db"
    old = Database(path)
    old.conn.execute("DROP TABLE knowledge_symbols")
    old.close()

    reopened = Database(path)
    try:
        row = reopened.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_symbols'"
        ).fetchone()
        assert row is not None
        version = reopened.conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert version["value"] == "6"
    finally:
        reopened.close()
