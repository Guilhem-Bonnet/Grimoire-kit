"""Ce que Grimoire ajoute à chaque conversation avec Claude Code : une estimation en jetons, sans appeler de modèle.

Claude Code relit ces textes au début de chaque conversation : la part de Grimoire dans ``CLAUDE.md``, le nom et la
description de chaque agent, savoir-faire et commande, ce que les hooks disent au démarrage, et les noms des outils
du serveur. Le corps des fiches n'y est pas : il ne se lit qu'à l'usage. Ce que la personne a écrit n'est pas compté.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

__all__ = ["CHARS_PER_TOKEN", "CONTEXT_TOKENS", "SERVER_CHARS", "added_tokens", "added_tokens_text"]

#: Médiane mesurée sur du texte français avec les modèles Claude 5.6 (de 2,1 à 2,4 selon le texte).
CHARS_PER_TOKEN = 2.2
#: Ce qu'une conversation peut contenir, avec la fenêtre la plus courante.
CONTEXT_TOKENS = 200_000
#: Les noms des outils et la consigne du serveur : Claude Code ne charge pas leurs définitions d'avance.
#: ``test_session_weight.py`` les recompte sur le vrai serveur.
SERVER_CHARS = 1_470

_LISTED = ("agents/*.md", "skills/*/SKILL.md", "commands/*.md")


def _own_instructions(root: Path) -> str:
    """La part de Grimoire dans ``CLAUDE.md`` : son bloc, ou tout le fichier quand il est à lui."""
    from grimoire.hosts.emitters.base import BLOCK_END, MANAGED_MARKER

    try:
        text = (root / "CLAUDE.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    before, begin, rest = text.partition("<!-- grimoire:begin")
    if begin:
        return rest.partition(BLOCK_END)[0]
    return before if MANAGED_MARKER in before[:4096] else ""


def _announced(root: Path) -> Iterator[str]:
    """Le nom et la description de chaque fiche que Grimoire a posée."""
    from grimoire.hosts.collect import parse_frontmatter
    from grimoire.hosts.emitters.base import MANAGED_MARKER

    for pattern in _LISTED:
        for path in sorted((root / ".claude").glob(pattern)):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if MANAGED_MARKER in text:
                meta, _body = parse_frontmatter(text)
                yield f"{meta.get('name') or path.stem} {meta.get('description') or ''}"


def _said_at_startup(root: Path) -> str:
    """Ce que le hook de démarrage donne à la conversation, hors rappel de la tâche en cours."""
    from grimoire.core.claude_activation import activation_context_text
    from grimoire.core.standard_state import is_standard_enrolled
    from grimoire.hosts.collect import collect_agents
    from grimoire.hosts.decisions import activation

    agents = collect_agents(root)
    persona, _name = activation.entry_persona_context(root, agents)
    rules = activation._claude_dispatch_context(root, agents)
    directive = activation_context_text(root) if is_standard_enrolled(root) else activation._SHORT_ACTIVATION_CONTEXT
    return persona + rules + directive


def added_tokens(root: Path) -> int | None:
    """L'estimation, arrondie à la centaine ; ``None`` sans Claude Code dans ce projet, ou si rien ne se lit."""
    if not (root / ".claude" / "agents").is_dir():
        return None
    try:
        chars = len(_own_instructions(root)) + sum(map(len, _announced(root))) + len(_said_at_startup(root))
    except Exception:  # une estimation ne fait échouer ni une installation ni un diagnostic
        return None
    return round((chars + SERVER_CHARS) / CHARS_PER_TOKEN / 100) * 100


def added_tokens_text(root: Path) -> str:
    """« 2 % de la place d'une conversation avec Claude Code, environ 3 800 jetons », ou rien."""
    tokens = added_tokens(root)
    if not tokens:
        return ""
    share = max(1, round(100 * tokens / CONTEXT_TOKENS))
    amount = f"{tokens:,}".replace(",", " ")
    return f"{share} % de la place d'une conversation avec Claude Code, environ {amount} jetons"
