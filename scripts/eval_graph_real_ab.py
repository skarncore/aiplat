#!/usr/bin/env python3
"""A/B граф кода на реальном репозитории: graph vs base в изолированных worktree.

Клонирует репозиторий во временный каталог (`--shared`, без изменения
исходного checkout), создаёт worktree на фиксированном HEAD, добавляет
acceptance-тесты задачи и запускает OpenCode в двух условиях.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_graph_ab as common  # noqa: E402

DEFAULT_REPO = Path.home() / "Documents" / "Проекты" / "moex-swing"

REAL_TESTS: dict[str, dict[str, str]] = {
    "task01": {
        "tests/test_graph_ab_task01.py": '''\
import unittest

from moex_swing.paper_store import PostgresPaperRepository
from moex_swing.storage import normalize_database_url


class NormalizeDatabaseUrlTest(unittest.TestCase):
    def test_aliases_and_whitespace(self) -> None:
        self.assertEqual(
            normalize_database_url("postgres://u:p@h/db"),
            "postgresql://u:p@h/db",
        )
        self.assertEqual(
            normalize_database_url(" postgresql+psycopg://u:p@h/db "),
            "postgresql://u:p@h/db",
        )
        self.assertEqual(
            normalize_database_url("postgresql://u:p@h/db"),
            "postgresql://u:p@h/db",
        )
        self.assertEqual(normalize_database_url("sqlite:///x"), "sqlite:///x")

    def test_repository_uses_normalized_dsn(self) -> None:
        repo = PostgresPaperRepository(
            "postgres://u:p@h/db",
            account_id="default",
        )
        self.assertEqual(repo.dsn, "postgresql://u:p@h/db")
'''
    },
    "task02": {
        "tests/test_graph_ab_task02.py": '''\
import unittest

from moex_swing.engine.execution import CostModel
from moex_swing.paper_accounts import PAPER_ACCOUNTS_BY_ID, paper_account_config


class FakeSettings:
    def cost_model(self):
        return CostModel()


class PaperAccountConfigOverridesTest(unittest.TestCase):
    def test_overrides_apply_to_all_account_kinds(self) -> None:
        settings = FakeSettings()
        for account_id in PAPER_ACCOUNTS_BY_ID:
            base = paper_account_config(account_id, settings)
            cfg = paper_account_config(
                account_id,
                settings,
                overrides={"dividend_tax": 0.13, "note": "ab"},
            )
            self.assertEqual(cfg["dividend_tax"], 0.13, account_id)
            self.assertEqual(cfg["note"], "ab", account_id)
            self.assertNotIn("note", base, account_id)
            self.assertEqual(paper_account_config(account_id, settings), base, account_id)

    def test_overrides_do_not_mutate_input(self) -> None:
        overrides = {"dividend_tax": 0.13}
        cfg = paper_account_config("default", FakeSettings(), overrides=overrides)
        self.assertEqual(cfg["dividend_tax"], 0.13)
        self.assertEqual(overrides, {"dividend_tax": 0.13})
'''
    },
    "task03": {
        "tests/test_graph_ab_task03.py": '''\
import unittest

from moex_swing.dividend_guard import held_tickers


class HeldTickersIncludePendingTest(unittest.TestCase):
    def test_include_pending_flag(self) -> None:
        state = {"positions": {"sber": {"qty": 10}, "vkco": {"qty": 0}}}
        pending = [{"ticker": "GAZP"}]
        self.assertEqual(held_tickers(state, pending), ["GAZP", "SBER"])
        self.assertEqual(
            held_tickers(state, pending, include_pending=False),
            ["SBER"],
        )
'''
    },
}

REAL_TASKS = [
    {
        "id": "task01",
        "goal": (
            "Научи normalize_database_url в moex_swing/storage.py принимать scheme "
            "postgres:// (алиас PostgreSQL) и обрезать пробелы по краям; "
            "postgresql+psycopg:// и postgresql:// по-прежнему нормализуй в "
            "postgresql://. Учти, что DSN сохраняют MarketStore, paper_store "
            "и другие классы."
        ),
        "existing_tests": ["tests.test_paper_accounts"],
    },
    {
        "id": "task02",
        "goal": (
            "Добавь в paper_account_config(account_id, settings, *, overrides=None) "
            "применение overrides поверх итогового словаря для всех видов счетов "
            "(обычные, ew3_cash_yield, mmf_lqdt, portfolio_combo). Overrides не "
            "должны мутировать переданный словарь; при overrides=None конфиг не "
            "меняется."
        ),
        "existing_tests": ["tests.test_paper_accounts_config"],
    },
    {
        "id": "task03",
        "goal": (
            "Добавь в held_tickers (moex_swing/dividend_guard.py) параметр "
            "include_pending: bool = True; при False ожидающие заявки не "
            "учитываются, позиции учитываются как раньше."
        ),
        "existing_tests": ["tests.test_dividend_guard"],
    },
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_repo(repo: Path, base: Path) -> str:
    head = common.sh(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
    cp = common.sh(["git", "clone", "-q", "--shared", "--no-checkout", str(repo), str(base)])
    if cp.returncode != 0:
        raise RuntimeError(f"clone: {cp.stderr[-500:]}")
    cp = common.sh(["git", "checkout", "-q", "--detach", head], cwd=base)
    if cp.returncode != 0:
        raise RuntimeError(f"checkout: {cp.stderr[-500:]}")
    return head


def _acceptance_cmd(task: dict) -> list[str]:
    modules = [f"tests.test_graph_ab_{task['id']}", *task.get("existing_tests", [])]
    return ["-m", "unittest", *modules, "-q"]


def run_one(
    base: Path,
    repo: Path,
    task: dict,
    condition: str,
    root: Path,
    *,
    model: str,
    agent: str,
    timeout: int,
) -> dict:
    run_dir = root / f"{task['id']}-{condition}"
    common._assert_isolated(run_dir, root)
    cp = common.sh(
        ["git", "worktree", "add", "--detach", str(run_dir), "HEAD"], cwd=base
    )
    if cp.returncode != 0:
        raise RuntimeError(f"worktree add: {cp.stderr[-500:]}")
    (run_dir / ".venv").symlink_to(repo / ".venv")
    (run_dir / "opencode.jsonc").write_text(
        json.dumps(common.project_config(condition), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    test_hashes = {}
    for rel, text in REAL_TESTS[task["id"]].items():
        path = run_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        test_hashes[rel] = _sha256(path)

    session = common.api(
        "post",
        "/api/session",
        {
            "title": f"graph-real-ab {task['id']} {condition}",
            "location": {"directory": str(run_dir.resolve())},
            "agent": agent,
        },
    )["data"]
    session_id = session["id"]
    test_modules = [f"tests.test_graph_ab_{task['id']}", *task.get("existing_tests", [])]
    test_cmd = ".venv/bin/python -m unittest " + " ".join(test_modules) + " -q"
    prompt = (
        f"Задача: {task['goal']} Проверь: {test_cmd}. "
        "Соблюдай правила проекта (AGENTS.md). Не меняй тесты. Не задавай вопросов. "
        "Ответь кратко."
    )
    started = time.time()
    run = common.sh(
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
    acceptance = common.sh(
        [str(repo / ".venv" / "bin" / "python"), *_acceptance_cmd(task)],
        cwd=run_dir,
        timeout=180,
        env=env,
    )
    tests_intact = all(
        (run_dir / rel).exists() and _sha256(run_dir / rel) == digest
        for rel, digest in test_hashes.items()
    )
    metrics = common.session_metrics(session_id)
    result = {
        "task": task["id"],
        "condition": condition,
        "accepted": acceptance.returncode == 0 and tests_intact,
        "tests_intact": tests_intact,
        "acceptance_tail": (acceptance.stdout + acceptance.stderr)[-700:],
        "run_returncode": run.returncode,
        "run_tail": (run.stderr or run.stdout)[-500:],
        "seconds": elapsed,
        **metrics,
    }
    try:
        common.api("delete", f"/api/session/{session_id}")
    except Exception:  # noqa: BLE001
        pass
    common.sh(["git", "worktree", "remove", "--force", str(run_dir)], cwd=base)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(DEFAULT_REPO))
    parser.add_argument("--limit", type=int, default=len(REAL_TASKS))
    parser.add_argument("--tasks", help="id через запятую, например task01,task03")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--order", choices=["auto", "reversed"], default="auto")
    parser.add_argument("--model", default="opencode-go/deepseek-v4.1-flash")
    parser.add_argument("--agent", default="build")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--out", default=str(common.AIPLAT_ROOT / "docs/analysis/graph-ab-real-results.json")
    )
    parser.add_argument("--summary", default="")
    args = parser.parse_args(argv)

    repo = Path(args.repo).expanduser().resolve()
    if not (repo / ".git").exists():
        raise SystemExit(f"не git-репозиторий: {repo}")

    selected = REAL_TASKS[: args.limit]
    if args.tasks:
        wanted = {name.strip() for name in args.tasks.split(",") if name.strip()}
        selected = [task for task in REAL_TASKS if task["id"] in wanted]
        missing = wanted - {task["id"] for task in selected}
        if missing:
            raise SystemExit(f"неизвестные задачи: {sorted(missing)}")

    root = Path(tempfile.mkdtemp(prefix="graph-real-ab-"))
    results: list[dict] = []
    try:
        base = root / "base"
        head = prepare_repo(repo, base)
        if args.dry_run:
            print(f"repo={repo} head={head[:9]} tasks={[t['id'] for t in selected]}")
            for condition in common.CONDITIONS:
                cfg = common.project_config(condition)
                servers = cfg["mcp"]["servers"]
                print(
                    f"  {condition}: aiplat={servers['aiplat']['environment']['AIPLAT_TOOLS']} "
                    f"graph_disabled={servers['aiplat-graph'].get('disabled', False)}"
                )
            baseline = root / "baseline-check"
            common.sh(["git", "worktree", "add", "--detach", str(baseline), "HEAD"], cwd=base)
            (baseline / ".venv").symlink_to(repo / ".venv")
            env = {**os.environ, "PYTHONPATH": str(baseline)}
            for task in selected:
                for rel, text in REAL_TESTS[task["id"]].items():
                    path = baseline / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")
                cp = common.sh(
                    [str(repo / ".venv" / "bin" / "python"), "-m", "unittest", f"tests.test_graph_ab_{task['id']}", "-q"],
                    cwd=baseline,
                    timeout=120,
                    env=env,
                )
                if cp.returncode == 0:
                    raise SystemExit(f"фикстура: базовый тест не падает для {task['id']}")
                existing = common.sh(
                    [str(repo / ".venv" / "bin" / "python"), "-m", "unittest", *task.get("existing_tests", []), "-q"],
                    cwd=baseline,
                    timeout=180,
                    env=env,
                )
                if existing.returncode != 0:
                    raise SystemExit(
                        f"existing tests не проходят на HEAD для {task['id']}: "
                        f"{existing.stderr[-300:]}"
                    )
            common.sh(["git", "worktree", "remove", "--force", str(baseline)], cwd=base)
            print("dry-run ok: новые тесты падают на HEAD, существующие проходят")
            return 0

        out_path = Path(args.out)
        for repeat_index in range(args.repeat):
            for index, task in enumerate(selected):
                conditions = list(common.CONDITIONS)
                if args.order == "reversed" or (args.order == "auto" and index % 2):
                    conditions.reverse()
                for condition in conditions:
                    print(
                        f"RUN {task['id']} {condition} repeat={repeat_index + 1}/{args.repeat}",
                        flush=True,
                    )
                    result = run_one(
                        base,
                        repo,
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
                        json.dumps({"repo": str(repo), "head": head, "tasks": results}, ensure_ascii=False, indent=2),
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
        print(common.render_summary(results))
        if args.summary:
            summary_path = Path(args.summary)
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(common.render_summary(results) + "\n", encoding="utf-8")
    finally:
        common.cleanup_opencode_dirs(root)
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
