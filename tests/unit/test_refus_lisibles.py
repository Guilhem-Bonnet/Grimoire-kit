"""Un refus se comprend et dit comment continuer : le texte change, jamais la décision."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from grimoire.bridges.schemas import HostId
from grimoire.core.agentic_standard import setup_standard_profile
from grimoire.core.standard_task_scaffold import scaffold_task_artifacts
from grimoire.evidence import EvidenceItem, EvidenceKind, EvidenceProfile, EvidenceService
from grimoire.hosts.decisions import Outcome, evidence_gate, run_decision, tool_policy
from grimoire.hosts.decisions._shared import HookInput
from grimoire.hosts.events import HookEvent
from grimoire.hosts.runtime import run_hook
from grimoire.missions.schemas import TaskState
from grimoire.missions.service import TaskService

SESSION = "sess-refus"


@pytest.fixture(autouse=True)
def _isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("GRIMOIRE_TASK_ID", "GRIMOIRE_ACTOR", "CLAUDE_CODE_SESSION_ID", "GRIMOIRE_UNATTENDED",
                "GRIMOIRE_SESSION_ID", "CLAUDE_PROJECT_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    # Machine chargée : un dépassement de budget changerait un « allow » en refus sans rien dire du texte.
    monkeypatch.setattr(tool_policy, "POLICY_BUDGET_S", 60.0)


def _project(root: Path, profile: str) -> Path:
    setup_standard_profile(root, profile_id=profile, task_id="bootstrap")
    return root


def _pre(root: Path, tool: str, value: str) -> Any:
    key = "command" if tool == "Bash" else "file_path"
    return run_decision(
        "grimoire.tool-policy",
        HookInput(event=HookEvent.PRE_TOOL_USE, project_root=root, tool_name=tool,
                  tool_input={key: value}, session_id=SESSION),
    )


#: (outil, commande ou chemin, décision en starter, en governed, en production).
DECISIONS = [
    ("Bash", "ls -la", "allow", "allow", "allow"),
    ("Read", "README.md", "allow", "allow", "allow"),
    ("Edit", "src/app.py", "allow", "allow", "allow"),
    ("Bash", "rm -rf build", "deny", "deny", "ask"),
    ("Bash", "git push --force origin main", "deny", "deny", "ask"),
    ("Bash", "cat .env", "deny", "deny", "deny"),
    ("Read", ".env", "deny", "deny", "deny"),
    ("Bash", "echo ~/.grimoire/control/x", "deny", "deny", "deny"),
    ("Bash", "echo x > ~/.grimoire/control/x", "deny", "deny", "deny"),
    ("Bash", 'git commit -m "note sur ~/.grimoire/control"', "allow", "allow", "allow"),
    ("Write", "_grimoire-output/human-turns.jsonl", "deny", "deny", "deny"),
    ("Bash", "grimoire-hook --event UserPromptSubmit", "allow", "deny", "deny"),
    ("Bash", "claude -c", "allow", "deny", "deny"),
    ("Bash", "sed -i s/a/b/ _grimoire/standard/standard-profile.yaml", "ask", "ask", "ask"),
    ("Bash", "echo " + "a" * 70_000, "deny", "deny", "deny"),
]


@pytest.mark.parametrize(("column", "profile"), [(0, "starter"), (1, "governed"), (2, "production")])
def test_les_decisions_ne_changent_pas(tmp_path: Path, column: int, profile: str) -> None:
    root = _project(tmp_path / "p", profile)
    got = [(tool, value[:60], _pre(root, tool, value).outcome.value) for tool, value, *_ in DECISIONS]
    assert got == [(tool, value[:60], expected[column]) for tool, value, *expected in DECISIONS]


@pytest.mark.parametrize(
    ("tool", "value", "attendu"),
    [
        ("Bash", "rm -rf build", ("suppression forcée", "sans retour possible", "Pour continuer", "réversible")),
        ("Bash", "cat .env", ("réservé aux secrets", ".env", "Pour continuer", "citation peut suffire à déclencher ce refus")),
        ("Bash", "echo ~/.grimoire/control/x", ("Pour continuer", "outil de lecture ou d'édition")),
        ("Bash", "grimoire-hook --event UserPromptSubmit", ("Pour continuer", "outil de lecture ou d'édition")),
        ("Bash", "echo " + "a" * 70_000, ("Pour continuer",)),
    ],
    ids=("destructif", "secret", "zone", "rejeu", "trop-long"),
)
def test_un_refus_dit_comment_continuer(tmp_path: Path, tool: str, value: str, attendu: tuple[str, ...]) -> None:
    reason = _pre(_project(tmp_path / "p", "governed"), tool, value).reason
    for morceau in attendu:
        assert morceau in reason
    assert "Destructive" not in reason and "manifest" not in reason


def test_une_confirmation_est_en_francais(tmp_path: Path) -> None:
    decision = _pre(_project(tmp_path / "p", "production"), "Bash", "rm -rf build")
    assert decision.outcome is Outcome.ASK
    assert "sans retour possible" in decision.reason
    assert decision.reason.endswith("(profil strict).")


_REGLE = """rules:
  - id: maison
    action_kinds: []
    mutation_classes: [{classe}]
    risk_profiles: []
    verdict_on_match: {verdict}
    reason_template:{motif}
