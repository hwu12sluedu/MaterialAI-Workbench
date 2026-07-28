from __future__ import annotations

import json
import re
from pathlib import Path

import material_ai_workbench

ROOT = Path(__file__).resolve().parents[1]


def _project_version() -> str:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"$', pyproject, flags=re.MULTILINE)
    assert match is not None
    return match.group(1)


def test_release_version_is_consistent_across_public_artifacts() -> None:
    expected = _project_version()
    windows_info = (ROOT / "packaging/windows/version_info.txt").read_text(
        encoding="utf-8"
    )
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    evidence = json.loads(
        (ROOT / "material_ai_workbench/resources/release_evidence.json").read_text(
            encoding="utf-8"
        )
    )

    assert material_ai_workbench.__version__ == expected
    assert f"StringStruct(u'ProductVersion', u'{expected}')" in windows_info
    assert evidence["release"] == expected
    assert f"## {expected} -" in changelog
