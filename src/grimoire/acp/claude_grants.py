"""Ce que la personne peut répondre à une demande de Claude Code, et ce qu'un accord durable accorde, en mots simples.

Claude Code propose ses accords dans son langage (``Bash(npm run test:*)``, ``Read(//tmp/**)``). La personne lit ici ce que
cela veut dire, jamais moins large que la règle ; une forme que l'on ne sait pas dire garde son écriture exacte.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["EXPLAIN", "Grant", "lasting_grants", "permission_options"]

#: Un accord durable : ce que Claude Code propose de retenir, et la même chose dite à la personne.
Grant = tuple[dict[str, Any], str]

#: Ne rien accorder, et demander d'abord ce que fait l'action.
EXPLAIN = "explain"

#: Jusqu'où vaut un accord durable, selon l'endroit où Claude Code le range.
_SCOPES = {
    "session": " (pendant cette conversation)",
    "localSettings": " (dans ce projet)",
    "projectSettings": " (dans ce projet, pour toute l'équipe)",
    "userSettings": " (dans tous tes projets)",
}


def permission_options(grants: Sequence[Grant]) -> list[dict[str, str]]:
    """Les choix offerts à la personne ; « toujours » nomme exactement ce qu'il accorde, ou n'est pas proposé."""
    options = [{"optionId": "allow_once", "name": "Autoriser une fois", "kind": "allow_once"}]
    if grants:
        name = f"Toujours autoriser : {' ; '.join(text for _, text in grants)}"
        options.append({"optionId": "allow_always", "name": name, "kind": "allow_always"})
    options.append({"optionId": "reject_once", "name": "Refuser", "kind": "reject_once"})
    options.append({"optionId": EXPLAIN, "name": "Explique-moi d'abord", "kind": "reject_once"})
    return options


def lasting_grants(suggestions: Sequence[Any]) -> list[Grant]:
    """Les accords durables que l'on sait dire en clair ; un accord qu'on ne saurait pas nommer n'est jamais donné."""
    named = [(s, _spelled_out(s)) for s in suggestions if isinstance(s, dict)]
    return [(s, f"{text}{_SCOPES.get(str(s.get('destination')), '')}") for s, text in named if text]


def _spelled_out(suggestion: Mapping[str, Any]) -> str:
    match suggestion.get("type"):
        case "addRules" if suggestion.get("behavior") == "allow":
            rules = suggestion.get("rules") or ()
            if rules and all(isinstance(rule, dict) and rule.get("toolName") for rule in rules):
                return ", ".join(_rule(str(rule["toolName"]), str(rule.get("ruleContent") or "")) for rule in rules)
        case "addDirectories" if suggestion.get("directories"):
            folders = [str(folder) for folder in suggestion["directories"]]
            return "accéder à tout l'ordinateur" if "/" in folders else f"accéder à {', '.join(f'« {f} »' for f in folders)}"
        case "setMode" if suggestion.get("mode") == "acceptEdits":
            return "modifier des fichiers sans te le demander"
    return ""


def _rule(tool: str, pattern: str) -> str:
    """Ce qu'accorde la règle ``tool(pattern)``."""
    server, _, name = tool.removeprefix("mcp__").partition("__")
    match tool:
        case "Bash":
            return _commands(pattern)
        case "Read" | "NotebookRead":
            return f"lire {_files(pattern)}"
        case "Edit" | "MultiEdit" | "Write" | "NotebookEdit":
            return f"modifier {_files(pattern)}"
        case "WebFetch" if not pattern:
            return "consulter n'importe quelle page web"
        case "WebFetch" if pattern.startswith("domain:"):
            return f"consulter le site « {pattern.removeprefix('domain:')} »"
        case "WebSearch" if not pattern:
            return "chercher sur le web"
        case _ if tool.startswith("mcp__") and not pattern:
            return f"utiliser tous les outils de « {server} »" if name in {"", "*"} else f"utiliser l'outil « {name} » de « {server} »"
    return f"utiliser {tool}({pattern})" if pattern else f"utiliser {tool}"


def _commands(pattern: str) -> str:
    if pattern.strip() in {"", "*", ":*"}:
        return "lancer n'importe quelle commande"
    start = pattern[:-2] if pattern.endswith((":*", " *")) else ""
    if start and "*" not in start:
        return f"lancer toute commande qui commence par « {start} »"
    return f"lancer {'toute commande de la forme' if '*' in pattern else 'la commande'} « {pattern} »"


def _files(pattern: str) -> str:
    """Un motif à la ``.gitignore`` : ``//tmp`` part de la racine de l'ordinateur, un nom seul vaut dans tous les dossiers."""
    place = pattern[1:] if pattern.startswith("//") else pattern.removeprefix("./")
    if place.strip("*/") == "":
        return "n'importe quel fichier"
    folder = place.removesuffix("*").removesuffix("*").removesuffix("/")
    if place.endswith(("/*", "/**")) and not set(folder) & set("*?["):
        return f"tout le dossier « {folder} »"
    if set(place) & set("*?["):
        return f"les fichiers de la forme « {place} »"
    return f"« {place} »" if "/" in place else f"« {place} », dans n'importe quel dossier"
