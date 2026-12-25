"""Les agents lisent, réclament et clôturent leurs tâches par MCP (#138).

La preuve passe par un vrai client du SDK, relié au serveur par des flux en
mémoire : ce que Claude Desktop ou VS Code verraient, à la sérialisation près.
Le projet est enrôlé en profil gouverné par le vrai `setup_standard_profile`,
donc avec les vrais gates du kit, pas un fichier de test.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp", reason="extra optionnel grimoire-kit[mcp] non installé")

import anyio
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from grimoire.core.agentic_standard import setup_standard_profile
from grimoire.evidence import EvidenceItem, EvidenceKind, EvidenceProfile, EvidenceService
from grimoire.hosts.decisions import HookInput, decide_activation, decide_task_context
from grimoire.hosts.surface import HookEvent
from grimoire.mcp import server as server_module
from grimoire.mcp.server import (
    mcp,
    task_claim,
    task_context,
    task_list_ready,
    task_recall,
    task_show,
    task_update,
)
from grimoire.missions.ledger import MissionLedger
from grimoire.missions.review_receipt import write_receipt
from grimoire.missions.schemas import TaskState
from grimoire.missions.service import DEFAULT_LEDGER_RELPATH

TASK_TOOLS = {"task_add", "task_intake", "task_list_ready", "task_show", "task_claim", "task_update", "task_context", "task_recall"}
ACCEPTATION = "un client MCP liste, reclame et clot une tache reelle"
EVIDENCE = Path("_grimoire-runtime-output/evidence")
BOARD = Path("_grimoire/standard/task-board.yaml")


# ── un client MCP, pas un appel de fonction ──────────────────────────────────

def _lowlevel() -> Any:
    # `_lowlevel_server` en mcp 2.x, `_mcp_server` en 1.x : même objet, même `run`.
    return getattr(mcp, "_lowlevel_server", None) or mcp._mcp_server


async def _with_client(scenario: Any) -> Any:
    async with create_client_server_memory_streams() as (client_streams, server_streams), anyio.create_task_group() as tg:
        low = _lowlevel()
        tg.start_soon(low.run, server_streams[0], server_streams[1], low.create_initialization_options())
        async with ClientSession(client_streams[0], client_streams[1]) as session:
            await session.initialize()
            result = await scenario(session)
        tg.cancel_scope.cancel()
    return result


def via_client(scenario: Any) -> Any:
    return anyio.run(_with_client, scenario)


def _json(result):
    """Le corps JSON d'un résultat d'outil, réussi ou marqué ``isError``.

    Depuis que les échecs francs portent ``isError``, un outil rend soit une
    chaîne JSON, soit un ``CallToolResult`` dont le contenu *est* cette même
    chaîne : le drapeau s'ajoute au corps, il ne le remplace pas. Ce helper lit
    les deux formes, ce qui est exactement le contrat qu'on veut vérifier.
    """
    if isinstance(result, str):
        return json.loads(result)
    return json.loads("".join(getattr(block, "text", "") for block in result.content))


def _is_error(result) -> bool:
    """``isError`` tel que le client MCP le verra, quelle que soit la casse du SDK.

    `mcp` 1.x expose `isError`, la 2.x `is_error` avec l'alias : lire l'attribut
    directement testait la casse du SDK installé, pas le fil.
    """
    if isinstance(result, str):
        return False
    dump = getattr(result, "model_dump", None)
    if dump is None:
        return bool(getattr(result, "isError", False))
    return bool(dump(by_alias=True).get("isError", False))


async def call(session: ClientSession, tool: str, **args: Any) -> dict[str, Any]:
    result = await session.call_tool(tool, args)
    text = "".join(getattr(block, "text", "") for block in result.content)
    return dict(_json(text))


# ── le projet : gouverné pour de vrai ────────────────────────────────────────

@pytest.fixture
def projet(tmp_path: Path) -> Path:
    setup_standard_profile(tmp_path, profile_id="governed", task_id="bootstrap")
    registry = tmp_path / "_grimoire/standard/llm-provider-registry.yaml"
    registry.write_text(registry.read_text(encoding="utf-8").replace("enabled: false", "enabled: true", 1), encoding="utf-8")
    return tmp_path


def _ledger(projet: Path) -> MissionLedger:
    return MissionLedger(projet / DEFAULT_LEDGER_RELPATH)


def ouvre(projet: Path) -> str:
    ledger = _ledger(projet)
    mission = ledger.create_mission(title="Travaux", origin="test")
    task = ledger.create_task(mission.id, "Exposer les taches par MCP", acceptance=(ACCEPTATION,), owner="amelia")
    ledger.transition_task(task.id, TaskState.READY, actor_id="amelia")
    return task.id


def prouve(projet: Path, task_id: str) -> None:
    svc = EvidenceService(projet / EVIDENCE)
    pack = svc.create_pack(
        task_id=task_id, profile=EvidenceProfile.STANDARD,
        items=[
            EvidenceItem(id="e1", kind=EvidenceKind.TEST, uri="pytest://", digest="d1", summary=ACCEPTATION),
            EvidenceItem(id="e2", kind=EvidenceKind.LOG, uri="log://", digest="d2", summary=ACCEPTATION),
        ],
        acceptance=(ACCEPTATION,),
    )
    svc.verify(pack, acceptance=(ACCEPTATION,))
    trace = projet / "_grimoire-output/decisions" / task_id / "decision-trace.yaml"
    trace.parent.mkdir(parents=True, exist_ok=True)
    trace.write_text("decisions: []\n", encoding="utf-8")


def board_status(projet: Path, task_id: str) -> str:
    from ruamel.yaml import YAML

    data = YAML(typ="safe").load(projet / BOARD)
    return next(str(t["status"]) for t in data["tasks"] if t["task_id"] == task_id)


def hook_nomme(projet: Path) -> str:
    """La tâche que le hook SessionStart injecte — via la directive, pas le détail."""
    decision = decide_activation(HookInput(event=HookEvent.SESSION_START, project_root=projet))
    ligne = next(line for line in decision.context.splitlines() if "_grimoire-output/evidence/" in line)
    return ligne.split("evidence/")[1].split("/")[0]


# ── la surface existe pour un client ─────────────────────────────────────────

def test_un_client_voit_les_sept_outils() -> None:
    async def scenario(session: ClientSession) -> set[str]:
        return {tool.name for tool in (await session.list_tools()).tools}

    assert via_client(scenario) >= TASK_TOOLS


# ── le scénario de l'issue : lister, réclamer, déplacer, clore ───────────────

def test_un_client_mcp_liste_reclame_deplace_et_clot_une_tache_reelle(projet: Path) -> None:
    tid = ouvre(projet)
    assert hook_nomme(projet) == "bootstrap", "avant tout claim, la session est sur bootstrap"

    async def scenario(session: ClientSession) -> None:
        ready = await call(session, "task_list_ready", project_path=str(projet))
        assert [t["id"] for t in ready["tasks"]] == [tid]

        vue = await call(session, "task_show", task_id=tid, project_path=str(projet))
        assert vue["board"] == "ready"
        assert vue["next_moves_require"]["in_progress"] == ["context_bundle", "provider_policy"]

        # Le gate refuse d'abord : pas de context bundle. Le refus nomme le chemin attendu.
        refus = await call(session, "task_claim", task_id=tid, actor="claude", project_path=str(projet))
        assert refus["blocked"] is True
        assert refus["refusals"][0]["evidence"] == "context_bundle"
        assert f"_grimoire-output/context/{tid}/context-bundle.yaml" in refus["refusals"][0]["remedy"]

        # `task_context` produit le bundle — c'est le remède.
        ctx = await call(session, "task_context", task_id=tid, project_path=str(projet))
        assert ctx["task"]["id"] == tid and (projet / ctx["context_bundle_path"]).is_file()

        pris = await call(session, "task_claim", task_id=tid, actor="claude", project_path=str(projet))
        assert pris["transition"] == "ready → claimed" and pris["claim"]["actor_id"] == "claude"

        # Sans argument, l'outil dit sur quelle tâche la session est, et d'où il le sait.
        courante = await call(session, "task_context", project_path=str(projet))
        assert (courante["task_id"], courante["resolved_from"]) == (tid, "ledger_claim")

        assert (await call(session, "task_list_ready", project_path=str(projet)))["count"] == 0

        en_cours = await call(session, "task_update", task_id=tid, action="move", to="running", project_path=str(projet))
        assert en_cours["status"] == "running"

        revue = await call(session, "task_update", task_id=tid, action="move", to="needs_verification", project_path=str(projet))
        assert revue["blocked"] is True
        assert {r["evidence"] for r in revue["refusals"]} == {"evidence_pack", "decision_trace"}

    via_client(scenario)

    # Le board projeté et le hook reflètent le mouvement sans export manuel.
    assert board_status(projet, tid) == "in_progress"
    assert hook_nomme(projet) == tid
    prompt = decide_task_context(HookInput(event=HookEvent.USER_PROMPT_SUBMIT, project_root=projet))
    assert f"Tâche courante : {tid}" in prompt.context

    prouve(projet, tid)

    async def cloture(session: ClientSession) -> None:
        revue = await call(session, "task_update", task_id=tid, action="move", to="needs_verification", project_path=str(projet))
        assert revue["board"] == "review"
        write_receipt(projet, tid, "READY", reviewer_id="relecteur")  # W3-01 : la clôture exige le reçu
        clos = await call(session, "task_update", task_id=tid, action="close", project_path=str(projet))
        assert clos["transition"] == "needs_verification → closed"

    via_client(cloture)
    assert board_status(projet, tid) == "accepted"
    assert _ledger(projet).get_task(tid).status is TaskState.CLOSED  # type: ignore[union-attr]
    assert hook_nomme(projet) == "bootstrap", "une tâche close n'est plus la tâche courante"


def test_bloquer_exige_un_motif_et_le_board_le_montre(projet: Path) -> None:
    tid = ouvre(projet)
    task_context(task_id=tid, project_path=str(projet))
    task_claim(tid, actor="claude", project_path=str(projet))
    task_update(tid, "move", to="running", project_path=str(projet))
    assert "reason" in _json(task_update(tid, "block", project_path=str(projet)))["error"]
    bloque = _json(task_update(tid, "block", reason="service tiers en panne", project_path=str(projet)))
    assert bloque["status"] == "blocked"
    assert board_status(projet, tid) == "blocked"


# ── contrôle négatif : l'outil MCP ne contourne pas le gate ──────────────────

def test_l_outil_mcp_passe_par_le_gate_et_un_gate_rouge_ne_change_rien(
    projet: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si `task_update` écrivait au ledger sans consulter `check_transition`,
    l'espion ne serait pas appelé et l'événement serait appendé : ce test
    échouerait sur l'une ou l'autre assertion."""
    from grimoire.missions import service as service_module
    from grimoire.missions.gates import GateRefusal, GateVerdict

    tid = ouvre(projet)
    ledger = _ledger(projet)
    consulte: list[tuple[str, str]] = []

    def gate_rouge(root: Path, task: object, from_board: str, to_board: str) -> GateVerdict:
        consulte.append((from_board, to_board))
        return GateVerdict("espion", "hard_fail", (GateRefusal("preuve-x", "absente", "la produire"),))

    monkeypatch.setattr(service_module, "check_transition", gate_rouge)
    avant = len(ledger.list_events())

    refus = _json(task_update(tid, "move", to="cancelled", project_path=str(projet)))
    assert refus["blocked"] is True and refus["transition"] == "espion"
    assert consulte == [("ready", "archived")]
    assert len(MissionLedger(projet / DEFAULT_LEDGER_RELPATH).list_events()) == avant
    assert MissionLedger(projet / DEFAULT_LEDGER_RELPATH).get_task(tid).status is TaskState.READY  # type: ignore[union-attr]


