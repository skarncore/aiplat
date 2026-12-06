"""Версия CLI."""

from __future__ import annotations

import pytest

from aiplat.cli import build_parser, package_version


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as raised:
        build_parser().parse_args(["--version"])
    assert raised.value.code == 0
    out = capsys.readouterr().out.strip()
    assert out == f"aiplat {package_version()}"
