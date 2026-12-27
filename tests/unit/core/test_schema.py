"""Le schéma est la seule description des réglages : il les connaît tous, avec leur vraie valeur par défaut."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import MISSING, fields
from typing import Any

import pytest

from grimoire.core import config
from grimoire.core.schema import Node, generate_schema, in_words, kinds_of
from grimoire.hosts.detection import KNOWN_HOST_ALIASES
from grimoire.missions.finition import PHASE_FINITION
from grimoire.voice import settings as voice

SCHEMA = generate_schema()


def _at(path: str) -> Node:
    node = SCHEMA
    for key in filter(None, path.split(".")):
        node = node["items"] if key == "[]" else node["properties"][key]
    return node


def _every_setting(node: Node = SCHEMA, path: str = "") -> Iterator[tuple[str, Node]]:
    for key, child in node.get("properties", {}).items():
        where = f"{path}.{key}" if path else key
        yield where, child
        yield from _every_setting(child, where)
        if "properties" in child.get("items", {}):
            yield from _every_setting(child["items"], f"{where}[]")


@pytest.mark.parametrize(("path", "reader"), [
    ("project", config.ProjectConfig),
    ("project.repos.[]", config.RepoConfig),
    ("user", config.UserConfig),
    ("memory", config.MemoryConfig),
    ("agents", config.AgentsConfig),
    ("hosts", config.HostsConfig),
    ("needs", config.NeedsConfig),
    ("source", config.SourceConfig),
    ("source.assist", config.SourceAssistConfig),
])
def test_chaque_reglage_lu_est_decrit_avec_sa_vraie_valeur_par_defaut(path: str, reader: Any) -> None:
    described = _at(path)["properties"]

    for field in fields(reader):
        assert field.name in described, f"{path}.{field.name} est lu, mais n'est pas dans le schéma"
        if "default" in described[field.name] and field.default is not MISSING:
            default = list(field.default) if isinstance(field.default, tuple) else field.default
            assert described[field.name]["default"] == default, f"{path}.{field.name}"


def test_chaque_section_lue_est_decrite() -> None:
    assert {field.name for field in fields(config.GrimoireConfig)} - {"extra"} <= SCHEMA["properties"].keys()


def test_les_reglages_de_la_voix_ont_les_limites_du_code() -> None:
    limits = {key: (node.get("minimum"), node.get("maximum"), node["default"]) for key, node in _at("voice")["properties"].items()
              if kinds_of(node) == ["number"]}

    assert limits == {
        "max_record_seconds": (1, voice.MAX_RECORD_CEILING_S, voice.DEFAULT_MAX_RECORD_S),
        "spoken_max_seconds": (*voice.SPOKEN_MAX_RANGE_S, voice.DEFAULT_SPOKEN_MAX_S),
        "idle_unload_seconds": (0, None, voice.DEFAULT_IDLE_UNLOAD_S),
        "incoming_ttl_seconds": (*voice.INCOMING_TTL_RANGE_S, voice.DEFAULT_INCOMING_TTL_S),
    }
    assert set(_at("interaction.mode")["enum"]) == set(voice.INTERACTION_MODES)


def test_les_listes_de_choix_sont_celles_du_code() -> None:
    assert set(PHASE_FINITION) == set(config.PROJECT_PHASES)
    assert set(KNOWN_HOST_ALIASES) == set(config.KNOWN_HOSTS)


@pytest.mark.parametrize(("path", "node"), list(_every_setting()))
def test_chaque_reglage_dit_ce_qu_il_fait(path: str, node: Node) -> None:
    assert node["description"].endswith("."), path
    assert in_words(node)


def test_une_section_a_soi_reste_permise() -> None:
    assert SCHEMA["additionalProperties"] is True
    assert SCHEMA["required"] == ["project"] and _at("project")["required"] == ["name"]
    assert SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"