def test_le_refus_du_cli_et_celui_de_mcp_sont_le_meme(projet: Path) -> None:
    """Deux surfaces, un service : la même transition refusée pour la même raison."""
    from typer.testing import CliRunner

    from grimoire.cli.app import app

    tid = ouvre(projet)
    cli = CliRunner().invoke(app, ["--output", "json", "task", "claim", tid, "--project-root", str(projet)])
    par_cli = _json(cli.output)
    par_mcp = _json(task_claim(tid, project_path=str(projet)))
    assert cli.exit_code == 1 and par_cli["blocked"] is True
    assert par_cli["refusals"] == par_mcp["refusals"]


# ── task_recall (#141) : le même rappel que le hook et le CLI ────────────────


def test_task_recall_est_honnetement_vide_pour_une_tache_neuve(projet: Path) -> None:
    tid = ouvre(projet)
    rappel = _json(task_recall(task_id=tid, project_path=str(projet)))
    assert rappel["task_id"] == tid
    assert rappel["has_content"] is False


def test_task_recall_fait_remonter_la_cause_d_une_jumelle_qui_a_echoue(projet: Path) -> None:
    ledger = _ledger(projet)
    mission = ledger.list_missions()[0] if ledger.list_missions() else None
    mission_id = mission.id if mission else ledger.create_mission(title="Travaux", origin="test").id
    premiere = ledger.create_task(
        mission_id, "Brancher le webhook de paiement", acceptance=(ACCEPTATION,), owner="claude"
    )
    ledger.transition_task(premiere.id, TaskState.READY, actor_id="claude")
    ledger.transition_task(premiere.id, TaskState.CLAIMED, actor_id="claude")
    ledger.transition_task(premiere.id, TaskState.RUNNING, actor_id="claude")
    ledger.transition_task(
        premiere.id, TaskState.FAILED, actor_id="claude", reason="webhook de paiement : signature invalide"
    )
    jumelle = ledger.create_task(
        mission_id, "Brancher le webhook de paiement (bis)", acceptance=(ACCEPTATION,), owner="claude"
    )

    rappel = _json(task_recall(task_id=jumelle.id, project_path=str(projet)))

    assert rappel["has_content"] is True
    assert any("signature invalide" in s["causes"][0] for s in rappel["siblings"] if s["causes"])
    assert "signature invalide" in rappel["text"]


