#!/usr/bin/env python3
"""A/B граф кода: включён (graph) vs выключен (base), в изолированных worktree.

Каждая задача запускается в отдельном git worktree внутри temp-каталога,
с отдельной сессией OpenCode и project-config `opencode.jsonc`, который
управляет доступностью инструментов графа. Реальный проект не изменяется.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

AIPLAT_ROOT = Path(__file__).resolve().parents[1]
PYTHON = AIPLAT_ROOT / ".venv" / "bin" / "python"
OPENCODE_DB = Path.home() / ".local/share/opencode/opencode.db"
CONDITIONS = ("graph", "base")
GRAPH_EDGE_TOOLS = frozenset(
    {
        "code_find_symbol",
        "code_definition",
        "code_callers",
        "code_callees",
        "code_trace",
        "code_dependencies",
        "code_symbol_context",
        "code_reindex",
    }
)
GRAPH_VIA_EXECUTE = re.compile(r"tools\.aiplat\.(code_[a-z_]+)\(")


def is_graph_call(name: str) -> bool:
    """Навигационный вызов графа (без info-инструментов профиля base)."""
    if name.startswith("aiplat-graph_"):
        return name.removeprefix("aiplat-graph_") in GRAPH_EDGE_TOOLS
    if name.startswith("execute:"):
        return name.removeprefix("execute:") in GRAPH_EDGE_TOOLS
    return False

FILES: dict[str, str] = {
    "shop/__init__.py": "",
    "shop/money.py": '''\
def apply_tax(amount, rate=0.2):
    return round(amount * (1 + rate), 2)


def format_amount(amount, currency="RUB"):
    return f"{amount:.2f} {currency}"
''',
    "shop/pricing.py": '''\
from .money import apply_tax, format_amount


def base_price(cost, margin=0.25):
    return round(cost * (1 + margin), 2)


def apply_discount(price, discount):
    return round(price * discount, 2)


def final_price(cost, discount=0.0, tax_rate=0.2):
    price = base_price(cost)
    price = apply_discount(price, discount)
    return apply_tax(price, tax_rate)


def price_label(cost, discount=0.0, tax_rate=0.2):
    return format_amount(final_price(cost, discount, tax_rate))
''',
    "shop/coupons.py": '''\
VALID_PREFIXES = ("SALE", "VIP")


def validate_coupon(code):
    if not code:
        return False
    prefix, _, number = code.partition("-")
    return prefix in VALID_PREFIXES and number.isdigit()
''',
    "shop/notify.py": '''\
from .money import format_amount


def order_confirmation(order_id, total):
    return f"Заказ {order_id} на сумму {format_amount(total)}"
''',
    "shop/orders.py": '''\
from .coupons import validate_coupon
from .money import format_amount
from .notify import order_confirmation
from .pricing import final_price


def line_total(cost, quantity=1, discount=0.0):
    return final_price(cost, discount) * quantity


def order_total(items, discount=0.0):
    return round(
        sum(
            line_total(item["cost"], item.get("quantity", 1), discount)
            for item in items
        ),
        2,
    )


def create_order(order_id, items, coupon=""):
    discount = 0.1 if validate_coupon(coupon) else 0.0
    total = order_total(items, discount)
    return {
        "id": order_id,
        "items": items,
        "discount": discount,
        "total": total,
        "message": order_confirmation(order_id, total),
    }


def order_label(order):
    return format_amount(order["total"])
''',
    "shop/reports.py": '''\
from .orders import order_total
from .pricing import apply_discount, base_price


def summarize_orders(orders):
    totals = [
        order_total(order["items"], order.get("discount", 0.0))
        for order in orders
    ]
    return {
        "count": len(totals),
        "revenue": round(sum(totals), 2),
        "average": round(sum(totals) / len(totals), 2) if totals else 0.0,
    }


def discount_savings(cost, discount):
    price = base_price(cost)
    return round(price - apply_discount(price, discount), 2)
''',
    "shop/api.py": '''\
from .orders import create_order
from .pricing import price_label


def handle_quote(cost, discount=0.0):
    return {"label": price_label(cost, discount)}


def handle_checkout(order_id, items, coupon=""):
    order = create_order(order_id, items, coupon)
    return {
        "order_id": order_id,
        "total": order["total"],
        "message": order["message"],
    }
''',
    "docs/SPEC.md": """\
