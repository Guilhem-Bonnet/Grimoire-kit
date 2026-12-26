"""Une mise à jour ne prend rien à la personne : ses agents restent, ce qu'elle a repris aussi, et tout le reste est
sauvegardé avant d'être réécrit."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from grimoire.core import kit_hashes
from grimoire.core.agentic_standard import setup_standard_profile
from grimoire.core.integrity import missing_referenced_agents
from grimoire.core.kit_hashes import load_catalog
from grimoire.hosts.collect import build_surface
from grimoire.hosts.emitters import emitter_for, supported_hosts
from grimoire.hosts.emitters.base import stamp
from grimoire.tools.project_upgrade import BACKUP_PATHS, archive_orphans, find_orphans

KIT = "_grimoire/kit/agents"
MINE = '---\nname: "a-moi"\n---\n\nTu relis mes requêtes SQL.\n'
OLD = '---\nname: "memory-keeper"\n---\n<!-- ARCHETYPE: meta — Adaptez les {{placeholders}} -->\n\nUn ancien agent du kit.\n'
#: La fiche vierge que le kit posait avec l'équipe « minimal », avant ``grimoire add``.
BLANK = '---\nname: "{{agent_tag}}"\n---\n<!-- ARCHETYPE: minimal — Remplacez les {{placeholders}} -->\n\nTu es {{agent_role}}.\n'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    _write(tmp_path / "project-context.yaml", "project:\n  name: p\n")
    return tmp_path


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("name", ["backend-engineer", "python-expert", "README"])
def test_an_agent_i_wrote_stays_even_under_a_name_the_kit_once_used(project: Path, name: str) -> None:
    """Le nom seul suffisait : l'agent d'une personne partait dans ``_archive/`` parce que le kit avait eu le même."""
    assert any(entry["path"].replace(".tpl.", ".").endswith(f"/{name}.md") for entry in load_catalog().values())
    mine = _write(project / KIT / f"{name}.md", MINE)

    report = find_orphans(project)

    assert (report.names, report.kept) == ([], [mine])


@pytest.mark.parametrize("name", ["custom-agent", "backend-engineer"])
def test_the_blank_agent_i_filled_in_is_mine(project: Path, name: str) -> None:
    """Remplie sur place ou copiée sous un autre nom, la fiche garde la signature du kit : elle ne prouve rien."""
    mine = _write(project / KIT / f"{name}.md", re.sub(r"\{\{[^}]*\}\}", "relecteur-sql", BLANK))

    report = find_orphans(project)

    assert (report.names, report.kept) == ([], [mine])


def test_the_blank_agent_nobody_filled_in_is_put_away(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "archetypes/minimal/agents/custom-agent.tpl.md" in {entry["path"] for entry in load_catalog().values()}
    digest = hashlib.sha256(BLANK.encode()).hexdigest()
    monkeypatch.setattr(kit_hashes, "load_catalog", lambda: {digest: {"version": "3.42.0", "path": "archetypes/minimal/agents/custom-agent.tpl.md"}})
    blank = _write(project / KIT / "custom-agent.md", BLANK)

    report = find_orphans(project)
    assert [o.paths for o in report.orphans] == [(blank,)] and report.kept == []
    archive_orphans(project, report)
    assert not blank.exists() and next((project / "_archive").rglob("custom-agent.md")).read_text(encoding="utf-8") == BLANK

    _write(blank, BLANK.replace("{{agent_role}}", "relecteur"))  # commencée, même à moitié : à la personne
    assert find_orphans(project).orphans == []


def test_a_copy_i_edited_stays_when_its_old_agent_is_put_away(project: Path) -> None:
    source = _write(project / KIT / "memory-keeper.md", OLD)
    copy = stamp("<!-- grimoire:managed -->\n" + OLD)
    mine = _write(project / ".claude/agents/memory-keeper.md", copy + "\nMa règle.\n")
    other = _write(project / ".github/agents/memory-keeper.agent.md", copy)

    report = find_orphans(project)

    assert [o.paths for o in report.orphans] == [(source, other)]
    archive_orphans(project, report)
    assert mine.read_text(encoding="utf-8").endswith("Ma règle.\n")
    # Sans source, elle n'est ni un reste du kit à ranger, ni un agent manquant pour `doctor`.
    assert find_orphans(project).orphans == [] and missing_referenced_agents(project) == []


def test_everything_a_host_writes_is_saved_first(project: Path) -> None:
    """``.github/skills`` manquait : une ligne ajoutée à un ``SKILL.md`` était réécrite sans copie."""
    _write(project / "_grimoire/overrides/agents/scribe.md", MINE.replace("a-moi", "scribe"))
    setup_standard_profile(project, profile_id="governed", task_id="bootstrap")
    _write(project / ".mcp.json", json.dumps({"mcpServers": {"grimoire": {"command": "grimoire-mcp"}}}))
    surface = build_surface(project)

    written: set[str] = set()
    for host in supported_hosts():
        emitter = emitter_for(host)
        assert emitter is not None
        plan = emitter.plan(surface, project)
        written |= {f.relpath.as_posix() for group in (plan.files, plan.merges, plan.text_merges) for f in group}

    assert any(path.startswith(".github/skills/") for path in written)
    assert [p for p in sorted(written) if not any(p == kept or p.startswith(f"{kept}/") for kept in BACKUP_PATHS)] == []