def test_task_recall_sans_argument_resout_la_tache_active(projet: Path) -> None:
    tid = ouvre(projet)
    task_context(task_id=tid, project_path=str(projet))
    task_claim(tid, actor="claude", project_path=str(projet))

    rappel = _json(task_recall(project_path=str(projet)))

    assert rappel["task_id"] == tid


def test_le_rappel_du_cli_et_celui_de_mcp_sont_le_meme(projet: Path) -> None:
    from typer.testing import CliRunner

    from grimoire.cli.app import app

    tid = ouvre(projet)
    par_mcp = _json(task_recall(task_id=tid, project_path=str(projet)))
    cli = CliRunner().invoke(
        app, ["--output", "json", "task", "recall", tid, "--project-root", str(projet)]
    )
    par_cli = _json(cli.output)
    assert cli.exit_code == 0, cli.output
    assert par_cli["text"] == par_mcp["text"]


# ── erreurs lisibles ─────────────────────────────────────────────────────────

def test_sans_ledger_la_liste_est_vide_et_le_dit(tmp_path: Path) -> None:
    out = _json(task_list_ready(project_path=str(tmp_path)))
    assert out["count"] == 0 and "task add" in out["note"]
    assert not (tmp_path / DEFAULT_LEDGER_RELPATH).exists()


