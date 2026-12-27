"""Ce qui ne va pas dans ``project-context.yaml``, dit en clair, avec quoi écrire à la place.

La forme attendue est décrite une seule fois, dans :mod:`grimoire.core.schema` : ce module la parcourt, et n'ajoute que
les règles qu'un schéma ne sait pas dire.

    errors = validate_config(data)
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from grimoire.core.config import moa_name_problem, project_relative
from grimoire.core.schema import OPEN, Node, generate_schema, in_words, kinds_of

__all__ = ["ValidationError", "own_fields", "validate_config", "validate_file", "validate_project"]


@dataclass(frozen=True, slots=True)
class ValidationError:
    """Un réglage à corriger."""

    path: str  # « project.name » ; vide pour le fichier entier
    message: str
    suggestion: str = ""

    def __str__(self) -> str:
        said = f"[{self.path}] {self.message}" if self.path else self.message
        return f"{said}  → {self.suggestion}" if self.suggestion else said


def validate_project(project_root: Path) -> list[ValidationError]:
    """Les erreurs de ``project-context.yaml``, fichier absent ou mal écrit compris : jamais une exception."""
    return validate_file(project_root / "project-context.yaml")


def validate_file(path: Path) -> list[ValidationError]:
    from grimoire.tools._common import load_yaml

    if not path.is_file():
        return [ValidationError("", f"{path.name} est absent.", "Lance grimoire start pour installer Grimoire ici.")]
    try:
        data = load_yaml(path)
    except OSError as exc:
        mark = getattr(exc.__cause__, "problem_mark", None)
        where = f"mal écrit à la ligne {mark.line + 1}" if mark else f"illisible : {exc}"
        return [ValidationError("", f"{path.name} est {where}.")]
    return validate_config(data)


def validate_config(data: Any, *, project_root: Path | None = None) -> list[ValidationError]:
    """Les erreurs d'un ``project-context.yaml`` déjà lu ; une liste vide quand tout va bien."""
    if not isinstance(data, dict):
        return [ValidationError("", "J'attends des réglages, un par ligne.", 'Par exemple : project: {name: "mon-projet"}')]
    return [*_gaps(data, generate_schema(), ""), *_own_rules(data)]


def _own_rules(data: dict[str, Any]) -> Iterator[ValidationError]:
    moa = _at(data, "governance", "roles", "moa")
    if isinstance(moa, str) and (problem := moa_name_problem(moa)):
        yield ValidationError("governance.roles.moa", f"Ce réglage {problem}.")
    preserve = _at(data, "hosts", "preserve")
    for index, item in enumerate(preserve if isinstance(preserve, list) else ()):
        if isinstance(item, str) and not project_relative(item):
            yield ValidationError(
                f"hosts.preserve[{index}]", f"« {item} » ne désigne pas un fichier du projet.",
                "Écris son chemin depuis le dossier du projet.",
            )


def _at(data: Any, *keys: str) -> Any:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def own_fields(data: dict[str, Any]) -> list[str]:
    """Les champs que la personne a ajoutés à une section de Grimoire, qui ne s'en sert pas : « project.lieu »."""
    sections = generate_schema()["properties"]
    return [
        f"{name}.{key}" for name, group in data.items() if isinstance(group, dict) and sections.get(name, {}).get("properties")
        for key in group if key not in sections[name]["properties"]
    ]


# ── Parcourir le schéma ───────────────────────────────────────────────────────

#: À partir de quelle ressemblance un nom inconnu est une faute de frappe.
_TYPO = 0.75

_PYTHON: dict[str, type | tuple[type, ...]] = {
    "string": str, "boolean": bool, "integer": int, "number": (int, float), "array": (list, tuple), "object": dict,
}


