from __future__ import annotations

from pathlib import Path

from aiplat.codeintel.models import IndexPayload
from aiplat.codeintel.multi import MultiAdapter


def _payload(language: str, roots: list[str], suffixes: list[str], classpath: list[str]):
    return IndexPayload(
        language=language,
        adapter="test",
        root="/project",
        files=[],
        symbols=[],
        calls=[],
        relations=[],
        source_roots=roots,
        source_suffixes=suffixes,
        classpath=classpath,
    )


def test_merge_keeps_classpath_and_normalizes_empty_root():
    java = _payload("java", [""], [".java"], ["/deps/android.jar"])
    typescript = _payload("typescript", ["."], [".ts"], ["/deps/lib.jar"])

    merged = MultiAdapter()._merge(
        Path("/project"),
        ["java", "typescript"],
        [java, typescript],
        [],
    )

    assert merged.classpath == ["/deps/android.jar", "/deps/lib.jar"]
    scopes = {item["language"]: item["roots"] for item in merged.scopes}
    assert scopes["java"] == ["."]
    assert scopes["typescript"] == ["."]
