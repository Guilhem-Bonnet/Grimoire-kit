"""La liste des agents installés dans la fiche de la persona d'entrée."""

from __future__ import annotations

import pytest

from grimoire.core.agent_map import follow_agent_map, with_agent_map, without_agent_map

FICHE = 'Route la demande.\n\n    <agents>\n      <agent tag="a"/>\n      <agent tag="b"/>\n    </agents>\n\nFin.\n'


def test_la_liste_se_remplace_sans_toucher_au_reste() -> None:
    after = with_agent_map(FICHE, '      <agent tag="c"/>')
    assert after == 'Route la demande.\n\n    <agents>\n      <agent tag="c"/>\n    </agents>\n\nFin.\n'


def test_deux_fiches_qui_ne_different_que_par_la_liste_sont_les_memes() -> None:
    assert without_agent_map(FICHE) == without_agent_map(with_agent_map(FICHE, "      <!-- aucun -->"))
    assert without_agent_map(FICHE) != without_agent_map(FICHE.replace("Fin.", "Suite."))


def test_les_fins_de_ligne_d_un_fichier_windows_restent() -> None:
    windows = FICHE.replace("\n", "\r\n")
    assert with_agent_map(windows, "      X").count("\r\n") == windows.count("\r\n") - 1
    assert "tag=" not in without_agent_map(windows)


def test_un_texte_sans_liste_ressort_tel_quel() -> None:
    assert without_agent_map("Rien ici.\n") == "Rien ici.\n" == with_agent_map("Rien ici.\n", "X")


# ── La copie d'une personne suit la liste ─────────────────────────────────────

SANS_B = FICHE.replace('      <agent tag="b"/>\n', "")


def test_un_agent_ecrit_sur_plusieurs_lignes_part_en_entier() -> None:
    mine = FICHE.replace('<agent tag="b"/>', '<agent tag="b"\n             role="mes mots"\n      />\n      <!-- ma note -->')
    after = follow_agent_map(mine, FICHE, SANS_B)
    assert "mes mots" not in after and 'tag="b"' not in after
    assert after == SANS_B.replace("    </agents>", "      <!-- ma note -->\n    </agents>")


@pytest.mark.parametrize("blank", ["", "\n"], ids=["vide", "une ligne vide"])
def test_une_liste_videe_recoit_les_nouveaux_agents(blank: str) -> None:
    mine = f"Ma fiche.\n    <agents>\n{blank}    </agents>\n"
    assert follow_agent_map(mine, SANS_B, FICHE) == f'Ma fiche.\n    <agents>\n{blank}      <agent tag="b"/>\n    </agents>\n'


def test_un_agent_retire_ou_recrit_par_la_personne_le_reste() -> None:
    before, after = FICHE, FICHE.replace('"a"/>', '"a" role="neuf"/>').replace('"b"/>', '"b" role="neuf"/>\n      <agent tag="c"/>')
    assert follow_agent_map(FICHE, before, after) == after, "une copie que personne n'a touchée suit tout"
    mine = FICHE.replace('      <agent tag="a"/>\n', "").replace('"b"/>', '"b" role="le mien"/>')
    followed = follow_agent_map(mine, before, after)
    assert 'tag="a"' not in followed and 'role="le mien"' in followed and 'tag="c"' in followed


def test_une_liste_inchangee_ne_touche_pas_a_la_copie() -> None:
    mine = "<agents>\n  <agent tag=\"a\"/></agents>"
    assert follow_agent_map(mine, FICHE, FICHE.replace("Fin.", "Suite.")) == mine
