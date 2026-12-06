#!/usr/bin/env python3
"""Проверка синтаксиса JSONC (JSON с комментариями) без внешних зависимостей.

Использование: python3 scripts/validate-jsonc.py global/opencode.jsonc
"""

import json
import sys


def strip_comments(text: str) -> str:
    out = []
    i = 0
    in_string = False
    in_line = False
    in_block = False
    length = len(text)

    while i < length:
        char = text[i]
        nxt = text[i + 1] if i + 1 < length else ""

        if in_line:
            if char == "\n":
                in_line = False
                out.append(char)
            i += 1
            continue

        if in_block:
            if char == "*" and nxt == "/":
                in_block = False
                i += 2
                continue
            i += 1
            continue

        if in_string:
            out.append(char)
            if char == "\\" and nxt:
                out.append(nxt)
                i += 2
                continue
            if char == '"':
                in_string = False
            i += 1
            continue

        if char == '"':
            in_string = True
            out.append(char)
            i += 1
            continue

        if char == "/" and nxt == "/":
            in_line = True
            i += 2
            continue

        if char == "/" and nxt == "*":
            in_block = True
            i += 2
            continue

        out.append(char)
        i += 1

    return "".join(out)


def main() -> int:
    if len(sys.argv) < 2:
        print("Укажите файл: python3 scripts/validate-jsonc.py global/opencode.jsonc", file=sys.stderr)
        return 2

    path = sys.argv[1]
    with open(path, encoding="utf-8") as handle:
        raw = handle.read()

    try:
        json.loads(strip_comments(raw))
    except json.JSONDecodeError as error:
        print(f"Ошибка в {path}: {error}", file=sys.stderr)
        return 1

    print(f"OK: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
