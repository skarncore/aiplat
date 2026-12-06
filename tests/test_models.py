from __future__ import annotations

import pytest

from aiplat import Plan, StepSpec


def test_plan_orders_dependencies():
    plan = Plan(
        (
            StepSpec("c", "C", depends_on=("b",)),
            StepSpec("a", "A"),
            StepSpec("b", "B", depends_on=("a",)),
        )
    )
    assert [step.id for step in plan.topological_order()] == ["a", "b", "c"]


def test_plan_rejects_cycle():
    with pytest.raises(ValueError, match="цикл"):
        Plan(
            (
                StepSpec("a", "A", depends_on=("b",)),
                StepSpec("b", "B", depends_on=("a",)),
            )
        )


def test_plan_rejects_unknown_dependency():
    with pytest.raises(ValueError, match="неизвестного шага"):
        Plan((StepSpec("a", "A", depends_on=("ghost",)),))


def test_plan_rejects_duplicates():
    with pytest.raises(ValueError, match="повторяющиеся"):
        Plan((StepSpec("a", "A"), StepSpec("a", "A again")))


def test_plan_rejects_self_dependency():
    with pytest.raises(ValueError, match="сам от себя"):
        Plan((StepSpec("a", "A", depends_on=("a",)),))


def test_project_requires_existing_id(repo):
    with pytest.raises(KeyError):
        repo.get_project("prj_missing")
