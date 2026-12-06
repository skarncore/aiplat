"""Общие правила обхода каталогов для всех языковых адаптеров.

Модуль намеренно не зависит от адаптеров: иначе registry и java импортируют
друг друга.
"""

from __future__ import annotations

import os

# Фикстуры — не исходники проекта. Их индексируют только явно: когда корень
# сам находится внутри fixtures (тесты адаптеров) или через переменную окружения.
FIXTURE_DIR = "fixtures"


def include_fixtures() -> bool:
    """Разрешить обход каталогов fixtures (по умолчанию выключено)."""
    return os.environ.get("AIPLAT_INCLUDE_FIXTURES", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
