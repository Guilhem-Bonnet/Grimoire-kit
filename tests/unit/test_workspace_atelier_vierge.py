"""Atelier : « rien n'est écrit » se lit dans les fichiers ; au moindre doute, c'est le document qui s'ouvre."""

from __future__ import annotations

from pathlib import Path

import pytest

from grimoire.core.chantiers import new_chantier
from grimoire.tools import workspace_atelier as wa
from grimoire.tools import workspace_atelier_assistant as assistant
from grimoire.tools import workspace_atelier_comments as comments
from grimoire.tools import workspace_atelier_suggestions as suggestions
from grimoire.tools.workspace_chat import _conversation

INTRO = "_Une page, pas plus."
EXIGENCES = "_Le QUOI, jamais le COMMENT. Chaque exigence Must porte au moins un critère d'acceptation vérifiable."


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


@pytest.mark.parametrize(
    "suite",
    ["", " Identifiez-les (« - REQ-001 [Must] : … », critères en sous-liste) : `grimoire cadrage plan` en tire les tâches."],
    ids=["la-premiere", "au-vouvoiement"],
)
def test_le_gabarit_d_une_version_passee_non_plus(brief: Path, suite: str) -> None:
    path = brief.with_name("04-exigences.md")
    lines = path.read_text(encoding="utf-8").splitlines()
    intro = next(i for i, line in enumerate(lines) if line.startswith(EXIGENCES))
    assert lines[intro] != f"{EXIGENCES}{suite}_"
    lines[intro] = f"{EXIGENCES}{suite}_"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert _vierge(brief)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("## Le problème", "Une phrase au-dessus des rubriques.\n\n## Le problème"),
        ("## Le problème", "## Ma rubrique\n\n## Le problème"),
        (INTRO, "_Une phrase en italique, à moi._\n\n" + INTRO),
        (INTRO, "_Une phrase en italique, à la place."),
        ("> À compléter — le problème.", "Trop de recettes perdues."),
        ("> À compléter — le problème.", "> À compléter — le problème. Trop de recettes perdues."),
        ("> À compléter — le problème.", "> À compléter — trop de recettes perdues."),
        ("status: draft", "status: draft\nnote: trop de recettes perdues"),
        ("status: draft", "status: draft\nprojet: trop de recettes perdues"),
    ],
    ids=["hors-rubrique", "rubrique-ajoutee", "italique", "intro-changee", "dans-une-rubrique", "derriere-a-completer",
         "a-la-place-de-la-consigne", "en-tete", "en-tete-projet"],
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


def test_un_sujet_ecarte_montre_le_document(brief: Path) -> None:
    """« Sans objet » est une réponse, même si aucune phrase n'a été écrite."""
    root = brief.parents[3]
    assistant.act(root, "un", {"geste": "guide-demarrer"})
    assert _vierge(brief)
    current = assistant.entretien_view(root, "un")["guide"]["current"]
    assistant.act(root, "un", {"geste": "guide-sans-objet", "angle": current["angle"], "index": current["index"]})
    assert not _vierge(brief)


def test_un_fichier_illisible_montre_le_document(brief: Path) -> None:
    brief.write_bytes(b"\xff\xfe\x00")
    assert not _vierge(brief)


@pytest.mark.parametrize("name", ["entretien.json", "suggestions.json", "comments.json", "conversation.json"])
def test_un_fichier_annexe_abime_montre_le_document(brief: Path, name: str) -> None:
    """On ne sait plus ce qui a été dit : dire « rien n'est encore écrit » serait affirmer ce qu'on ignore."""
    brief.with_name(name).write_text("{ abîmé", encoding="utf-8")
    assert not _vierge(brief)
