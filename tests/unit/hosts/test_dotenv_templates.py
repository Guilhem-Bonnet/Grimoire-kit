"""Les gabarits d'un fichier d'environnement se lisent ; les vrais fichiers restent refusés.

Un ``.env.example`` versionné ne porte que des noms de variables. Le refus des secrets s'exprime deux fois (regex
d'exécution, globs de la table de Claude Code) : les deux doivent faire la même exception, et la table rester lisible.
"""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from itertools import product
from pathlib import Path
from string import ascii_lowercase
from typing import Any

import pytest

from grimoire.bridges.schemas import HostId
from grimoire.core.agentic_standard import setup_standard_profile
from grimoire.hosts.collect import build_surface
from grimoire.hosts.decisions.search_globs import _sample
from grimoire.hosts.decisions.tool_facts import classify_tool
from grimoire.hosts.emitters import emitter_for
from grimoire.hosts.emitters.base import apply_plan
from grimoire.hosts.secrets import DOTENV_TEMPLATE_SUFFIXES, SECRET_RULES, secret_read_globs
from grimoire.policies.schemas import ActionKind

ENV = ".env"
RULE = next(r for r in SECRET_RULES if r.name == "dotenv-variant")

TEMPLATES = [f"{ENV}.{suffix}" for suffix in DOTENV_TEMPLATE_SUFFIXES]

#: Noms courants et ambigus : la regex et les globs les refusent tous les deux.
REFUSED = [
    f"{ENV}.{suffix}"
    for suffix in (
        *("local", "production", "prod", "ci", "dev", "development", "staging", "stage", "test", "testing"),
        *("secret", "secrets", "docker", "demo", "enc", "encrypted", "tmp", "e2e", "s3", "db", "stripe", "token"),
        *("example.local", "sample.local", "default.local", "schema.local", "development.local", "example.test.local"),
    )
]

#: Voisins d'un gabarit : ils passent entre les globs, la regex les refuse.
REGEX_ONLY = [f"{ENV}.{suffix}" for suffix in ("examples", "templates", "distro", "sampler", "temp")]


def _is_secret(tool: str, payload: dict[str, str]) -> bool:
    return classify_tool(tool, payload).kind is ActionKind.SECRET_ACCESS


def _read_refused(name: str) -> bool:
    return _is_secret("Read", {"file_path": name})


def _denied_by_globs(path: str) -> bool:
    for glob in secret_read_globs():
        rest = glob.removeprefix("**/")
        if fnmatchcase(path, rest) or fnmatchcase(path, f"*/{rest}"):
            return True
    return False


@pytest.mark.parametrize("name", TEMPLATES)
def test_a_template_is_readable(name: str) -> None:
    for path in (name, f"services/api/{name}"):
        assert not _read_refused(path), path
        assert not _denied_by_globs(path), path
    assert not _is_secret("Bash", {"command": f"cat {name}"})
    assert not _is_secret("Glob", {"pattern": name})
    assert not _is_secret("Grep", {"pattern": "KEY", "path": name})


@pytest.mark.parametrize("name", [ENV, *REFUSED])
def test_real_and_ambiguous_files_stay_refused_by_both(name: str) -> None:
    for path in (name, f"services/api/{name}"):
        assert _read_refused(path), path
        assert _denied_by_globs(path), path
    assert _is_secret("Bash", {"command": f"cat {name}"})


@pytest.mark.parametrize("name", REGEX_ONLY)
def test_a_near_template_is_refused_by_the_regex(name: str) -> None:
    assert _read_refused(name)
    assert _is_secret("Bash", {"command": f"cat {name}"})


@pytest.mark.parametrize("pattern", [f"{ENV}.local", f"{ENV}.production", f"{ENV}.*", f"{ENV}*", f"{ENV}.[a-z]*"])
def test_a_search_aimed_at_real_files_is_refused(pattern: str) -> None:
    assert _is_secret("Glob", {"pattern": pattern})


@pytest.mark.parametrize("field", ["production.url", "example.url", "CLAUDE_CODE_TMPDIR"])
def test_a_jq_field_is_not_a_file(field: str) -> None:
    assert not _is_secret("Bash", {"command": f"jq {ENV}.{field} x.json"})


def test_the_globs_let_through_only_what_starts_like_a_template() -> None:
    globs = [glob.removeprefix("**/") for glob in RULE.globs]
    letters = ("".join(three) for three in product(ascii_lowercase, repeat=3))
    readable = {start for start in letters if not any(fnmatchcase(f"{ENV}.{start}", glob) for glob in globs)}
    assert readable == {suffix[:3] for suffix in DOTENV_TEMPLATE_SUFFIXES}
    assert len(globs) <= 12  # la table se lit dans les réglages de chaque projet


@pytest.mark.parametrize("glob", RULE.globs)
def test_each_glob_catches_its_own_sample(glob: str) -> None:
    assert fnmatchcase(_sample(glob), glob.removeprefix("**/"))


def test_the_pattern_compiles_case_insensitively() -> None:
    """La source est aussi compilée en ``RegExp`` (drapeau ``i``) par le plugin opencode."""
    assert "(?i" not in RULE.pattern and "(?-i" not in RULE.pattern and "(?<!" not in RULE.pattern
    assert re.search(RULE.pattern, f"cat {ENV}.EXAMPLE.LOCAL", flags=re.IGNORECASE)
    assert not re.search(RULE.pattern, f"cat {ENV}.EXAMPLE", flags=re.IGNORECASE)


# ── Les projets déjà installés ──────────────────────────────────────────────

OLD_RULE = f"Read(./**/{ENV}.*)"
NEW_RULE = f"Read(./**/{ENV}.[!dest]*)"
HAND_RULE = f"Read(./config/{ENV}.example)"


def _up(root: Path) -> None:
    emitter = emitter_for(HostId.CLAUDE_CODE_CLI)
    assert emitter is not None
    apply_plan(emitter.plan(build_surface(root), root), root)


def _deny(root: Path) -> list[Any]:
    return json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]


def test_up_removes_the_retired_rule_and_keeps_the_hand_written_ones(tmp_path: Path) -> None:
    setup_standard_profile(tmp_path, profile_id="governed", task_id="bootstrap")
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps({"permissions": {"deny": [OLD_RULE, HAND_RULE]}}), encoding="utf-8")

    _up(tmp_path)
    first = _deny(tmp_path)
    assert OLD_RULE not in first
    assert first[0] == HAND_RULE
    assert NEW_RULE in first

    _up(tmp_path)
    assert _deny(tmp_path) == first

    # Remise à la main après la migration : elle reste.
    settings.write_text(json.dumps({"permissions": {"deny": [*first, OLD_RULE]}}), encoding="utf-8")
    _up(tmp_path)
    assert OLD_RULE in _deny(tmp_path)