def test_une_tache_inconnue_et_un_etat_inconnu_sont_nommes(projet: Path) -> None:
    ouvre(projet)
    assert "inconnue" in _json(task_show("GAO-nulle-001", project_path=str(projet)))["error"]
    inconnu = _json(task_update("x", "move", to="fini", project_path=str(projet)))
    assert "fini" in inconnu["error"] and "running" in inconnu["states"]
    assert "actions" in _json(task_update("x", "teleport", project_path=str(projet)))


def test_le_serveur_expose_les_outils_de_tache_sous_leur_nom() -> None:
    assert {name for name in dir(server_module) if name.startswith("task_")} >= TASK_TOOLS


# ── Un refus de gate n'est pas une panne d'outil ──────────────────────────────


class TestGateRefusalIsNotAToolFailure:
    """Choix figé : un refus de gate de preuve n'est **pas** marqué `isError`.

    La porte a fonctionné, l'appel a répondu, et le corps nomme la preuve
    manquante et son remède — ce n'est pas une panne d'outil. La revue
    adversariale de la PR #324 l'a relevé comme un risque pour un hôte qui
    filtre sur ce drapeau ; le choix est assumé, donc il est figé par un test
    plutôt que laissé tacite. L'inverser, c'est faire échouer ce test, pas
    changer un détail en silence.
    """

    def test_un_claim_refuse_repond_sans_is_error(self, projet: Path) -> None:
        tid = ouvre(projet)
        result = task_claim(tid, project_path=str(projet))
        assert _json(result)["blocked"] is True
        assert not _is_error(result), (
            "un refus de gate est une réponse structurée, pas une panne : le marquer "
            "isError ferait croire à l'hôte que l'outil a échoué"
        )

    def test_une_panne_franche_reste_marquee(self, projet: Path) -> None:
        result = task_show("GAO-nulle-001", project_path=str(projet))
        assert "error" in _json(result)
        assert _is_error(result), "une tâche inconnue est une panne d'appel, elle doit porter isError"


