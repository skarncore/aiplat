"""Тесты улучшенного поиска памяти (FTS5 trigram)."""

from __future__ import annotations

import sqlite3

from aiplat import Database, TaskRepository
from aiplat.memory import CONFIRMED, SqliteMemory


def _memory(db, repo, tmp_path):
    project = repo.create_project("search", str(tmp_path / "search"))
    return project, SqliteMemory(db)


def test_search_finds_russian_word_forms(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "Тестирование памяти проекта", status=CONFIRMED)
    memory.add(project.id, "Сборка идёт через Gradle", status=CONFIRMED)

    assert [item.statement for item in memory.search(project.id, "тест")] == [
        "Тестирование памяти проекта"
    ]


def test_search_normalizes_yo(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "Ёлка и новогодние огни", status=CONFIRMED)

    assert len(memory.search(project.id, "елка")) == 1
    assert len(memory.search(project.id, "ёлка")) == 1


def test_search_multi_token_uses_or(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "Память проекта", status=CONFIRMED)
    memory.add(project.id, "Тесты проходят", status=CONFIRMED)

    found = {item.statement for item in memory.search(project.id, "память тест")}
    assert found == {"Память проекта", "Тесты проходят"}


def test_search_synonym_structure(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "Каталоги репозитория описаны в docs", status=CONFIRMED)

    assert [item.statement for item in memory.search(project.id, "структура")] == [
        "Каталоги репозитория описаны в docs"
    ]


def test_search_short_query_falls_back_to_like(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "ok", status=CONFIRMED)

    assert [item.statement for item in memory.search(project.id, "ok")] == ["ok"]


def test_search_filters_still_apply(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    memory.add(project.id, "Тест решения", kind="decision", status=CONFIRMED)
    memory.add(project.id, "Тест факта", kind="fact", status=CONFIRMED)

    found = memory.search(project.id, "тест", kinds=["decision"])
    assert [item.statement for item in found] == ["Тест решения"]


def test_fts_updates_on_statement_change(db, repo, tmp_path):
    project, memory = _memory(db, repo, tmp_path)
    saved = memory.add(project.id, "Старая формулировка", status=CONFIRMED)

    db.conn.execute(
        "UPDATE knowledge SET statement = ? WHERE id = ?",
        ("Новая формулировка", saved.id),
    )

    assert [item.id for item in memory.search(project.id, "новая")] == [saved.id]
    assert memory.search(project.id, "старая") == []


def test_schema_migration_backfills_fts(tmp_path):
    path = tmp_path / "state.db"
    db = Database(path)
    try:
        repo = TaskRepository(db)
        project = repo.create_project("migrate", str(tmp_path / "migrate"))
        SqliteMemory(db).add(project.id, "Миграция памяти", status=CONFIRMED)
    finally:
        db.close()

    con = sqlite3.connect(path)
    con.execute("DELETE FROM knowledge_fts")
    con.execute("UPDATE schema_meta SET value = '4' WHERE key = 'schema_version'")
    con.commit()
    con.close()

    reopened = Database(path)
    try:
        project = TaskRepository(reopened).get_project_by_root(
            (tmp_path / "migrate").resolve()
        )
        assert project is not None
        found = SqliteMemory(reopened).search(project.id, "миграция")
        assert [item.statement for item in found] == ["Миграция памяти"]
        version = reopened.conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert version["value"] == "5"
    finally:
        reopened.close()
