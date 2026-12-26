"""Règles de ``blueprint_validate`` : chacune rend ses erreurs, ``RULES`` fixe leur ordre."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from grimoire.tools.blueprint_checkpoint import checkpoint_lint, checkpoint_shape_errors
from grimoire.tools.blueprint_context import DIGEST_CONTRACTS, EDGE_CHANNELS, isolation_regions, region_membership
from grimoire.tools.blueprint_context import context_policy as _context_policy
from grimoire.tools.blueprint_context import context_shape_errors as _context_shape_errors
from grimoire.tools.blueprint_evals import evals_lint, evals_shape_errors
from grimoire.tools.blueprint_gate import gate_lint, gate_shape_errors
from grimoire.tools.blueprint_primitives import PRIMITIVE_NAMES, is_valid_role
from grimoire.tools.blueprint_resilience import ERROR_CONTRACT, resilience_lint, resilience_shape_errors
from grimoire.tools.blueprint_scatter import scatter_lint, scatter_shape_errors


@dataclass(frozen=True)
class BlueprintContext:
    """Ce dont les règles ont besoin ; le reste est calculé à la première règle qui le lit."""

    blueprint: dict[str, Any]
    project_root: Path
    load_catalogue: Callable[[], dict[str, Any] | None]

    @property
    def nodes(self) -> Any:
        return self.blueprint.get("nodes", [])

    @property
    def edges(self) -> Any:
        return self.blueprint.get("edges", [])

    @cached_property
    def pin_contracts(self) -> dict[str, Any]:
        return {f"{n.get('id')}.{p.get('id')}": p.get("contract") for n in self.nodes for p in n.get("pins", [])}

    @cached_property
    def catalogue(self) -> dict[str, Any] | None:
        return self.load_catalogue()


def _unique_ids(ctx: BlueprintContext) -> Iterable[str]:
    node_ids = [n.get("id") for n in ctx.nodes]
    if len(node_ids) != len(set(node_ids)):
        yield "ids de nodes non uniques"


def _roles(ctx: BlueprintContext) -> Iterable[str]:
    for n in ctx.nodes:
        role = n.get("role")
        if not is_valid_role(role):
            yield (
                f"role invalide ({role}) sur node {n.get('id')} — attendu l'une des 7 primitives : "
                f"{' | '.join(PRIMITIVE_NAMES)}"
            )


def _typed_edges(ctx: BlueprintContext) -> Iterable[str]:
    contracts = ctx.pin_contracts
    for edge in ctx.edges:
        yield from _edge_errors(edge, contracts)


def _edge_errors(edge: dict[str, Any], pin_contracts: dict[str, Any]) -> Iterable[str]:
    missing = False
    for end in ("from", "to"):
        if edge.get(end) not in pin_contracts:
            yield f"edge {end} inconnu : {edge.get(end)}"
            missing = True
    if missing:
        return
    c_from = pin_contracts[edge["from"]]
    c_to = pin_contracts[edge["to"]]
    if c_from != c_to:
        yield f"connexion invalide {edge['from']} -> {edge['to']} : contrats incompatibles ({c_from} != {c_to})"
    elif edge.get("contract") and edge["contract"] != c_from:
        yield (
            f"edge {edge['from']} -> {edge['to']} : contrat déclaré ({edge['contract']}) != contrat des pins ({c_from})"
        )
    channel = edge.get("channel")
    if channel is not None and channel not in EDGE_CHANNELS:
        yield (
            f"edge {edge['from']} -> {edge['to']} : channel invalide ({channel}) — attendu {' | '.join(EDGE_CHANNELS)}"
        )


def _isolation_regions(ctx: BlueprintContext) -> Iterable[str]:
    """Régions d'isolation (C3) : membres existants + quarantaine (R-C7)."""
    regions = isolation_regions(ctx.blueprint)
    if not regions:
        return
    id_set = {n.get("id") for n in ctx.nodes}
    membership = region_membership(regions)
    for region in regions:
        if not region["members"]:
            yield f"région {region['id']} : aucun membre"
        for m in region["members"]:
            if m not in id_set:
                yield f"région {region['id']} : membre inconnu {m}"
    for edge in ctx.edges:
        src = str(edge.get("from", "")).split(".")[0]
        dst = str(edge.get("to", "")).split(".")[0]
        src_region = membership.get(src)
        if src_region and membership.get(dst) != src_region:
            contract = ctx.pin_contracts.get(edge.get("from")) or edge.get("contract")
            if contract not in DIGEST_CONTRACTS:
                yield (
                    f"R-C7 : la région {src_region} exporte via {edge.get('from')} -> {edge.get('to')} un contrat "
                    f"non-digest ({contract}) — sortir via {' ou '.join(DIGEST_CONTRACTS)} (quarantaine)"
                )


def _gates(ctx: BlueprintContext) -> Iterable[str]:
    """Gate universel (P2.1) : forme des politiques (dont R-G4) + frontière de confiance R-G1/R-G2."""

    # `rel` vient du blueprint (corps d'une requête HTTP cockpit) : sans le
    # `is_relative_to`, un `rel` du genre `../../etc/passwd` transformait ce
    # contrôle en oracle d'existence de fichier arbitraire sur la machine
    # (CodeQL py/path-injection) — un `../` ne « résout » désormais jamais,
    # même quand le fichier visé existe réellement hors du projet.
    def _schema_resolves(rel: str) -> bool:
        candidate = (ctx.project_root / rel).resolve()
        return candidate.is_relative_to(ctx.project_root) and candidate.is_file()

    for n in ctx.nodes:
        yield from gate_shape_errors(n, resolve_schema=_schema_resolves)
    yield from gate_lint(ctx.nodes, ctx.edges)[0]


