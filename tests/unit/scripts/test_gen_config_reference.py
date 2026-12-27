"""La page des réglages est écrite d'après le schéma : elle ne peut pas dire autre chose que lui."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gen_config_reference", ROOT / "scripts" / "gen-config-reference.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_la_page_des_reglages_est_a_jour() -> None:
    script = _script()
    current = script.PAGE.read_text(encoding="utf-8")

    assert script.page(current) == current, "lance python3 scripts/gen-config-reference.py"


def test_chaque_reglage_imbrique_a_sa_ligne() -> None:
    tables = _script().tables()

    for name in ("`repos[].path`", "`commands.lint`", "`roles.moa`", "`assist.model`", "`phase`"):
        assert f"| {name} |" in tables
    assert "liste parmi `claude`" in tables