# ── pilotage humain (issue #638, lot B) : les mêmes gestes par MCP ───────────

def test_task_update_prioritise_commente_accuse_et_annule_avec_raison(projet: Path) -> None:
    tid = ouvre(projet)
    task_context(task_id=tid, project_path=str(projet))  # le bundle que le gate du claim exige
    assert _json(task_claim(tid, actor="claude", project_path=str(projet)))["status"] == "claimed"

    prio = _json(task_update(tid, "prioritize", to="high", reason="bloque la release", project_path=str(projet)))
    assert prio["priority"] == "high" and prio["change"] == "priority → high"
    assert "urgent" in _json(task_update(tid, "prioritize", to="urgent", project_path=str(projet)))["error"]

    assert "text" in _json(task_update(tid, "comment", project_path=str(projet)))["error"]
    note = _json(task_update(tid, "comment", text="relis l'ADR-007", kind="comment", actor="guilhem", project_path=str(projet)))
    directive_id = note["directive"]["id"]
    montre = _json(task_show(tid, project_path=str(projet)))
    assert montre["directives_pending"] == 1 and montre["effective_priority"] == "high"
    rappel = _json(task_recall(tid, project_path=str(projet)))
    assert [d["text"] for d in rappel["directives"]] == ["relis l'ADR-007"]

    ack = _json(task_update(tid, "ack", directive_id=directive_id, actor="claude", project_path=str(projet)))
    assert ack["directive"]["acknowledged_at"]
    assert "directive_id" in _json(task_update(tid, "ack", project_path=str(projet)))["error"]

    assert "reason" in _json(task_update(tid, "cancel", project_path=str(projet)))["error"]
    refus = _json(task_update(tid, "cancel", reason="chantier abandonné", actor="guilhem", project_path=str(projet)))
    assert refus["blocked"] is True and refus["refusals"][0]["evidence"] == "claim"
    annule = _json(task_update(tid, "cancel", reason="chantier abandonné", actor="guilhem", force=True, project_path=str(projet)))
    assert annule["transition"] == "claimed → cancelled"
    assert board_status(projet, tid) == "archived"


# ── #714 : `task_add(description=…)` la conserve, `task_show` et `task_context` la rendent ──


