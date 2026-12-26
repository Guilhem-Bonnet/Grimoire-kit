"""Fige l'ordre complet des messages des trois validations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from grimoire.cli.cmd_blueprint import _structural_issues
from grimoire.tools.ext_manager import validate_manifest
from grimoire.tools.forge_server import ForgeAPI

CATALOGUE: dict[str, Any] = {'patterns': [{'id': 'ORC-01'}], 'contracts': [{'id': 'task-envelope'}, {'id': 'evidence-pack'}]}
BLUEPRINT: dict[str, Any] = {'nodes': [{'id': 'dup', 'role': 'Magic'},
           {'id': 'dup',
            'role': 'Unit',
            'kind': 'pattern',
            'ref': 'ZZZ-99',
            'pins': [{'id': 'o', 'direction': 'out', 'contract': 'inconnu'}]},
           {'id': 'a',
            'role': 'Unit',
            'pins': [{'id': 'o', 'direction': 'out', 'contract': 'task-envelope'}]},
           {'id': 'b', 'role': 'Unit', 'pins': [{'id': 'i', 'direction': 'in', 'contract': 'evidence-pack'}]},
           {'id': 'g', 'role': 'Gate', 'config': {'gate': {'mode': 'nope'}}},
           {'id': 'r', 'role': 'Unit', 'config': {'resilience': {'retry': {}}}},
           {'id': 's', 'role': 'Scatter', 'config': {'scatter': {'over': 'x'}}},
           {'id': 'e', 'role': 'Unit', 'config': {'evals': 3}},
           {'id': 'f', 'role': 'Unit', 'kind': 'artifact', 'ref': 'absent.md'},
           {'id': 'c', 'role': 'Unit', 'kind': 'composite', 'ref': 'n-importe'},
           {'id': 'iso',
            'role': 'Unit',
            'config': {'context': {'isolation': 'isolated'}},
            'pins': [{'id': 'o', 'direction': 'out', 'contract': 'task-envelope'}]},
           {'id': 'h', 'role': 'Gate', 'config': {'gate': {'mode': 'human'}}},
           {'id': 'u', 'role': 'Reference', 'kind': 'composite', 'ref': 'use-case:absent'},
           {'id': 'sb', 'role': 'Reference', 'kind': 'composite', 'ref': 'absent.blueprint.json'},
           {'id': 'cx',
            'role': 'Unit',
            'config': {'context': {'isolation': 'zzz', 'budget': {'maxTokens': 1000000000}}}}],
 'evals': {'cases': []},
 'edges': [{'from': 'a.o', 'to': 'iso.o', 'contract': 'autre', 'channel': 'failure'},
           {'from': 'a.o', 'to': 'b.i', 'channel': 'zzz'},
           {'from': 'a.o', 'to': 'x.y'}],
 'boundaries': [{'id': 'iso1', 'mode': 'isolation', 'members': ['a', 'fantome']},
                {'id': 'ck', 'mode': 'checkpoint', 'members': ['fantome']}]}
MANIFEST: dict[str, Any] = {'manifestVersion': 2,
 'id': 'Pas Bon',
 'name': 'x',
 'version': '1',
 'description': 'x',
 'license': 'x',
 'authors': [],
 'kind': 'zzz',
 'compat': {},
 'patterns': {'implements': [], 'requires': ['nope']},
 'permissions': {'filesystem': 'all', 'memory': 'all', 'network': 'oui'},
 'provides': {'nodes': ['../n'], 'agents': ['../x', 'absent.md']},
 'install': {'verify': 'absent.sh',
             'steps': [{'kind': 'zzz'},
                       {'kind': 'copy', 'from': '../x', 'to': '/y'},
                       {'kind': 'copy', 'from': 'absent', 'to': 'ok'},
                       {'kind': 'script', 'path': '../s'},
                       {'kind': 'script', 'path': 'absent.sh'},
                       {'kind': 'pip'}]}}
DRAFT: dict[str, Any] = {'nodes': [3,
           {'id': 'a.b', 'kind': 'zzz'},
           {'id': 'p', 'kind': 'pattern', 'ref': 'x', 'pins': 'non'},
           {'id': 'p', 'kind': 'extension-node', 'ref': 'x'},
           {'id': 'c', 'kind': 'composite', 'ref': 'x', 'pins': [1, {'id': '', 'direction': '?'}]},
           {'id': 'f',
            'kind': 'artifact',
            'ref': 'absent.md',
            'pins': [{'id': 'o', 'direction': 'out', 'contract': 'k1'},
                     {'id': 'i', 'direction': 'in', 'contract': 'k2'}]}],
 'edges': [4,
           {'from': 'nope', 'to': 'f.i'},
           {'from': 'f.o', 'to': 'f.i'},
           {'from': 'f.o', 'to': 'f.o', 'contract': 'k3'}],
 'extensions': [{'id': 'Pas Bon'}, 2]}

BLUEPRINT_ERRORS = [
    "ids de nodes non uniques",
    "role invalide (Magic) sur node dup — attendu l'une des 7 primitives : Unit | Route | Scatter | Gather | Gate | Boundary | Reference",
    "edge a.o -> iso.o : contrat déclaré (autre) != contrat des pins (task-envelope)",
    "connexion invalide a.o -> b.i : contrats incompatibles (task-envelope != evidence-pack)",
    "edge a.o -> b.i : channel invalide (zzz) — attendu happy | failure | escalation",
    "edge to inconnu : x.y",
    "région iso1 : membre inconnu fantome",
    "R-C7 : la région iso1 exporte via a.o -> iso.o un contrat non-digest (task-envelope) — sortir via handoff-packet ou context-pack (quarantaine)",
    "R-C7 : la région iso1 exporte via a.o -> b.i un contrat non-digest (task-envelope) — sortir via handoff-packet ou context-pack (quarantaine)",
    "R-C7 : la région iso1 exporte via a.o -> x.y un contrat non-digest (task-envelope) — sortir via handoff-packet ou context-pack (quarantaine)",
    "config.gate.mode invalide : nope (attendu human | budget | evidence | output-contract | guardrail | mcp-trust) — node g",
    "R-F1 : config.resilience.retry sans `max` — borner (ex. max: 2) — node r",
    "R-F2 : edge failure a.o -> iso.o de contrat `autre` — un plan de défaillance transporte `error-envelope`",
    "R-S1 : Scatter sans plafond — `maxParallel` entier ≥ 1 requis. Un éclatement non borné multiplie le coût sans limite connue (node s)",
    "R-S2 : Scatter « s » n'est couvert par aucune garde de budget — le plafond borne la largeur, pas la dépense (node s)",
    "R-K2 : checkpoint ck désigne un node inconnu — fantome",
    "R-K1 : Gate(human) « h » suspend le flow, mais aucun checkpoint ne le couvre — la reprise après approbation est impossible (node h)",
    "config.evals invalide (objet attendu) : node e",
    "pattern inconnu du catalogue : ZZZ-99",
    "contrat inconnu : inconnu (node dup)",
    "artefact absent du projet : absent.md",
    "ref composite invalide (use-case:<id> ou chemin .blueprint.json) : n-importe",
    "use-case inconnu du catalogue : use-case:absent",
    "sous-blueprint absent du projet : absent.blueprint.json",
    "config.context.isolation invalide : zzz (attendu shared | isolated) — node cx",
    "R-C4 : budget.maxTokens (1000000000) dépasse la fenêtre du modèle cible (200000 tokens) — node cx",
    "R-C5 : node isolé iso exporte un contrat non-digest (task-envelope) — sortir via handoff-packet ou context-pack, ou lever l'isolation",
]

MANIFEST_ERRORS = [
    "manifestVersion non supporté (attendu : 1)",
    "id invalide (kebab-case attendu) : Pas Bon",
    "kind invalide : zzz (attendu : flow-adapter, mcp-toolbox, observability, capability)",
    "version non semver : 1",
    "authors vide",
    "patterns.implements vide (mapping catalogue obligatoire)",
    "pattern id invalide : nope",
    "permissions.filesystem invalide : all",
    "permissions.memory invalide : all",
    "permissions.network doit être booléen",
    "provides.agents : chemin non sûr : ../x",
    "provides.agents : fichier absent : absent.md",
    "step 0 : kind invalide : zzz",
    "step 1 : from non sûr : ../x",
    "step 1 : to non sûr : /y",
    "step 2 : source absente : absent",
    "step 3 : path non sûr : ../s",
    "step 4 : script absent : absent.sh",
    "step 5 : packages vide",
    "install.verify : script absent : absent.sh",
]

DRAFT_ISSUES = [
    ("$.nodes[0]", "node is not an object"),
    ("$.nodes[1].id", "invalid node id 'a.b'"),
    ("$.nodes[1].kind", "unknown kind 'zzz'"),
    ("$.nodes[2].ref", "pattern ref 'x' is not a catalogue pattern id"),
    ("$.nodes[2].pins", "pins is not a list"),
    ("$.nodes[3].id", "duplicate node id 'p'"),
    ("$.nodes[3].ref", "extension-node ref 'x' is not <extensionId>/<nodeId>"),
    ("$.nodes[4].ref", "composite ref 'x' is neither use-case:<id> nor a .blueprint.json path"),
    ("$.nodes[4].pins[0]", "pin is not an object"),
    ("$.nodes[4].pins[1].id", "invalid pin id ''"),
    ("$.nodes[4].pins[1].direction", "invalid direction '?'"),
    ("$.nodes[4].pins[1].contract", "missing contract"),
    ("$.nodes[5].ref", "artifact 'absent.md' does not exist under {root}"),
    ("$.edges[0]", "edge is not an object"),
    ("$.edges[1].from", "endpoint 'nope' does not resolve to a declared pin"),
    ("$.edges[2]", "pin contracts differ ('k1' != 'k2')"),
    ("$.edges[3].contract", "declared contract 'k3' != pin contract 'k1'"),
    ("$.edges", "cycle detected between nodes: f"),
    ("$.extensions[0].id", "invalid extension id 'Pas Bon'"),
    ("$.extensions[1].id", "invalid extension id None"),
]


def test_blueprint_validate_rend_toutes_les_familles_dans_l_ordre(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "catalogue-export.json").write_text(json.dumps(CATALOGUE), encoding="utf-8")
    api = ForgeAPI(tmp_path, tmp_path, tmp_path)
    assert api.blueprint_validate(BLUEPRINT) == BLUEPRINT_ERRORS


def test_validate_manifest_garde_l_ordre(tmp_path: Path) -> None:
    assert validate_manifest(MANIFEST, tmp_path) == MANIFEST_ERRORS


def test_structural_issues_garde_l_ordre(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    found = [(i.path, i.problem) for i in _structural_issues(DRAFT, root)]
    assert found == [(path, problem.replace("{root}", str(root))) for path, problem in DRAFT_ISSUES]
