"""Une proposition en mots simples : son titre, et ce qu'accepter ferait.

Une seule source pour le cockpit, « À traiter » et ``grimoire proposals list``. Quand rien ne se fait en un clic
(:func:`grimoire.proposals.accept_blocker`), la phrase dit ce qu'il y a à regarder.
"""

from __future__ import annotations

from collections.abc import Callable

from grimoire.proposals import Proposal, accept_blocker

__all__ = ["proposal_words"]


def _demand(proposal: Proposal) -> str:
    times = f"{proposal.count} demandes n'ont" if proposal.count > 1 else "1 demande n'a"
    return f"{times} trouvé aucun agent fait pour ça."


def _agent(proposal: Proposal) -> tuple[str, str]:
    return f"Un agent pour « {proposal.specialty} »", f"{_demand(proposal)} Accepter crée cet agent."


def _skill(proposal: Proposal) -> tuple[str, str]:
    title = f"Un savoir-faire « {proposal.specialty} »"
    if not proposal.target_agent:
        return title, f"{_demand(proposal)} Reste à choisir l'agent qui l'apprendrait."
    return title, f"{_demand(proposal)} Accepter l'ajoute à l'agent {proposal.target_agent}."


def _memory_link(proposal: Proposal) -> tuple[str, str]:
    return (
        f"Une note pour l'agent {proposal.target_agent}",
        f"Accepter ajoute {proposal.artifact_ref} aux notes qu'il consulte quand une tâche le demande.",
    )


def _own_copy(proposal: Proposal) -> tuple[str, str]:
    title = f"Ta copie de l'agent {proposal.target_agent}"
    if proposal.carrier_reason.startswith("réglages à toi"):
        return title, (
            "Son texte est encore celui de Grimoire, mais elle porte des réglages ou des commentaires à toi. "
            f"Pour la garder telle quelle : « grimoire agent override keep {proposal.target_agent} »."
        )
    if accept_blocker(proposal):
        return title, "Son texte n'est plus celui de Grimoire : les deux sont à comparer."
    return title, (
        "Son texte est encore celui de Grimoire. "
        "Accepter ne garde que tes réglages, et l'agent suit de nouveau les mises à jour."
    )


def _assistants(proposal: Proposal) -> tuple[str, str]:
    from grimoire.hosts.capabilities import HOST_ALIASES, profile_for

    found = [name for name in proposal.artifact_ref.split(",") if name]
    names = ", ".join(profile_for(HOST_ALIASES[name]).display_name if name in HOST_ALIASES else name for name in found)
    return "Tes assistants", f"Grimoire a trouvé : {names}. Accepter l'inscrit dans les réglages du projet."


def _repair(proposal: Proposal) -> tuple[str, str]:
    source, arrow, dead = proposal.artifact_ref.partition(" → ")
    if not arrow:
        check = proposal.artifact_ref.partition(":")[0] or proposal.specialty
        return f"Un contrôle en échec : {check}", "Il l'était déjà avant la mise à jour. « grimoire doctor » dit quoi faire."
    if accept_blocker(proposal):
        return f"Un lien cassé dans {source}", f"Il mène à {dead}, qui n'existe plus."
    return f"Un lien à corriger dans {source}", f"Il mène à {dead}, qui a été déplacé. Accepter écrit la nouvelle adresse."


def _memory_correction(proposal: Proposal) -> tuple[str, str]:
    return proposal.specialty, "Accepter corrige la mémoire du projet."


_WORDS: dict[str, Callable[[Proposal], tuple[str, str]]] = {
    "agent": _agent,
    "skill": _skill,
    "memory-link": _memory_link,
    "override-migration": _own_copy,
    "needs-hosts": _assistants,
    "repair": _repair,
    "memory-correction": _memory_correction,
}


def proposal_words(proposal: Proposal) -> tuple[str, str]:
    """``(titre, phrase)``. Un type inconnu garde le titre écrit par son auteur."""
    words = _WORDS.get(proposal.artifact_type)
    return words(proposal) if words else (proposal.specialty, proposal.carrier_reason)
