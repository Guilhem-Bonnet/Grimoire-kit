"""Ce qu'une personne peut faire juste après l'installation : trois gestes au plus, choisis d'après son projet.

L'audit du 2026-09-18 avait trouvé le même texte pour tous les projets. Ici chaque geste dit la commande à taper et ce
qu'elle apporte, et aucun ne propose ce que l'installation vient de faire. Rien n'est lu ni écrit : tout vient des
arguments.
"""

from __future__ import annotations

from dataclasses import dataclass

from grimoire.memory.profiles import up_command

__all__ = ["MAX_STEPS", "NextStep", "next_steps"]

MAX_STEPS = 3


@dataclass(frozen=True, slots=True)
class NextStep:
    """Une commande, et ce qu'elle apporte."""

    command: str
    why: str


def next_steps(
    *,
    cockpit: bool = True,
    existing_code: bool = False,
    governed: bool = False,
    memory_to_start: str = "",
    richer_memory: str = "",
) -> tuple[NextStep, ...]:
    """Les gestes utiles, le plus utile d'abord.

    ``cockpit`` est faux quand la personne a refusé le tableau de bord (``--no-cockpit``). ``governed`` : le projet
    demande déjà une preuve avant de fermer une tâche. ``memory_to_start`` et ``richer_memory`` sont des profils de
    mémoire : celui qui est réglé mais dont les services ne tournent pas, et celui que la machine pourrait servir.
    """
    steps: list[NextStep] = []
    if cockpit:
        steps.append(NextStep("grimoire start", "ouvre le tableau de bord et l'assistant"))
    if memory_to_start:
        steps.append(NextStep(up_command(memory_to_start), "démarre les services de la mémoire"))
    if existing_code:
        steps.append(NextStep("grimoire onboard brownfield", "décrit ton code aux agents, sans appeler d'IA"))
    if not governed:
        steps.append(NextStep("grimoire up", "demande une preuve avant de fermer une tâche"))
    if richer_memory:
        steps.append(NextStep(up_command(richer_memory), "donne au projet une mémoire plus complète"))
    steps.append(NextStep("grimoire doctor", "vérifie que tout marche et dit quoi réparer"))
    return tuple(steps[:MAX_STEPS])
