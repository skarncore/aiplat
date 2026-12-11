"""TypeScript/JavaScript-адаптер: TypeScript Compiler API через Node.

Адаптер не обязателен для Python/Java. Если Node или пакет `typescript` не
найдены, он честно сообщает `AdapterUnavailable`; мультиязычный адаптер в этом
случае продолжает с остальными языками и добавляет диагностику.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .java import AdapterUnavailable
from .models import IndexPayload


def _typescript_candidates(root: Path) -> list[Path]:
    home = Path(__file__).resolve().parents[3]
    candidates = []
    override = os.environ.get("AIPLAT_TYPESCRIPT", "").strip()
    if override:
        candidates.append(Path(override).expanduser())
    for base in (
        root / "node_modules" / "typescript",
        root / "frontend" / "node_modules" / "typescript",
        root / "app" / "node_modules" / "typescript",
        root / "frontend" / "node_modules" / "typescript",
        home / "ts" / "node_modules" / "typescript",
    ):
        candidates.append(base)
    npm = shutil.which("npm")
    if npm:
        try:
            completed = subprocess.run(
                [npm, "root", "-g"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if completed.returncode == 0 and completed.stdout.strip():
                candidates.append(
                    Path(completed.stdout.strip()) / "typescript"
                )
        except (OSError, subprocess.SubprocessError):
            pass
    return candidates


def find_typescript(root: str | Path) -> Path | None:
    for candidate in _typescript_candidates(Path(root).expanduser().resolve()):
        if (candidate / "lib" / "typescript.js").is_file():
            return candidate
        if candidate.is_file():
            return candidate
    return None


class TypeScriptAdapter:
    language = "typescript"
    name = "tsc"
    source_suffixes = [".ts", ".tsx", ".js", ".jsx"]
    supports_incremental = True

    def __init__(self, node_bin: str | None = None) -> None:
        self.node_bin = node_bin or shutil.which("node")
        self.script = Path(__file__).with_name("ts") / "TSIndexer.mjs"

    def check(self) -> dict[str, Any]:
        candidates = _typescript_candidates(Path.cwd())
        found = find_typescript(Path.cwd())
        return {
            "ok": bool(self.node_bin and found and self.script.is_file()),
            "node": self.node_bin,
            "typescript": str(found) if found else None,
            "script": str(self.script),
            "candidates": [str(item) for item in candidates],
        }

    def index(
        self,
        root: str | Path,
        *,
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        del classpath
        return self._run(Path(root), files=None, source_roots=source_roots)

    def index_files(
        self,
        root: str | Path,
        files: Iterable[str | Path],
        *,
        context: Iterable[Any] = (),
        source_roots: list[str | Path] | None = None,
        classpath: list[str | Path] | None = None,
    ) -> IndexPayload:
        """Обновляет перечисленные файлы; полный Program нужен для разрешения.

        ``context`` не используется: TypeScript Compiler API строит Program по
        всем файлам проекта сам и отдаёт точные связи. В payload попадают
        только запрошенные файлы.
        """
        del context, classpath
        requested = [str(Path(item)) for item in files]
        if not requested:
            raise AdapterUnavailable("index_files вызван без файлов")
        return self._run(Path(root), files=requested, source_roots=source_roots)

    def _run(
        self,
        root: str | Path,
        files: list[str] | None,
        *,
        source_roots: list[str | Path] | None = None,
    ) -> IndexPayload:
        root_path = Path(root).expanduser().resolve()
        if not self.node_bin:
            raise AdapterUnavailable("не найден node; TypeScript-адаптер недоступен")
        if not self.script.is_file():
            raise AdapterUnavailable(f"не найден TSIndexer: {self.script}")
        typescript = find_typescript(root_path)
        if typescript is None:
            raise AdapterUnavailable(
                "не найден пакет typescript; установите его в проекте "
                "или задайте AIPLAT_TYPESCRIPT"
            )

        with tempfile.TemporaryDirectory(prefix="aiplat-ts-") as temporary:
            directory = Path(temporary)
            output = directory / "index.json"
            command = [
                self.node_bin,
                str(self.script),
                "--root",
                str(root_path),
                "--out",
                str(output),
                "--ts-module",
                str(typescript),
            ]
            if files is not None:
                files_json = directory / "files.json"
                files_json.write_text(
                    json.dumps(files, ensure_ascii=False), encoding="utf-8"
                )
                command += ["--files-file", str(files_json)]
            roots = [str(item) for item in (source_roots or []) if str(item)]
            if roots:
                command += ["--source-roots", os.pathsep.join(roots)]
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()
                raise AdapterUnavailable(
                    f"TSIndexer завершился с кодом {completed.returncode}: "
                    f"{detail[-800:]}"
                )
            if not output.is_file():
                raise AdapterUnavailable("TSIndexer не создал JSON")
            payload = json.loads(output.read_text(encoding="utf-8"))
        return IndexPayload.from_adapter_json(payload)
