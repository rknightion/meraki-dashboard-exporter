"""What `just mutate` reports."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts import mutate_family

RESULTS = """
    a: killed
    b: timeout
    c: survived
"""


def test_a_timeout_is_not_a_caught_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run that timed out shows nothing about the tests, so it is reported apart."""
    work = tmp_path / ".mutmut" / "mg"

    def mutmut(cwd: Path, *arguments: str, **_: Any) -> str:
        return RESULTS if arguments[0] == "results" else ""

    def passing(*_: Any, **__: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, stdout="1 passed")

    monkeypatch.setattr(mutate_family, "ROOT", tmp_path)
    monkeypatch.setattr(mutate_family, "find", lambda *_: ["file.py"])
    monkeypatch.setattr(mutate_family, "prepare", lambda *_: work.mkdir(parents=True))
    monkeypatch.setattr(mutate_family, "eligible_mutants", lambda *_: ["a", "b", "c"])
    monkeypatch.setattr(mutate_family, "mutmut", mutmut)
    monkeypatch.setattr(mutate_family.subprocess, "run", passing)
    monkeypatch.setattr("sys.argv", ["mutate_family.py", "mg"])

    mutate_family.main()

    report = capsys.readouterr().out.splitlines()
    assert "caught: 1 (33.3%)" in report
    assert "timed out: 1" in report
    survivors = (work / "survivors.txt").read_text().splitlines()
    assert survivors == ["timeout\tb", "survived\tc"]
