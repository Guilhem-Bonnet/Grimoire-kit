"""La liste des agents installés dans la fiche de la persona d'entrée."""

from __future__ import annotations

from grimoire.core.agent_map import with_agent_map, without_agent_map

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