"""


@pytest.mark.parametrize("motif", ["", ' ""', " 12", " [a, b]"], ids=("absent", "vide", "nombre", "liste"))
@pytest.mark.parametrize(("verdict", "attendu"), [("block", Outcome.DENY), ("warn", Outcome.ASK)])
@pytest.mark.parametrize(("tool", "value"), [("Bash", "touch a.py"), ("Write", "src/app.py")])
def test_une_regle_maison_sans_motif_lisible_garde_sa_decision(
    tmp_path: Path, tool: str, value: str, motif: str, verdict: str, attendu: Outcome
) -> None:
    root = _project(tmp_path / "p", "starter")
    (root / "_grimoire/standard/policies.yaml").write_text(
        _REGLE.format(classe="mutation_controlled", verdict=verdict, motif=motif), encoding="utf-8"
    )
    decision = _pre(root, tool, value)
    assert decision.outcome is attendu
    assert "erreur" not in decision.reason.lower() and "Error" not in decision.reason
    assert "None" not in decision.reason


@pytest.mark.parametrize("fichier", [".env", ".env.example", "certs/serveur.pem"])
def test_le_refus_d_un_secret_ne_pousse_pas_a_en_demander_le_contenu(tmp_path: Path, fichier: str) -> None:
    reason = _pre(_project(tmp_path / "p", "governed"), "Read", fichier).reason
    assert "réservé aux secrets" in reason
    assert "sans lui demander ce que contient ce fichier" in reason
    assert "exemple sans secret" not in reason


@pytest.mark.parametrize("commande", ["rm -f .env", "rm -rf build && cat .env"], ids=("meme-fichier", "autre-fichier"))
def test_une_suppression_et_un_secret_sont_deux_faits(tmp_path: Path, commande: str) -> None:
    reason = _pre(_project(tmp_path / "p", "production"), "Bash", commande).reason
    assert "suppression forcée ou récursive, et la commande nomme .env." in reason


def test_un_message_de_commit_refuse_dit_comment_le_passer(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", "governed")
    refus = _pre(root, "Bash", 'git commit -m "docs: ignore .env"')
    assert refus.outcome is Outcome.DENY
    assert "`git commit -F`" in refus.reason
    # Le conseil tient : la même action, message dans un fichier, passe.
    assert _pre(root, "Bash", "git commit -F message.txt").outcome is Outcome.ALLOW


_LIMITE = """rules:
  - id: limite
    action_kinds: []
    mutation_classes: []
    risk_profiles: []
    verdict_on_match: block
    reason_template: "limite"
{limite}
"""


@pytest.mark.parametrize(
    ("limite", "attendu"),
    [
        ("    per_session:\n      max_writes: 1", "remets les compteurs à zéro ou relève la limite"),
        ('    cooldown_after:\n      pattern: "Write"\n      count: 1\n      minutes: 5', "attends la fin de ce délai"),
    ],
    ids=("budget", "delai"),
)
def test_une_limite_de_session_dit_ce_qui_la_leve(tmp_path: Path, limite: str, attendu: str) -> None:
    root = _project(tmp_path / "p", "starter")
    (root / "_grimoire/standard/policies.yaml").write_text(_LIMITE.format(limite=limite), encoding="utf-8")
    _pre(root, "Write", "a.py")
    decision = _pre(root, "Write", "b.py")
    assert decision.outcome is Outcome.DENY
    assert attendu in decision.reason
    assert "réversible" not in decision.reason


def test_chaque_commande_destructive_a_son_nom_en_francais() -> None:
    from grimoire.hosts.decisions import tool_facts

    noms = {label for _, label in tool_facts._DESTRUCTIVE_PATTERNS}
    noms |= {label for *_, label in tool_facts._INTERPRETED_DESTRUCTIVE}
    assert noms - set(tool_policy._ACTIONS) == set()


@pytest.mark.parametrize(
    "command",
    ["python -c \"import shutil; shutil.rmtree('x')\"", "node -e \"require('fs').rmSync('x')\""],
    ids=("python", "javascript"),
)
def test_une_suppression_en_code_interprete_est_en_francais(tmp_path: Path, command: str) -> None:
    reason = _pre(_project(tmp_path / "p", "governed"), "Bash", command).reason
    assert "delete" not in reason and "suppression" in reason


def _stop(root: Path, session: str) -> Any:
    body = {"session_id": session, "hook_event_name": HookEvent.STOP.value, "cwd": str(root), "stop_hook_active": False}
    return run_hook(body, host_id=HostId.CLAUDE_CODE_CLI, event=HookEvent.STOP, project_root=root)[1]


def _held_task(root: Path) -> tuple[TaskService, str]:
    service = TaskService(root)
    tid = service.add("Travail", ("le test passe",), owner="moi", actor="claude", ready=True).task.id
    service.context(tid)
    service.claim(tid, "claude", host="host-claude-code-cli")
    service.transition(tid, TaskState.RUNNING, "claude")
    service.attach_session(tid, SESSION, session_host="claude-code-cli", actor="claude")
    scaffold_task_artifacts(root, task_id=tid, profile_id="governed")
    return service, tid


def test_la_derogation_est_citee_a_la_session_qui_tient_la_tache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "p", "governed")
    registry = root / "_grimoire/standard/llm-provider-registry.yaml"
    registry.write_text(registry.read_text(encoding="utf-8").replace("enabled: false", "enabled: true", 1), encoding="utf-8")
    service, tid = _held_task(root)
    body = {"session_id": SESSION, "hook_event_name": HookEvent.POST_TOOL_USE.value, "cwd": str(root),
            "tool_name": "Edit", "tool_input": {"file_path": str(root / "src/app.py"), "old_string": "a", "new_string": "b"}}
    run_hook(body, host_id=HostId.CLAUDE_CODE_CLI, event=HookEvent.POST_TOOL_USE, project_root=root)

    decision = _stop(root, SESSION)
    assert decision.outcome is Outcome.BLOCK
    assert f"Override Gate {tid}: <raison>" in decision.reason

    # Sans personne devant l'écran, ou sans hôte nommé, la phrase serait refusée : on ne la propose pas.
    sans_hote = HookInput(event=HookEvent.STOP, project_root=root, session_id=SESSION)
    assert evidence_gate._override_hint(sans_hote, tid) == ""
    monkeypatch.setenv("GRIMOIRE_UNATTENDED", " 1 ")
    seule = _stop(root, SESSION)
    assert seule.outcome is Outcome.BLOCK
    assert "Override Gate" not in seule.reason
    monkeypatch.delenv("GRIMOIRE_UNATTENDED")

    # Rendue pour vérification : plus de claim, la phrase serait refusée, on ne la propose pas.
    evidence = EvidenceService(root / "_grimoire-runtime-output" / "evidence")
    item = EvidenceItem(id="e1", kind=EvidenceKind.TEST, uri="pytest://", digest="d1", summary="le test passe")
    pack = evidence.create_pack(task_id=tid, profile=EvidenceProfile.STANDARD, items=[item], acceptance=("le test passe",))
    evidence.verify(pack, acceptance=("le test passe",))
    service.transition(tid, TaskState.NEEDS_VERIFICATION, "claude")
    rendue = _stop(root, SESSION)
    assert rendue.outcome is Outcome.BLOCK
    assert "Override Gate" not in rendue.reason