def test_task_add_mcp_conserve_la_description(projet: Path) -> None:
    async def scenario(session: ClientSession) -> None:
        added = await call(
            session, "task_add", title="Brancher le cache", acceptance=[ACCEPTATION], owner="amelia",
            description="Le cache tombe sous charge : voir issue #12", project_path=str(projet),
        )
        assert added["description"] == "Le cache tombe sous charge : voir issue #12"
        vue = await call(session, "task_show", task_id=added["id"], project_path=str(projet))
        assert vue["description"] == "Le cache tombe sous charge : voir issue #12"
        ctx = await call(session, "task_context", task_id=added["id"], project_path=str(projet))
        assert ctx["task"]["description"] == "Le cache tombe sous charge : voir issue #12"
        assert ctx["context_bundle"]["task_summary"]["description"] == "Le cache tombe sous charge : voir issue #12"

        sans = await call(session, "task_add", title="Sans brief", acceptance=[ACCEPTATION], project_path=str(projet))
        assert sans["description"] == ""

        trop = await call(session, "task_add", title="Trop", acceptance=[ACCEPTATION], description="x" * 4001, project_path=str(projet))
        assert "description trop longue" in json.dumps(trop)

    via_client(scenario)


# ── R07 : task_intake, la proposition sans écriture ──────────────────────────


def test_task_intake_meme_sortie_que_le_cli_et_n_ecrit_rien(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from grimoire.cli.cmd_task import task_app
    from grimoire.mcp.server import task_intake

    texte = "Implement the recipe schema and delete the old one"
    (tmp_path / "project-context.yaml").write_text("project:\n  name: t\n", encoding="utf-8")

    def instantane() -> dict[str, bytes]:
        return {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    avant = instantane()
    via_mcp = json.loads(task_intake(texte, project_path=str(tmp_path)))
    res = CliRunner().invoke(task_app, ["add", "--intake", texte, "--project-root", str(tmp_path)])
    assert res.exit_code == 0, res.output
    assert via_mcp == json.loads(res.stdout)
    assert via_mcp["written"] is False and via_mcp["task_proposals"]
    assert instantane() == avant
    assert not (tmp_path / DEFAULT_LEDGER_RELPATH).exists()


def test_task_intake_refuse_un_texte_blanc(tmp_path: Path) -> None:
    from grimoire.mcp.server import task_intake

    refus = task_intake("   ", project_path=str(tmp_path))
    assert "attend le texte" in json.dumps(refus.model_dump() if hasattr(refus, "model_dump") else refus, ensure_ascii=False)


# ── idea_add (I13) ───────────────────────────────────────────────────────────


def test_idea_add_borne_le_texte_et_la_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.mcp import idea_tools
    from grimoire.mcp.idea_tools import IDEA_ADD_LIMIT, idea_add

    monkeypatch.setattr(idea_tools, "_idea_adds", {})
    monkeypatch.delenv("GRIMOIRE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    too_long = _json(idea_add("x" * 501, project_path=str(tmp_path)))
    assert "501" in too_long["error"] and "500" in too_long["error"]
    assert not (tmp_path / "_grimoire-runtime-output" / "ledger" / "ideas.jsonl").exists()
    for n in range(IDEA_ADD_LIMIT):
        got = _json(idea_add(f"idée {n}", project_path=str(tmp_path)))
        assert got["source"] == "agent" and got["state"] == "open"
    refused = _json(idea_add("de trop", project_path=str(tmp_path)))
    assert "20" in refused["error"] and "session" in refused["error"]
    journal = tmp_path / "_grimoire-runtime-output" / "ledger" / "ideas.jsonl"
    assert len(journal.read_text(encoding="utf-8").splitlines()) == IDEA_ADD_LIMIT
    # Une autre session repart de zéro.
    monkeypatch.setenv("GRIMOIRE_SESSION_ID", "autre")
    assert _json(idea_add("nouvelle session", project_path=str(tmp_path)))["id"]


def test_la_liste_ne_repete_pas_le_conseil_de_lancement(projet: Path) -> None:
    tid = ouvre(projet)
    listed = _json(task_list_ready(project_path=str(projet)))["tasks"]
    assert listed and all("agents_advice" not in t for t in listed)
    assert _json(task_show(tid, project_path=str(projet)))["agents_advice"]
