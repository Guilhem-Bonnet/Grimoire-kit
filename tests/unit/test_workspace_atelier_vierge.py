"""Atelier : « rien n'est écrit » se lit dans les fichiers ; au moindre doute, c'est le document qui s'ouvre."""

from __future__ import annotations

from pathlib import Path

import pytest

from grimoire.core.chantiers import new_chantier
from grimoire.tools import workspace_atelier as wa
from grimoire.tools import workspace_atelier_comments as comments
from grimoire.tools import workspace_atelier_suggestions as suggestions
from grimoire.tools.workspace_chat import _conversation

INTRO = "_Une page, pas plus."


@pytest.fixture
def brief(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text("project:\n  name: demo\n", encoding="utf-8")
    wa.set_atelier(tmp_path, True)
    new_chantier(tmp_path, "Un")
    return tmp_path / "_grimoire/cadrage/un/01-brief.md"


def _vierge(brief: Path) -> bool:
    return bool(wa.document(brief.parents[3], "un")["vierge"])


def _first_block(brief: Path) -> str:
    return str(wa.document(brief.parents[3], "un")["phases"][0]["blocks"][-1]["id"])


def test_un_document_neuf_n_a_rien_d_ecrit(brief: Path) -> None:
    assert _vierge(brief)


def test_le_gabarit_d_une_version_passee_non_plus(brief: Path) -> None:
    text = brief.read_text(encoding="utf-8")
    assert INTRO in text
    brief.write_text(text.replace(INTRO, "_Une seule page."), encoding="utf-8")
    assert _vierge(brief)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("## Le problème", "Une phrase au-dessus des rubriques.\n\n## Le problème"),
        ("## Le problème", "## Ma rubrique\n\n## Le problème"),
        (INTRO, "_Une phrase en italique, à moi._\n\n" + INTRO),
        ("> À compléter — le problème.", "Trop de recettes perdues."),
    ],
    ids=["hors-rubrique", "rubrique-ajoutee", "italique", "dans-une-rubrique"],
)
def test_un_texte_ecrit_n_importe_ou_montre_le_document(brief: Path, before: str, after: str) -> None:
    text = brief.read_text(encoding="utf-8")
    assert text.count(before) == 1
    brief.write_text(text.replace(before, after), encoding="utf-8")
    assert not _vierge(brief)


def test_une_suggestion_en_attente_montre_le_document(brief: Path) -> None:
    suggestions.deposit(brief.parents[3], "un", {"block_id": _first_block(brief), "texte": "Trop de recettes perdues.", "auteur": "agent"})
    assert not _vierge(brief)


def test_un_commentaire_montre_le_document(brief: Path) -> None:
    comments.create(brief.parents[3], "un", {"block_id": _first_block(brief), "texte": "Pourquoi maintenant ?"}, "humain")
    assert not _vierge(brief)


@pytest.mark.parametrize("slug", ["un", "deux"])
def test_une_question_deja_posee_se_reprend(brief: Path, monkeypatch: pytest.MonkeyPatch, slug: str) -> None:
    """Fermer la page puis revenir : la question en attente, pas « raconte-moi ton idée ». Un autre document ne compte pas."""
    chat = _conversation(brief.parents[3])
    monkeypatch.setitem(chat._questions, slug, {"text": "Qui s'en servira ?"})
    assert _vierge(brief) is (slug == "deux")


def test_l_assistant_au_travail_sur_ce_document_se_montre(brief: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chat = _conversation(brief.parents[3])
    monkeypatch.setattr(chat, "_atelier", {"slug": "un", "geste": "interroge-moi"})
    assert _vierge(brief)  # le geste est fini : rien ne tourne
    monkeypatch.setattr(chat, "_busy", True)
    assert not _vierge(brief)


def test_un_fichier_illisible_montre_le_document(brief: Path) -> None:
    brief.write_bytes(b"\xff\xfe\x00")
    assert not _vierge(brief)
