"""Une partie du document disparaît du disque : chaque geste le dit, avec les mots de la page (« partie »)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from grimoire.tools import workspace_atelier as wa
from grimoire.tools.workspace_routes import workspace_get, workspace_post

P = "/api/workspace/"
DOC = f"{P}atelier/chantiers/un"
PARTIE = "02-brainstorm.md"
PASSAGE = "Un passage à commenter."


@pytest.fixture
def lu(tmp_path: Path) -> tuple[Path, str, str]:
    """Le projet, un bloc et l'empreinte de sa partie tels que la page les a lus ; un fil y est déjà orphelin."""
    (tmp_path / "project-context.yaml").write_text("project:\n  name: demo\nuser:\n  name: x\n", encoding="utf-8")
    workspace_post(tmp_path, f"{P}features", {"atelier": True})
    workspace_post(tmp_path, f"{P}atelier/chantiers", {"titre": "Un"})
    path = tmp_path / "_grimoire/cadrage/un" / PARTIE
    path.write_text(f"{path.read_text(encoding='utf-8')}\n\n{PASSAGE}\n", encoding="utf-8")
    partie = next(p for p in workspace_get(tmp_path, DOC, {})["phases"] if p["id"] == "brainstorm")
    bloc = next(b["id"] for b in partie["blocks"] if b["text"] == PASSAGE)
    return tmp_path, str(bloc), str(partie["fingerprint"])


def _fil(root: Path, bloc: str) -> str:
    code, out = wa.post_http(root, f"{DOC}/comments", {"block_id": bloc, "texte": "Pourquoi ?", "quote": "passage"})
    assert code == 200, out
    return str(out["comment"]["id"])


def test_a_missing_part_is_named_by_every_gesture(lu: tuple[Path, str, str]) -> None:
    root, bloc, empreinte = lu
    fil = _fil(root, bloc)
    (root / "_grimoire/cadrage/un" / PARTIE).unlink()

    def poste(suite: str, corps: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return wa.post_http(root, f"{DOC}{suite}", corps)

    reponses = {
        "écrire": wa.put_http(root, f"{DOC}/blocs/{bloc}", json.dumps({"text": "x", "expected": empreinte}).encode()),
        "suggérer": poste("/suggestions", {"block_id": bloc, "texte": "Un passage plus clair."}),
        "commenter": poste("/comments", {"block_id": bloc, "texte": "Et là ?"}),
        "rattacher": poste(f"/comments/{fil}", {"action": "attach", "block_id": bloc}),
    }

    for geste, (code, corps) in reponses.items():
        assert code == 404, (geste, code, corps)
        assert "partie " in corps["error"] and PARTIE in corps["error"], (geste, corps)
        assert "phase" not in corps["error"], (geste, corps)