def _resilience(ctx: BlueprintContext) -> Iterable[str]:
    """Résilience (P2.2) : forme (R-F1) + plan de défaillance (R-F2 contrat d'erreur, R-F4 escalation)."""
    yield from (error for n in ctx.nodes for error in resilience_shape_errors(n))
    yield from resilience_lint(ctx.nodes, ctx.edges)[0]


def _scatter(ctx: BlueprintContext) -> Iterable[str]:
    """Éclatement (P4.1) : R-S1, R-S2 — un fan-out non borné est le premier facteur d'explosion de coût."""
    yield from (error for n in ctx.nodes for error in scatter_shape_errors(n))
    yield from scatter_lint(ctx.nodes, ctx.edges)[0]


def _checkpoints(ctx: BlueprintContext) -> Iterable[str]:
    """Reprise (P3.2) : R-K2, R-K1 — suspendre sans pouvoir reprendre perd le travail fait."""
    yield from checkpoint_shape_errors(ctx.blueprint)
    yield from checkpoint_lint(ctx.blueprint)[0]


def _evals(ctx: BlueprintContext) -> Iterable[str]:
    """Évals (P1.2) : forme des suites (R-E1) + path-taken vs plan déclaré."""
    yield from (error for n in ctx.nodes for error in evals_shape_errors(n))
    yield from evals_lint(ctx.blueprint)[0]


def _catalogue_vocabulary(ctx: BlueprintContext) -> Iterable[str]:
    catalogue = ctx.catalogue
    if not catalogue:
        return
    known = {p["id"] for p in catalogue.get("patterns", [])}
    # Deux vocabulaires de contrats coexistent, et les confondre fermait
    # une porte sur l'autre : le catalogue déclare les objets métier du
    # standard (task-envelope, evidence-pack…), le format déclare ceux
    # qu'il impose lui-même. `error-envelope` est du second : exigé sur
    # toute edge `failure` par R-F2, absent du catalogue, donc rejeté
    # ici comme « inconnu ». Aucune edge d'erreur ne pouvait passer,
    # quel que soit le contrat qu'on y mettait.
    contracts = {c["id"] for c in catalogue.get("contracts", [])}
    contracts.add(ERROR_CONTRACT)
    for n in ctx.nodes:
        if n.get("kind") == "pattern" and n.get("ref") not in known:
            yield f"pattern inconnu du catalogue : {n.get('ref')}"
        for p in n.get("pins", []):
            if p.get("contract") and p["contract"] not in contracts:
                yield f"contrat inconnu : {p['contract']} (node {n.get('id')})"


def _refs(ctx: BlueprintContext) -> Iterable[str]:
    for n in ctx.nodes:
        if n.get("kind") == "artifact":
            # `.resolve()` + `is_relative_to` (CodeQL py/path-injection) :
            # même raison que `_schema_resolves`, un `ref` avec `../` ne
            # doit jamais devenir un oracle d'existence hors du projet.
            target = (ctx.project_root / str(n.get("ref", ""))).resolve()
            if not (target.is_relative_to(ctx.project_root) and target.exists()):
                yield f"artefact absent du projet : {n.get('ref')}"
        elif n.get("kind") == "composite":
            yield from _composite_errors(str(n.get("ref", "")), ctx)


def _composite_errors(ref: str, ctx: BlueprintContext) -> Iterable[str]:
    if ref.startswith("use-case:"):
        if ctx.catalogue is not None:
            known_uc = {u["id"] for u in ctx.catalogue.get("useCases", [])}
            if ref.removeprefix("use-case:") not in known_uc:
                yield f"use-case inconnu du catalogue : {ref}"
    elif ref.endswith(".blueprint.json"):
        sub_blueprint = (ctx.project_root / ref).resolve()
        if not (sub_blueprint.is_relative_to(ctx.project_root) and sub_blueprint.is_file()):
            yield f"sous-blueprint absent du projet : {ref}"
    else:
        yield f"ref composite invalide (use-case:<id> ou chemin .blueprint.json) : {ref}"


def _context_shapes(ctx: BlueprintContext) -> Iterable[str]:
    """Politique de contexte (C1) : forme + R-C4."""
    return (error for n in ctx.nodes for error in _context_shape_errors(n))


def _isolated_exports(ctx: BlueprintContext) -> Iterable[str]:
    """R-C5 : un node isolé n'exporte que des digests."""
    for n in ctx.nodes:
        if _context_policy(n).get("isolation") == "isolated":
            yield from _non_digest_errors(n, ctx.edges)


def _non_digest_errors(node: dict[str, Any], edges: Any) -> Iterable[str]:
    nid = str(node.get("id"))
    bad: set[str] = set()
    for p in node.get("pins", []):
        if p.get("direction") == "out" and p.get("contract") not in DIGEST_CONTRACTS:
            bad.add(str(p.get("contract")))
    for edge in edges:
        if str(edge.get("from", "")).split(".")[0] != nid:
            continue
        contract = edge.get("contract")
        if contract and contract not in DIGEST_CONTRACTS:
            bad.add(str(contract))
    for contract in sorted(bad):
        yield (
            f"R-C5 : node isolé {nid} exporte un contrat non-digest ({contract}) — sortir via handoff-packet ou "
            f"context-pack, ou lever l'isolation"
        )


RULES: tuple[Callable[[BlueprintContext], Iterable[str]], ...] = (
    _unique_ids, _roles, _typed_edges, _isolation_regions, _gates, _resilience, _scatter,
    _checkpoints, _evals, _catalogue_vocabulary, _refs, _context_shapes, _isolated_exports,
)
