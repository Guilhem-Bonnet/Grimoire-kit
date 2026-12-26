"""Le journal des tâches reste sur le poste : il porte des sessions et des chemins de la machine.

Un `git add -A` l'envoyait dans le dépôt, public ou non. Le tableau des tâches, lui, reste suivi.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from grimoire.cli.uninstall_plan import _strip_gitignore
from grimoire.core.standard_generation import (
    GITIGNORE_SECTION,
    LEDGER_IGNORE,
    LEDGER_IGNORE_BLOCK,
    ensure_grimoire_gitignore,
)

LEDGER = "_grimoire-runtime-output/ledger"
LOCAL = (f"{LEDGER}/events.jsonl", f"{LEDGER}/.events.jsonl.lock", f"{LEDGER}/leases/a.json")
SHARED = (f"{LEDGER}/ideas.jsonl", "_grimoire/standard/task-board.yaml", "_grimoire-output/evidence/a/evidence-pack.md")
#: La section telle que les versions précédentes la posaient.
BEFORE = GITIGNORE_SECTION.replace(LEDGER_IGNORE_BLOCK, "")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    for name in (*LOCAL, *SHARED):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    return tmp_path


def taken(root: Path) -> set[str]:
    """Ce qu'un ``git add -A`` prendrait."""
    done = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"], cwd=root, check=True, capture_output=True, text=True, timeout=30
    )
    return set(done.stdout.split()) - {".gitignore"}


@pytest.mark.parametrize("existing", ["", BEFORE, f"node_modules/\n\n{BEFORE}\n# à moi\ndist/\n"])
def test_git_prend_le_tableau_et_les_idees_pas_le_journal(repo: Path, existing: str) -> None:
    (repo / ".gitignore").write_text(existing, encoding="utf-8")
    assert ensure_grimoire_gitignore(repo) is not None
    assert taken(repo) == set(SHARED)
    assert ensure_grimoire_gitignore(repo) is None, "une seule fois"


def test_un_journal_deja_suivi_le_reste(repo: Path) -> None:
    subprocess.run(["git", "add", LOCAL[0]], cwd=repo, check=True, timeout=30)
    ensure_grimoire_gitignore(repo)
    assert LOCAL[0] in taken(repo)


@pytest.mark.parametrize("rule", [
    "_grimoire-runtime-output", "/_grimoire-runtime-output/", "**/_grimoire-runtime-output", "_grimoire-runtime-output/*",
    f"{LEDGER}/", f"!{LEDGER}/", f"!/{LEDGER}/events.jsonl",
])
def test_le_choix_du_projet_prime(repo: Path, rule: str) -> None:
    (repo / ".gitignore").write_text(f"{BEFORE}\n{rule}\n", encoding="utf-8")
    before = taken(repo)
    ensure_grimoire_gitignore(repo)
    assert taken(repo) == before


@pytest.mark.parametrize("line", [f"# {LEDGER}/", "_grimoire-runtime-output/flows/"])
def test_un_commentaire_ou_un_autre_dossier_n_est_pas_un_choix(repo: Path, line: str) -> None:
    (repo / ".gitignore").write_text(f"{BEFORE}\n{line}\n", encoding="utf-8")
    ensure_grimoire_gitignore(repo)
    assert taken(repo) == set(SHARED)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_les_lignes_ajoutees_se_retirent_avec_la_section(repo: Path, newline: str) -> None:
    mine = f"node_modules/\n\n{BEFORE}\n# à moi\ndist/\n".replace("\n", newline)
    (repo / ".gitignore").write_bytes(mine.encode())
    ensure_grimoire_gitignore(repo)
    text = (repo / ".gitignore").read_bytes().decode()
    assert LEDGER_IGNORE in text
    left = _strip_gitignore(text)
    assert left == _strip_gitignore(mine) and left is not None and "grimoire" not in left
