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

#: Jusqu'où vaut un accord durable, selon l'endroit où Claude Code le range ; une portée inconnue n'est pas proposée.
_SCOPES = {
    "session": " (pendant cette conversation)",
    "localSettings": " (dans ce projet et tout son dépôt)",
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
    named = [(s, _spelled_out(s), _SCOPES.get(str(s.get("destination")))) for s in suggestions if isinstance(s, dict)]
    return [(s, f"{text}{scope}") for s, text, scope in named if text and scope]


def _spelled_out(suggestion: Mapping[str, Any]) -> str:
    home = "de ton dossier « ~/.claude »" if suggestion.get("destination") == "userSettings" else "du projet"
    match suggestion.get("type"):
        case "addRules" if suggestion.get("behavior") == "allow":
            rules = suggestion.get("rules") or ()
            if rules and all(isinstance(rule, dict) and rule.get("toolName") for rule in rules):
                return ", ".join(_rule(str(rule["toolName"]), str(rule.get("ruleContent") or ""), home) for rule in rules)
        case "addDirectories" if suggestion.get("directories"):
            folders = [str(folder) for folder in suggestion["directories"]]
            return "accéder à tout l'ordinateur" if "/" in folders else f"accéder à {', '.join(map(_quoted, folders))}"
        case "setMode" if suggestion.get("mode") == "acceptEdits":
            return "créer, modifier, déplacer et supprimer des fichiers sans te le demander, dans le projet et les dossiers ajoutés"
    return ""


def _rule(tool: str, pattern: str, home: str) -> str:
    """Ce qu'accorde la règle ``tool(pattern)`` ; *home* nomme le dossier d'où part un chemin en ``/docs``."""
    server, _, name = tool.removeprefix("mcp__").partition("__")
    match tool:
        case "Bash" | "PowerShell" | "Monitor":
            return _commands(pattern)
        case "Read" | "NotebookRead":
            return f"lire {_files(pattern, home)}"
        case "Edit" | "MultiEdit" | "Write" | "NotebookEdit":
            return f"modifier {_files(pattern, home)}"
        case "WebFetch" if pattern in {"", "domain:*"}:
            return "consulter n'importe quelle page web"
        case "WebFetch" if pattern.startswith("domain:"):
            site = pattern.removeprefix("domain:")
            return f"consulter {'les sites de la forme' if '*' in site else 'le site'} {_quoted(site)}"
        case "WebSearch" if not pattern:
            return "chercher sur le web"
        case _ if tool.startswith("mcp__") and not pattern:
            if name in {"", "*"}:
                return f"utiliser tous les outils de {_quoted(server)}"
            return f"utiliser {'les outils de la forme' if '*' in name else "l'outil"} {_quoted(name)} de {_quoted(server)}"
    return f"utiliser {tool}({pattern})" if pattern else f"utiliser {tool}"


def _quoted(text: str) -> str:
    """Entre guillemets ; ceux du texte lui-même changent, pour qu'il ne puisse pas se fermer et parler à notre place."""
    return f"« {text.replace('«', '‹').replace('»', '›')} »"


def _commands(pattern: str) -> str:
    if not pattern.strip("*: "):
        return "lancer n'importe quelle commande"
    start = pattern[:-2] if pattern.endswith((":*", " *")) else ""
    if start and "*" not in start:
        return f"lancer toute commande qui commence par {_quoted(start)}"
    return f"lancer {'toute commande de la forme' if '*' in pattern else 'la commande'} {_quoted(pattern)}"


def _files(pattern: str, home: str) -> str:
    """Un motif à la ``.gitignore`` : ``//tmp`` part de la racine de l'ordinateur, ``/docs`` de *home*, un nom seul vaut partout."""
    place, where = pattern.removeprefix("./"), ""
    if pattern.startswith("//"):
        place = pattern[1:]
    elif pattern.startswith("~/"):
        place, where = pattern[2:], " de ton dossier personnel"
    elif pattern.startswith("/"):
        place, where = pattern[1:], f" {home}"
    if place.strip("*/") == "":
        return f"n'importe quel fichier{where}"
    folder = place.removesuffix("*").removesuffix("*").removesuffix("/")
    if place.endswith(("/*", "/**")) and not set(folder) & set("*?["):
        return f"tout le dossier {_quoted(folder)}{where}"
    if set(place) & set("*?["):
        return f"les fichiers de la forme {_quoted(place)}{where}"
    inside = "" if "." in place.rpartition("/")[2].lstrip(".") else " (et tout ce qu'il contient)"  # sans extension, un dossier peut-être
    anywhere = "" if where or "/" in place else ", dans n'importe quel dossier"
    return f"{_quoted(place)}{inside}{where}{anywhere}"
