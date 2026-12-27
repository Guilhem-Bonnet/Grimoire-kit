"""Ce que Grimoire ajoute à chaque conversation : le chiffre affiché est juste, et il ne grossit pas en silence."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.doctor_mcp import check_session_weight
from grimoire.hosts import session_weight
from grimoire.hosts.session_weight import SERVER_CHARS, added_tokens, added_tokens_text

#: Un projet neuf en ajoutait 3 800 le 2026-12-26. Chacun les paie à chaque conversation : raccourcir avant de relever.
CEILING = 4_200


@pytest.fixture
def neuf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    monkeypatch.setenv("COLUMNS", "200")
    root = tmp_path / "site"
    (root / ".claude").mkdir(parents=True)  # ce projet sert avec Claude Code, même là où il n'est pas installé
    (root / "package.json").write_text('{"name": "site"}\n', encoding="utf-8")
    result = CliRunner().invoke(app, ["init", str(root), "-y", "--backend", "local"])
    assert result.exit_code == 0, result.output
    return root, result.output


def test_l_installation_dit_combien_et_reste_sous_le_plafond(neuf: tuple[Path, str]) -> None:
    root, output = neuf
    tokens = added_tokens(root)
    assert tokens is not None and 2_000 < tokens <= CEILING
    assert added_tokens_text(root) in " ".join(output.split())
    assert [check.detail for check in check_session_weight(root)] == [f"Poids de Grimoire : {added_tokens_text(root)}"]


def test_ce_que_la_personne_a_ecrit_n_est_pas_compte(neuf: tuple[Path, str]) -> None:
    root, _output = neuf
    before = added_tokens(root)
    instructions = root / "CLAUDE.md"
    instructions.write_text("# À moi\n" + "mes consignes " * 2_000 + "\n" + instructions.read_text(encoding="utf-8"), encoding="utf-8")
    mine = root / ".claude" / "agents" / "le-mien.md"
    mine.write_text(f"---\nname: le-mien\ndescription: {'à moi ' * 2_000}\n---\n", encoding="utf-8")
    assert added_tokens(root) == before


def test_le_serveur_pese_ce_qui_est_ecrit() -> None:
    pytest.importorskip("mcp")
    from grimoire.mcp import server

    names = "\n".join(f"mcp__grimoire__{tool.name}" for tool in server.mcp._tool_manager.list_tools())  # type: ignore[attr-defined]
    assert abs(len(names) + len(server._INSTRUCTIONS) - SERVER_CHARS) <= SERVER_CHARS // 10


def test_sans_claude_code_rien_ne_s_affiche(tmp_path: Path) -> None:
    assert added_tokens(tmp_path) is None
    assert added_tokens_text(tmp_path) == ""
    assert check_session_weight(tmp_path) == []


def test_une_estimation_impossible_ne_casse_rien(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def casse(_root: Path) -> str:
        raise OSError("illisible")

    (tmp_path / ".claude" / "agents").mkdir(parents=True)
    monkeypatch.setattr(session_weight, "_said_at_startup", casse)
    assert added_tokens(tmp_path) is None


def test_un_fichier_illisible_ou_entierement_a_grimoire(tmp_path: Path) -> None:
    (tmp_path / ".claude" / "agents").mkdir(parents=True)
    (tmp_path / ".claude" / "agents" / "abime.md").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "CLAUDE.md").write_bytes(b"\xff\xfe\x00")
    seul = added_tokens(tmp_path)
    (tmp_path / "CLAUDE.md").write_text("<!-- grimoire:managed -->\n" + "consigne " * 1_000, encoding="utf-8")
    entier = added_tokens(tmp_path)
    assert seul is not None and entier is not None and entier > seul + 3_000
