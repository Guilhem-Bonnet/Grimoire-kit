"""Ce que pèsent les outils du serveur dans une conversation.

Un assistant sans recherche d'outils charge la définition complète de chacun au début de chaque conversation : une
phrase de trop ici se paie partout, tous les jours. Ce module retire ce que le schéma dit déjà. Le reste s'écrit
court, dans la docstring de l'outil ; ``test_lean_tools.py`` tient le plafond.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

__all__ = ["lean_description", "lean_schema", "lean_tools"]

#: Presque tous les outils les ont : leur nom et leur valeur par défaut suffisent.
_OBVIOUS = frozenset({"project_path", "ledger_root"})
_ARGS = "Args:"
_ENTRY = re.compile(r" {4}(\w+): ")


def lean_description(doc: str | None) -> str:
    """La docstring sans les paramètres évidents, ni « Args: » quand il n'en reste aucun."""
    kept: list[str] = []
    in_args = skipping = False
    for line in inspect.cleandoc(doc or "").splitlines():
        if not line:
            skipping = False
        elif not line.startswith(" "):
            in_args, skipping = line == _ARGS, False
        elif in_args and (entry := _ENTRY.match(line)):
            skipping = entry[1] in _OBVIOUS
        if not skipping:
            kept.append(line)
    return "\n".join(kept).strip().removesuffix(_ARGS).strip()


def lean_schema(schema: Any) -> Any:
    """Le schéma sans les titres que le SDK tire des noms : « Task Id » n'apprend rien de plus que ``task_id``."""
    if isinstance(schema, list):
        return [lean_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    lean: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):  # les clés y sont des paramètres, dont un « title »
            lean[key] = {name: lean_schema(inner) for name, inner in value.items()}
        elif key != "title" or not isinstance(value, str):
            lean[key] = lean_schema(value)
    return lean


def lean_tools(server: Any) -> None:
    """Allège tous les outils déjà enregistrés sur *server*. Sans effet si le SDK change de forme : c'est une économie."""
    manager = getattr(server, "_tool_manager", None)
    for tool in manager.list_tools() if manager is not None else ():
        tool.description = lean_description(tool.description)
        tool.parameters = lean_schema(tool.parameters)