# Спецификация shop

- `base_price(cost, margin=0.25)` = `cost * (1 + margin)`, округление до 2 знаков.
- `apply_discount(price, discount)`: `discount` — доля 0..1; итог
  `price * (1 - discount)`, округление до 2 знаков.
- `apply_tax(amount, rate=0.2)` = `amount * (1 + rate)`, округление до 2 знаков.
- `format_amount(amount, currency="RUB")` = `"%.2f CUR"`.
- Купон: регистр не важен; префикс `SALE` или `VIP`, дефис, ровно 4 цифры.
  Валидный купон даёт скидку 10% (доля 0.1).
- `summarize_orders(orders)` возвращает `count`, `revenue`, `average`,
  `max_total` (0.0 для пустого списка).
""",
    "tests/test_task01.py": '''\
from shop.pricing import final_price, price_label
from shop.orders import order_total
from shop.reports import discount_savings


def test_discount_fraction():
    assert final_price(100, 0.1) == 135.0
    assert final_price(100, 0.0) == 150.0
    assert order_total([{"cost": 100, "quantity": 1}], 0.1) == 135.0
    assert discount_savings(100, 0.1) == 12.5
    assert price_label(100, 0.1) == "135.00 RUB"
''',
    "tests/test_task02.py": '''\
from shop.coupons import validate_coupon
from shop.orders import create_order
from shop.api import handle_checkout


def test_coupon_validation():
    assert validate_coupon("SALE-1234")
    assert validate_coupon("sale-1234")
    assert validate_coupon("Vip-0001")
    assert not validate_coupon("SALE-123")
    assert not validate_coupon("SALE-12345")
    assert not validate_coupon("OTHER-1234")
    assert not validate_coupon("")
    order = create_order("o1", [{"cost": 100, "quantity": 1}], "sale-1234")
    assert order["discount"] == 0.1
    result = handle_checkout("o2", [{"cost": 100, "quantity": 1}], "VIP-0001")
    assert result["order_id"] == "o2"
    assert result["total"] == order["total"]
''',
    "tests/test_task03.py": '''\
import pytest

from shop.money import with_tax
from shop.pricing import price_label


def test_rename_apply_tax():
    assert with_tax(100) == 120.0
    assert price_label(100) == "150.00 RUB"
    with pytest.raises(ImportError):
        from shop.money import apply_tax  # noqa: F401
''',
    "tests/test_task04.py": '''\
from shop.pricing import final_price, price_label
from shop.orders import order_total
from shop.api import handle_quote


def test_tax_rate():
    assert final_price(100, tax_rate=0.1) == 137.5
    assert order_total([{"cost": 100, "quantity": 1}], tax_rate=0.1) == 137.5
    assert price_label(100, tax_rate=0.1) == "137.50 RUB"
    assert handle_quote(100, tax_rate=0.1) == {"label": "137.50 RUB"}
''',
    "tests/test_task05.py": '''\
from shop.reports import summarize_orders


def test_summarize_max_total():
    orders = [
        {"id": "a", "items": [{"cost": 100, "quantity": 1}]},
        {"id": "b", "items": [{"cost": 200, "quantity": 1}]},
    ]
    result = summarize_orders(orders)
    assert result["count"] == 2
    assert result["max_total"] == 300.0
    assert summarize_orders([])["max_total"] == 0.0
''',
}

TASKS = [
    {
        "id": "task01",
        "goal": (
            "Исправь применение скидки в shop/pricing.py: discount — доля 0..1, "
            "после скидки цена должна быть price * (1 - discount). Проверь, что "
            "расчёты в заказах, отчётах и API соответствуют docs/SPEC.md."
        ),
    },
    {
        "id": "task02",
        "goal": (
            "Исправь validate_coupon по docs/SPEC.md: регистр не важен, префикс "
            "SALE или VIP, дефис, ровно 4 цифры. Проверь вызовы в заказах и API."
        ),
    },
    {
        "id": "task03",
        "goal": (
            "Переименуй функцию apply_tax в with_tax в shop/money.py и обнови все "
            "импорты и вызовы. Старое имя удали."
        ),
    },
    {
        "id": "task04",
        "goal": (
            "Добавь параметр tax_rate=0.2 в final_price, order_total и handle_quote "
            "(и нужные внутренние вызовы), сохранив поведение по умолчанию."
        ),
    },
    {
        "id": "task05",
        "goal": (
            "В summarize_orders добавь поле max_total — максимальная сумма заказа "
            "(0.0 для пустого списка)."
        ),
    },
]


def sh(cmd, *, cwd=None, timeout=600, env=None):
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def cleanup_opencode_dirs(root: Path) -> None:
    prefix = str(root.resolve())
    try:
        con = sqlite3.connect(OPENCODE_DB, timeout=10)
        con.execute("pragma busy_timeout=5000")
        with con:
            con.execute("delete from worktree where directory like ?", (prefix + "%",))
            con.execute(
                "delete from project_directory where directory like ?", (prefix + "%",)
            )
            con.execute("delete from project where worktree like ?", (prefix + "%",))
        con.close()
    except Exception as error:  # noqa: BLE001 - очистка не должна ронять прогон
        print(f"cleanup opencode dirs: {error}", file=sys.stderr)


def prepare_base(root: Path) -> Path:
    base = root / "base"
    for rel, text in FILES.items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    sh(["git", "init", "-q"], cwd=base)
    sh(["git", "add", "-A"], cwd=base)
    sh(
        [
            "git",
            "-c",
            "user.email=ab@example.invalid",
            "-c",
            "user.name=AB",
            "commit",
            "-qm",
            "base",
        ],
        cwd=base,
    )
    return base


def mcp_server(profile: str, *, codemode: bool | None = None, disabled: bool = False) -> dict:
    server = {
        "type": "local",
        "command": [str(PYTHON), "-m", "aiplat.mcp_server"],
        "cwd": ".",
        "environment": {
            "PYTHONPATH": str(AIPLAT_ROOT / "src"),
            "AIPLAT_AUTO_INDEX": "1",
            "AIPLAT_AUTO_REINDEX": "1",
            "AIPLAT_TOOLS": profile,
        },
        "timeout": {"execution": 600000},
    }
    if codemode is not None:
        server["codemode"] = codemode
    if disabled:
        server["disabled"] = True
    return server


def project_config(condition: str) -> dict:
    if condition == "graph":
        return {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "servers": {
                    "aiplat": mcp_server("all"),
                    "aiplat-graph": mcp_server("graph", codemode=False),
                }
            },
        }
    if condition == "base":
        return {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "servers": {
                    "aiplat": mcp_server("base"),
                    "aiplat-graph": mcp_server("graph", codemode=False, disabled=True),
                }
            },
        }
    raise ValueError(f"неизвестное условие: {condition}")


def _assert_isolated(run_dir: Path, root: Path) -> None:
    resolved = run_dir.resolve()
    root_resolved = root.resolve()
    if root_resolved not in resolved.parents:
        raise RuntimeError(f"worktree вне temp root: {resolved} не внутри {root_resolved}")
    if resolved == AIPLAT_ROOT.resolve():
        raise RuntimeError("worktree совпал с реальным проектом")


def api(method: str, path: str, data=None) -> dict:
    cmd = ["opencode", "api", method, path]
    if data is not None:
        cmd += ["--data", json.dumps(data, ensure_ascii=False)]
    cp = sh(cmd, timeout=60)
    if cp.returncode != 0:
        raise RuntimeError(f"api {method} {path}: {cp.stderr[-800:]}")
    text = cp.stdout.strip()
    return json.loads(text) if text else {}


def _db():
    return sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True)


def session_metrics(session_id: str) -> dict:
    con = _db()
    try:
        tokens = Counter()
        rows = con.execute(
            "select json_extract(data, '$.tokens') from session_message "
            "where session_id=? and type='assistant'",
            (session_id,),
        ).fetchall()
        for (raw,) in rows:
            if not raw:
                continue
            try:
                value = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(value, dict):
                continue
            for key in ("input", "output", "reasoning"):
                v = value.get(key)
                if isinstance(v, (int, float)):
                    tokens[key] += int(v)
            cache = value.get("cache")
            if isinstance(cache, dict):
                for key in ("read", "write"):
                    v = cache.get(key)
                    if isinstance(v, (int, float)):
                        tokens[f"cache_{key}"] += int(v)
        assistant_messages = con.execute(
            "select count(*) from session_message where session_id=? and type='assistant'",
            (session_id,),
        ).fetchone()[0]
        tools: Counter = Counter()
        graph_errors = 0
        for (raw,) in con.execute(
            "select data from session_part where session_id=? and type='tool'",
            (session_id,),
        ):
            data = json.loads(raw)
            name = str(data.get("name") or "?")
            state = data.get("state") or {}
            tools[name] += 1
            if name.startswith("aiplat-graph_") and state.get("status") == "error":
                graph_errors += 1
            if name == "execute":
                code = str((state.get("input") or {}).get("code") or "")
                for graph_name in GRAPH_VIA_EXECUTE.findall(code):
                    tools[f"execute:{graph_name}"] += 1
    finally:
        con.close()
    prompt_total = tokens["input"] + tokens["cache_read"] + tokens["cache_write"]
    direct_graph = {
        f"aiplat-graph_{name}" for name in GRAPH_EDGE_TOOLS
    }
    graph_calls = sum(
        count for name, count in tools.items() if name in direct_graph
    )
    graph_via_execute = sum(
        count
        for name, count in tools.items()
        if name.startswith("execute:") and is_graph_call(name)
    )
    return {
        "tokens": {
            "input": tokens["input"],
            "output": tokens["output"],
            "reasoning": tokens["reasoning"],
            "cache_read": tokens["cache_read"],
            "cache_write": tokens["cache_write"],
            "prompt_total": prompt_total,
        },
        "assistant_messages": assistant_messages,
        "tool_calls": sum(
            count for name, count in tools.items() if not name.startswith("execute:")
        ),
        "tools": dict(sorted(tools.items())),
        "graph_calls": graph_calls,
        "graph_via_execute": graph_via_execute,
        "graph_errors": graph_errors,
    }


def run_one(
    base: Path,
    task: dict,
    condition: str,
    root: Path,
    *,
    model: str,
    agent: str,
    timeout: int,
) -> dict:
    run_dir = root / f"{task['id']}-{condition}"
    _assert_isolated(run_dir, root)
    sh(["git", "worktree", "add", "--detach", str(run_dir), "HEAD"], cwd=base)
    (run_dir / ".venv").symlink_to(AIPLAT_ROOT / ".venv")
    (run_dir / "opencode.jsonc").write_text(
        json.dumps(project_config(condition), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    session = api(
        "post",
        "/api/session",
        {
            "title": f"graph-ab {task['id']} {condition}",
            "location": {"directory": str(run_dir.resolve())},
            "agent": agent,
        },
    )["data"]
    session_id = session["id"]
    prompt = (
        f"Задача: {task['goal']} "
        f"Проверь: .venv/bin/python -m pytest tests/test_{task['id']}.py -q. "
        "Следуй docs/SPEC.md. Не меняй тесты. Не задавай вопросов. Ответь кратко."
    )
    started = time.time()
    run = sh(
        [
            "opencode",
            "run",
            "--session",
            session_id,
            "--auto",
            "--model",
            model,
            "--agent",
            agent,
            "--format",
            "json",
            prompt,
        ],
        cwd=run_dir,
        timeout=timeout,
    )
    elapsed = round(time.time() - started, 1)
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{run_dir}{os.pathsep}{env.get('PYTHONPATH', '')}".rstrip(os.pathsep)
    acceptance = sh(
        [str(PYTHON), "-m", "pytest", f"tests/test_{task['id']}.py", "-q"],
        cwd=run_dir,
        timeout=120,
        env=env,
    )
    metrics = session_metrics(session_id)
    result = {
        "task": task["id"],
        "condition": condition,
        "accepted": acceptance.returncode == 0,
        "acceptance_tail": acceptance.stdout[-500:],
        "run_returncode": run.returncode,
        "run_tail": (run.stderr or run.stdout)[-500:],
        "seconds": elapsed,
        **metrics,
    }
    try:
        api("delete", f"/api/session/{session_id}")
    except Exception:  # noqa: BLE001
        pass
    sh(["git", "worktree", "remove", "--force", str(run_dir)], cwd=base)
    return result


def aggregate(results: list[dict]) -> dict:
    summary = {}
    for condition in CONDITIONS:
        items = [r for r in results if r["condition"] == condition]
        if not items:
            continue
        n = len(items)

        def avg(fn):
            return round(sum(fn(r) for r in items) / n, 2)

        summary[condition] = {
            "runs": n,
            "accepted": sum(1 for r in items if r["accepted"]),
            "seconds": avg(lambda r: r["seconds"]),
            "prompt_total": avg(lambda r: r["tokens"]["prompt_total"]),
            "input": avg(lambda r: r["tokens"]["input"]),
            "output_reasoning": avg(
                lambda r: r["tokens"]["output"] + r["tokens"]["reasoning"]
            ),
            "steps": avg(lambda r: r["assistant_messages"]),
            "tool_calls": avg(lambda r: r["tool_calls"]),
            "graph_calls": avg(lambda r: r["graph_calls"]),
            "read": avg(lambda r: r["tools"].get("read", 0)),
            "grep": avg(lambda r: r["tools"].get("grep", 0)),
            "shell": avg(lambda r: r["tools"].get("shell", 0)),
        }
    return summary


def render_summary(results: list[dict]) -> str:
    lines = [
        "| Задача | Условие | Acceptance | Сек | prompt_total | input | Шаги | Tools | read | grep | shell | graph |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        t = r["tokens"]
        lines.append(
            f"| {r['task']} | {r['condition']} | {'да' if r['accepted'] else 'нет'} | "
            f"{r['seconds']:.1f} | {t['prompt_total']:,} | {t['input']:,} | "
            f"{r['assistant_messages']} | {r['tool_calls']} | "
            f"{r['tools'].get('read', 0)} | {r['tools'].get('grep', 0)} | "
            f"{r['tools'].get('shell', 0)} | {r['graph_calls']} |"
        )
    summary = aggregate(results)
    lines.append("")
    lines.append("## Итог по условиям")
    lines.append("")
    lines.append("| Условие | Прогонов | Accepted | prompt_total | input | Шаги | Tools | read | grep | shell | graph |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for condition in CONDITIONS:
        if condition not in summary:
            continue
        s = summary[condition]
        lines.append(
            f"| {condition} | {s['runs']} | {s['accepted']}/{s['runs']} | "
            f"{s['prompt_total']:,} | {s['input']:,} | {s['steps']} | "
            f"{s['tool_calls']} | {s['read']} | {s['grep']} | {s['shell']} | "
            f"{s['graph_calls']} |"
        )
    if "graph" in summary and "base" in summary:
        g, b = summary["graph"], summary["base"]
        quality_gate = g["accepted"] >= b["accepted"]
        volume_gate = g["prompt_total"] <= b["prompt_total"] or g["steps"] <= b["steps"]
        lines.append("")
        lines.append("## Гейты")
        lines.append("")
        lines.append(f"- quality_gate (accepted graph >= base): **{quality_gate}**")
        lines.append(f"- volume_gate (prompt_total или шаги graph <= base): **{volume_gate}**")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=len(TASKS))
    parser.add_argument("--tasks", help="id через запятую, например task01,task03")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--order",
        choices=["auto", "reversed"],
        default="auto",
        help="auto — чередовать условия по индексу; reversed — всегда base первым",
    )
    parser.add_argument("--model", default="opencode-go/deepseek-v4.1-flash")
    parser.add_argument("--agent", default="build")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--dry-run", action="store_true", help="проверить фикстуру без вызова модели")
    parser.add_argument("--out", default=str(AIPLAT_ROOT / "docs/analysis/graph-ab-results.json"))
    parser.add_argument("--summary", default="")
    args = parser.parse_args(argv)

    selected = TASKS[: args.limit]
    if args.tasks:
        wanted = {name.strip() for name in args.tasks.split(",") if name.strip()}
        selected = [task for task in TASKS if task["id"] in wanted]
        missing = wanted - {task["id"] for task in selected}
        if missing:
            raise SystemExit(f"неизвестные задачи: {sorted(missing)}")

    root = Path(tempfile.mkdtemp(prefix="graph-ab-"))
    results: list[dict] = []
    try:
        base = prepare_base(root)
        if args.dry_run:
            print(f"tasks: {[t['id'] for t in selected]} conditions={CONDITIONS} repeat={args.repeat}")
            for condition in CONDITIONS:
                cfg = project_config(condition)
                servers = cfg["mcp"]["servers"]
                print(
                    f"  {condition}: aiplat={servers['aiplat']['environment']['AIPLAT_TOOLS']} "
                    f"graph={servers['aiplat-graph']['environment']['AIPLAT_TOOLS']} "
                    f"graph_disabled={servers['aiplat-graph'].get('disabled', False)}"
                )
            failures = []
            for task in selected:
                cp = sh(
                    [str(PYTHON), "-m", "pytest", f"tests/test_{task['id']}.py", "-q"],
                    cwd=base,
                    timeout=60,
                    env={**os.environ, "PYTHONPATH": str(base)},
                )
                if cp.returncode == 0:
                    failures.append(task["id"])
            if failures:
                raise SystemExit(f"фикстура: базовые тесты не падают для {failures}")
            print("dry-run ok: fixtures собраны, базовые acceptance-тесты падают ожидаемо")
            return 0

        out_path = Path(args.out)
        for repeat_index in range(args.repeat):
            for index, task in enumerate(selected):
                conditions = list(CONDITIONS)
                if args.order == "reversed" or (args.order == "auto" and index % 2):
                    conditions.reverse()
                for condition in conditions:
                    print(
                        f"RUN {task['id']} {condition} repeat={repeat_index + 1}/{args.repeat}",
                        flush=True,
                    )
                    result = run_one(
                        base,
                        task,
                        condition,
                        root,
                        model=args.model,
                        agent=args.agent,
                        timeout=args.timeout,
                    )
                    result["repeat"] = repeat_index + 1
                    results.append(result)
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text(
                        json.dumps({"tasks": results}, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    t = result["tokens"]
                    print(
                        f"{result['task']:8} {result['condition']:5} "
                        f"accepted={result['accepted']!s:5} sec={result['seconds']:6.1f} "
                        f"prompt={t['prompt_total']:10} steps={result['assistant_messages']:4} "
                        f"graph={result['graph_calls']}",
                        flush=True,
                    )
        print()
        print(render_summary(results))
        if args.summary:
            summary_path = Path(args.summary)
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(render_summary(results) + "\n", encoding="utf-8")
    finally:
        cleanup_opencode_dirs(root)
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