def _gaps(value: Any, node: Node, path: str) -> Iterator[ValidationError]:
    """Ce qui sépare *value* de ce que *node*, un morceau du schéma, décrit."""
    if not _fits(value, node):
        yield ValidationError(path, f"J'attends {in_words(node)}. Je lis {_read(value)}.", _instead(value, node))
    elif "enum" in node and value not in node["enum"]:
        choices = f"Les choix : {', '.join(node['enum'])}."
        yield ValidationError(path, f"« {value} » n'est pas un choix possible.", f"{_closest(value, node['enum'], 0.6)} {choices}".strip())
    elif node.get(OPEN):
        for name in (part.strip() for part in value.split(",")):
            if name not in node["examples"] and (close := _closest(name, node["examples"], _TYPO)):
                yield ValidationError(path, f"Je ne connais pas « {name} ».", close)
    elif isinstance(value, str) and node.get("minLength") and not value.strip():
        yield ValidationError(path, "Ce réglage est vide.", _example(path, node))
    elif isinstance(value, dict):
        yield from _gaps_in_group(value, node, path)
    elif isinstance(value, (list, tuple)):
        yield from _gaps_in_list(value, node, path)


def _gaps_in_group(group: dict[Any, Any], node: Node, path: str) -> Iterator[ValidationError]:
    known = node["properties"]
    for key in node.get("required", ()):
        if group.get(key) is None and known[key]["type"] == "object":
            yield from _gaps({}, known[key], _join(path, key))  # dire ce qui manque dedans
        elif group.get(key) is None:
            yield ValidationError(_join(path, key), "Ce réglage manque.", _example(key, known[key]))
    for key, value in group.items():
        if key in known:
            if value is not None:  # une clé laissée vide vaut une clé absente
                yield from _gaps(value, known[key], _join(path, key))
            continue
        # Là où un champ à soi est permis, on ne signale que la faute de frappe évidente.
        free = node["additionalProperties"]
        close = _closest(key, known, _TYPO if free else 0.6)
        if close or not free:
            yield ValidationError(_join(path, key), f"Le réglage « {key} » n'existe pas.", close or f"Ici, tu peux écrire : {', '.join(known)}.")


def _gaps_in_list(items: list[Any] | tuple[Any, ...], node: Node, path: str) -> Iterator[ValidationError]:
    for index, item in enumerate(items if "items" in node else ()):
        yield from _gaps(item, node["items"], f"{path}[{index}]")
        if node.get("uniqueItems") and item in items[:index]:
            yield ValidationError(f"{path}[{index}]", f"« {item} » est écrit deux fois.", "Enlève l'un des deux.")


def _fits(value: Any, node: Node) -> bool:
    kinds = kinds_of(node)
    if isinstance(value, bool):  # pour Python, un booléen est aussi un entier
        return "boolean" in kinds
    if not any(isinstance(value, _PYTHON[kind]) for kind in kinds):
        return False
    return not isinstance(value, (int, float)) or node.get("minimum", value) <= value <= node.get("maximum", value)


# ── Le dire ───────────────────────────────────────────────────────────────────


def _join(path: str, key: object) -> str:
    return f"{path}.{key}" if path else str(key)


def _plain(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _read(value: Any) -> str:
    if isinstance(value, dict):
        return "un groupe de réglages"
    if isinstance(value, (list, tuple)):
        return "une liste"
    return "rien" if value is None else f"« {_plain(value)} »"


def _instead(value: Any, node: Node) -> str:
    """Quoi écrire à la place, quand la valeur lue s'y prête."""
    kind = kinds_of(node)[0]
    if "enum" in node or value is None or isinstance(value, (dict, list, tuple)):
        return ""
    if kind == "string":
        return f'Mets-le entre guillemets : "{_plain(value)}"'
    if kind == "array":
        return f"Mets-le entre crochets : [{_plain(value)}]"
    if kind == "boolean":
        return "Écris true ou false, sans guillemets."
    return "Écris le nombre, sans guillemets." if kind != "object" and isinstance(value, str) else ""


def _example(path: str, node: Node) -> str:
    example = next(iter(node.get("examples", ())), "")
    return f'Par exemple : {path.rpartition(".")[2]}: "{example}"' if example else ""


def _closest(word: object, known: Iterable[str], likeness: float) -> str:
    matches = difflib.get_close_matches(str(word), list(known), n=1, cutoff=likeness)
    return f"Peut-être « {matches[0]} » ?" if matches else ""
