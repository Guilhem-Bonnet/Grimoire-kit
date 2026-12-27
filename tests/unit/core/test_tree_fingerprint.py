"""Empreinte de l'arbre de travail (issue #582 lot B, suite) — détecte un run périmé.

Sans cette empreinte, un run de test enregistré par ``record_acceptance_test_run``
reste vert pour toujours, même après que le code a changé sous lui — le trou
identifié en revue de la PR #585 : un agent lance ``gate run-tests`` tôt, puis
modifie le code, et le gate reste vert sur du code jamais exercé.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from grimoire.core import file_memo
from grimoire.core.standard_checks import tree_fingerprint as tf
from grimoire.core.standard_checks.tree_fingerprint import TreeTooLargeForViewError, compute_tree_fingerprint


def _git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)


def _commit(root: Path, message: str) -> None:
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", message], check=True)


# ── Hors dépôt git : repli sur (chemin, taille, mtime_ns) ───────────────────


def test_fs_fallback_is_stable_when_nothing_changes(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) == compute_tree_fingerprint(tmp_path)


def test_fs_fallback_changes_when_a_source_file_changes(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    # Taille différente, pas seulement le contenu : la mtime seule peut ne pas
    # bouger d'une écriture à l'autre sur un système de fichiers à faible
    # résolution, la taille si.
    (tmp_path / "app.py").write_text("print('v1')\nprint('v2')\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before != after


def test_fs_fallback_ignores_grimoire_output(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    output_dir = tmp_path / "_grimoire-output" / "evidence" / "bootstrap"
    output_dir.mkdir(parents=True)
    (output_dir / "test-run.json").write_text("{}\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


def test_fs_fallback_ignores_runtime_output(tmp_path: Path) -> None:
    """Le ledger, les preuves et les journaux d'autorité sont écrits par le mécanisme lui-même (W3-03)."""
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    for rel in ("ledger/events.jsonl", "evidence/pack.json", "flows/authority/check-approval.authority.jsonl"):
        path = tmp_path / "_grimoire-runtime-output" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) == before


def test_git_mode_ignores_runtime_output(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    path = tmp_path / "_grimoire-runtime-output" / "ledger" / "events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{}\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) == before


def test_fs_fallback_ignores_dependency_and_build_dirs(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    for noisy in (".venv/lib/x.py", "node_modules/pkg/index.js", "target/debug/bin"):
        path = tmp_path / noisy
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("noise\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


#: Ce que Terraform, Terragrunt, tox, nox, Next.js et Gradle téléchargent ou reconstruisent, et le ``.cache`` de tous.
_CACHES = (".terraform", ".terragrunt-cache", ".tox", ".nox", ".next", ".gradle", ".cache")


@pytest.mark.parametrize("name", _CACHES)
def test_sans_git_ce_qu_un_outil_telecharge_ne_perime_rien(tmp_path: Path, name: str) -> None:
    """Un projet Terraform sans git relisait 16 Go d'extensions téléchargées à chaque ouverture d'« À traiter »."""
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text("# v1\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path), compute_tree_fingerprint(tmp_path, content_only=True)
    plugin = tmp_path / "infra" / name / "providers" / "aws_v5"
    plugin.parent.mkdir(parents=True)
    plugin.write_bytes(b"\x7fELF")
    assert (compute_tree_fingerprint(tmp_path), compute_tree_fingerprint(tmp_path, content_only=True)) == before


@pytest.mark.parametrize("content_only", [False, True])
def test_dans_un_depot_c_est_gitignore_qui_dit_ce_qui_ne_compte_pas(tmp_path: Path, content_only: bool) -> None:
    """Un fichier suivi par git compte, même rangé sous un nom de cache ; ignoré par git, il ne compte pas."""
    module = tmp_path / ".terraform" / "module.tf"
    module.parent.mkdir()
    module.write_text("# v1\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("plugins/\n", encoding="utf-8")
    _git_repo(tmp_path)
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path, content_only=content_only)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "aws").write_bytes(b"\x7fELF")
    assert compute_tree_fingerprint(tmp_path, content_only=content_only) == before
    module.write_text("# v2\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path, content_only=content_only) != before


@pytest.mark.parametrize("tracked_sibling", [False, True], ids=["dossier-neuf", "dossier-suivi"])
def test_la_copie_de_travail_d_un_autre_agent_ne_perime_pas_mes_tests(tmp_path: Path, tracked_sibling: bool) -> None:
    """Claude Code range ses copies de travail dans le projet : 2,5 Go relus à chaque fin de tâche, sur un vrai dépôt."""
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    if tracked_sibling:  # git nomme alors chaque copie (« ?? .claude/worktrees/a/ ») au lieu du dossier entier
        (tmp_path / ".claude" / "worktrees").mkdir(parents=True)
        (tmp_path / ".claude" / "worktrees" / "README.md").write_text("copies\n", encoding="utf-8")
    _git_repo(tmp_path)
    _commit(tmp_path, "init")
    copy = tmp_path / ".claude" / "worktrees" / "a"
    subprocess.run(["git", "-C", str(tmp_path), "worktree", "add", "-q", "-b", "a", str(copy)], check=True)
    before = compute_tree_fingerprint(tmp_path)
    (copy / "app.py").write_text("print('un autre agent')\n", encoding="utf-8")
    (copy / "neuf.py").write_text("pass\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) == before

    (tmp_path / ".claude" / "notes.md").write_text("à moi\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert after != before, "ce que le projet a de non suivi à côté compte toujours"
    (tmp_path / ".claude" / "notes.md").write_text("à moi, retouché\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) != after


def _project_with_a_copy(root: Path, copy: Path) -> None:
    """Un dépôt *root*, et sa copie de travail *copy*."""
    root.mkdir(exist_ok=True)
    (root / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _git_repo(root)
    _commit(root, "init")
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "-b", "copie", str(copy)], check=True)


@pytest.mark.parametrize(
    "pointer",
    ["", "gitdir: ailleurs\n", "gitdir: /introuvable/.git/worktrees/a\n", "gitdir: worktrees/a\n", "copie du vrai"],
)
def test_un_fichier_git_pose_a_la_main_ne_cache_pas_un_dossier(tmp_path: Path, pointer: str) -> None:
    """Même quand il désigne un dossier qui existe, ou qu'on l'a recopié d'une vraie copie de travail."""
    root = tmp_path / "projet"
    _project_with_a_copy(root, tmp_path / "copie")
    new = root / "neuf"
    (new / "worktrees" / "a").mkdir(parents=True)
    if pointer == "copie du vrai":
        pointer = (tmp_path / "copie" / ".git").read_text(encoding="utf-8")
    (new / ".git").write_text(pointer, encoding="utf-8")
    (new / "code.py").write_text("x = 1\n", encoding="utf-8")
    before = compute_tree_fingerprint(root)
    (new / "code.py").write_text("x = 2\n", encoding="utf-8")
    assert compute_tree_fingerprint(root) != before


def test_la_copie_de_travail_d_une_autre_bibliotheque_compte(tmp_path: Path) -> None:
    """Le projet s'en sert : la casser doit périmer ses essais, et personne d'autre ne la contrôle pour lui."""
    root = tmp_path / "projet"
    root.mkdir()
    (root / "app.py").write_text("import regle\n", encoding="utf-8")
    _git_repo(root)
    _commit(root, "init")
    library = root / "vendor" / "lib"
    library.parent.mkdir()
    _project_with_a_copy(tmp_path / "bibliotheque", library)
    before = compute_tree_fingerprint(root)
    (library / "app.py").write_text("print('cassé')\n", encoding="utf-8")
    assert compute_tree_fingerprint(root) != before


@pytest.mark.parametrize("taken_by", ["copie-d-un-autre-depot", "clone-a-part", "copie-recopiee"])
def test_le_dossier_repris_d_une_copie_effacee_compte(tmp_path: Path, taken_by: str) -> None:
    """Effacée à la main, la copie reste dans la liste de git ; ce qui a pris sa place n'est pas elle."""
    root = tmp_path / "projet"
    library = root / "vendor" / "lib"
    library.parent.mkdir(parents=True)
    _project_with_a_copy(root, library)
    library.rename(tmp_path / "effacee")
    if taken_by == "copie-d-un-autre-depot":
        _project_with_a_copy(tmp_path / "bibliotheque", library)
    elif taken_by == "clone-a-part":
        _project_with_a_copy(tmp_path / "bibliotheque", tmp_path / "ailleurs")
        subprocess.run(
            ["git", "clone", "-q", f"--separate-git-dir={tmp_path / 'lib.git'}", str(tmp_path / "bibliotheque"), str(library)],
            check=True,
        )
    else:
        subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "-b", "autre", str(tmp_path / "autre")], check=True)
        shutil.copytree(tmp_path / "autre", library)
    before = compute_tree_fingerprint(root)
    (library / "app.py").write_text("print('cassé')\n", encoding="utf-8")
    assert compute_tree_fingerprint(root) != before


def test_lancee_depuis_le_crochet_git_d_une_bibliotheque_l_empreinte_reste_celle_du_projet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un crochet git exporte ``GIT_DIR`` : l'autre dépôt répondait à la place du projet, et cachait sa propre copie."""
    root = tmp_path / "projet"
    root.mkdir()
    (root / "app.py").write_text("import regle\n", encoding="utf-8")
    _git_repo(root)
    _commit(root, "init")
    library = root / "vendor" / "lib"
    library.parent.mkdir()
    _project_with_a_copy(tmp_path / "bibliotheque", library)
    expected = compute_tree_fingerprint(root)
    monkeypatch.setenv("GIT_DIR", (library / ".git").read_text(encoding="utf-8").removeprefix("gitdir: ").strip())
    assert compute_tree_fingerprint(root) == expected
    (library / "app.py").write_text("print('cassé')\n", encoding="utf-8")
    assert compute_tree_fingerprint(root) != expected


def test_un_lien_vers_une_copie_de_travail_compte(tmp_path: Path) -> None:
    root = tmp_path / "projet"
    _project_with_a_copy(root, tmp_path / "copie")
    try:
        (root / "lib").symlink_to(tmp_path / "copie", target_is_directory=True)
    except OSError:
        pytest.skip("ce poste interdit de créer un lien")
    before = compute_tree_fingerprint(root)
    (tmp_path / "copie" / "app.py").write_text("print('cassé')\n", encoding="utf-8")
    assert compute_tree_fingerprint(root) != before


def test_si_git_ne_dit_pas_ou_il_range_ses_copies_tout_compte(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mieux vaut relire trop que passer à côté."""
    copy = tmp_path / ".claude" / "worktrees" / "a"
    _project_with_a_copy(tmp_path, copy)
    run = tf._run_git
    monkeypatch.setattr(tf, "_run_git", lambda root, *args: None if "--git-common-dir" in args else run(root, *args))
    before = compute_tree_fingerprint(tmp_path)
    (copy / "app.py").write_text("print('un autre agent')\n", encoding="utf-8")
    assert compute_tree_fingerprint(tmp_path) != before


@pytest.mark.parametrize("name", _CACHES)
@pytest.mark.parametrize("content_only", [False, True])
@pytest.mark.parametrize("why", ["sous-dossier", "git-refuse", "sans-commit"])
def test_dans_un_depot_un_nom_de_cache_compte_meme_sans_l_aide_de_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str, content_only: bool, name: str
) -> None:
    """Le projet est dans un dépôt, mais l'empreinte se calcule sans git : un fichier suivi peut porter l'un de ces noms."""
    root = tmp_path / "app" if why == "sous-dossier" else tmp_path
    tracked = root / name / "regles.py"
    tracked.parent.mkdir(parents=True)
    tracked.write_text("x = 1\n", encoding="utf-8")
    _git_repo(tmp_path)
    if why != "sans-commit":
        _commit(tmp_path, "init")
    if why == "git-refuse":
        monkeypatch.setattr(tf, "_run_git", lambda *_args: None)
    before = compute_tree_fingerprint(root, content_only=content_only)
    tracked.write_text("x = 2\n", encoding="utf-8")
    assert compute_tree_fingerprint(root, content_only=content_only) != before


def _old_reading(root: Path) -> str:
    """L'empreinte hors git telle qu'elle se calculait : tout lister, puis écarter."""
    lines = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and not any(part in tf._EXCLUDED_DIRS for part in rel.parts) and rel.as_posix() != "journal.log":
            lines.append(f"{rel.as_posix()}\t{hashlib.sha256(path.read_bytes()).hexdigest()}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def test_l_empreinte_hors_git_ne_change_pas_et_n_ouvre_plus_les_dossiers_exclus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Même valeur qu'avant (les relectures déjà faites tiennent), sans parcourir ``node_modules``."""
    # « a-b » se range avant « a/ » en comparant les textes, après en comparant les dossiers : l'ordre compte.
    for rel in ("a/x.py", "a-b/x.py", "a.txt", "B.md", "a/node_modules/p/i.js", "node_modules/p/i.js", "a/.git", "journal.log"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{rel}\n", encoding="utf-8")
    expected = _old_reading(tmp_path)

    opened: list[str] = []
    scandir = os.scandir

    def spy(path: object = ".") -> object:
        opened.append(str(path))
        return scandir(path)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "scandir", spy)
    assert compute_tree_fingerprint(tmp_path, extra_excludes=("journal.log",), content_only=True) == expected
    assert opened, "le parcours passe par os.scandir : sinon la ligne suivante ne prouve rien"
    assert not [path for path in opened if "node_modules" in path]


# ── Dans un affichage : jamais plus que ce qu'une page peut attendre ────────


@pytest.mark.parametrize("git", [False, True], ids=["fs", "git"])
@pytest.mark.parametrize("limit", ["VIEW_MAX_FILES", "VIEW_MAX_BYTES"])
def test_un_affichage_ne_relit_pas_un_gros_dossier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git: bool, limit: str
) -> None:
    for i in range(4):
        (tmp_path / f"f{i}.txt").write_text("0123456789", encoding="utf-8")
    if git:
        _git_repo(tmp_path)
        _commit(tmp_path, "init")
    monkeypatch.setattr(tf, limit, 3)
    read: list[Path] = []
    digest = tf._content_digest
    monkeypatch.setattr(tf, "_content_digest", lambda path: (read.append(path), digest(path))[1])

    with file_memo.view_scope():
        for _ in range(2):
            with pytest.raises(TreeTooLargeForViewError):
                compute_tree_fingerprint(tmp_path, content_only=True)
    assert read == [], "aucun fichier ouvert avant de renoncer"

    # Le contrôle qui décide, lui, relit tout, quelle que soit la taille.
    assert len(compute_tree_fingerprint(tmp_path, content_only=True)) == 64
    assert len(read) == 4


def test_un_affichage_lit_le_dossier_une_fois_et_voit_la_modification_suivante(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    real = compute_tree_fingerprint(tmp_path, content_only=True)
    read: list[Path] = []
    digest = tf._content_digest
    monkeypatch.setattr(tf, "_content_digest", lambda path: (read.append(path), digest(path))[1])

    with file_memo.view_scope():
        assert {compute_tree_fingerprint(tmp_path, content_only=True) for _ in range(5)} == {real}
        assert compute_tree_fingerprint(tmp_path, content_only=True, extra_excludes=("app.py",)) != real
    assert len(read) == 1, "cinq tâches relues, un seul parcours"

    (tmp_path / "app.py").write_text("print('v2')\n", encoding="utf-8")
    with file_memo.view_scope():
        assert compute_tree_fingerprint(tmp_path, content_only=True) != real


# ── Dépôt git : sha256(HEAD + status --porcelain -z + diff HEAD) ───────────


def test_git_fingerprint_is_stable_on_a_clean_tree(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    assert compute_tree_fingerprint(tmp_path) == compute_tree_fingerprint(tmp_path)


def test_git_fingerprint_changes_on_a_tracked_file_edit(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\nprint('v2')\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before != after


def test_git_fingerprint_changes_on_a_new_untracked_file(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    (tmp_path / "new_file.py").write_text("print('new')\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before != after


def test_git_fingerprint_ignores_grimoire_output(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    output_dir = tmp_path / "_grimoire-output" / "evidence" / "bootstrap"
    output_dir.mkdir(parents=True)
    (output_dir / "test-run.json").write_text("{}\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


def test_git_fingerprint_falls_back_without_a_commit(tmp_path: Path) -> None:
    """``git rev-parse HEAD`` échoue sans commit : repli sur l'empreinte filesystem, jamais une exception."""
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    fingerprint = compute_tree_fingerprint(tmp_path)
    assert fingerprint


# ── Revue de la PR #585 : caches non déterministes, fichier non suivi retouché ──


def test_git_fingerprint_ignores_pytest_cache(tmp_path: Path) -> None:
    """Point 1 : un cache non suivi qu'une commande de test régénère ne doit jamais périmer un run."""
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    cache_dir = tmp_path / ".pytest_cache" / "v" / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "lastfailed").write_text("{}\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


def test_git_fingerprint_ignores_pytest_cache_nested_under_a_tracked_dir(tmp_path: Path) -> None:
    """Même garde quand le cache apparaît sous un dossier déjà suivi (git l'énumère alors lui-même)."""
    _git_repo(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    before = compute_tree_fingerprint(tmp_path)
    cache_dir = tmp_path / "src" / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "mod.pyc").write_bytes(b"bytecode")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


def test_fs_fallback_ignores_pytest_cache(tmp_path: Path) -> None:
    """Même garde hors dépôt git (repli filesystem)."""
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    cache_dir = tmp_path / ".pytest_cache"
    cache_dir.mkdir()
    (cache_dir / "lastfailed").write_text("{}\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before == after


def test_git_fingerprint_changes_when_an_untracked_file_is_edited(tmp_path: Path) -> None:
    """Point 2 : un fichier non suivi n'est représenté par git que par son chemin (`?? chemin`).

    Sans le complément (chemin, taille, mtime_ns) par fichier non suivi, le
    retoucher après le run ne changeait jamais l'empreinte — le cas courant
    d'un agent qui crée un fichier puis le retouche.
    """
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    (tmp_path / "new_file.py").write_text("print('new')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    # Taille différente, jamais seulement le contenu : indépendant de la
    # résolution de la mtime du système de fichiers qui exécute ce test.
    (tmp_path / "new_file.py").write_text("print('new')\nprint('edited')\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before != after


def test_git_fingerprint_changes_when_a_file_under_an_untracked_dir_is_edited(tmp_path: Path) -> None:
    """Même garde quand le fichier non suivi retouché vit sous un dossier lui-même non suivi."""
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    new_dir = tmp_path / "new_dir"
    new_dir.mkdir()
    (new_dir / "generated.py").write_text("print('new')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    (new_dir / "generated.py").write_text("print('new')\nprint('edited')\n", encoding="utf-8")
    after = compute_tree_fingerprint(tmp_path)
    assert before != after


# ── W3-04 : empreinte de contenu (pas de mtime) et identité de toolchain ───


def _push_mtime_into_the_future(path: Path) -> None:
    """Un ``touch`` : même contenu, mtime nettement différente."""
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 60 * 10**9))


def test_fs_fallback_ignores_a_touch(tmp_path: Path) -> None:
    """Un ``touch`` ne change pas l'empreinte : seul le contenu compte (W3-04, acceptation 1)."""
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    _push_mtime_into_the_future(tmp_path / "app.py")
    assert compute_tree_fingerprint(tmp_path) == before


def test_git_fingerprint_ignores_a_touch_of_an_untracked_file(tmp_path: Path) -> None:
    """Même garde pour un fichier non suivi, dont l'empreinte portait la mtime."""
    _git_repo(tmp_path)
    (tmp_path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _commit(tmp_path, "init")
    (tmp_path / "new_file.py").write_text("print('new')\n", encoding="utf-8")
    before = compute_tree_fingerprint(tmp_path)
    _push_mtime_into_the_future(tmp_path / "new_file.py")
    assert compute_tree_fingerprint(tmp_path) == before


def _fake_test_runner(bin_dir: Path) -> None:
    """Un exécutable ``pytest`` factice : suffit à ce que ``shutil.which`` le résolve."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    executable = bin_dir / "pytest"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)


def _pytest_project(root: Path) -> None:
    """Un projet que ``resolve_need("test-runner")`` détecte comme ``pytest -q``."""
    (root / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    (root / "app.py").write_text("print('v1')\n", encoding="utf-8")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "Windows : fabrique un exécutable factice (script shell sans extension .exe/.cmd, bit x) que Windows ne lance pas par son nom"
    ),
)
def test_another_toolchain_changes_the_fingerprint(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un binaire de test résolu ailleurs sur le PATH invalide le run (W3-04, acceptation 2)."""
    _pytest_project(tmp_path)
    toolchain_a = tmp_path_factory.mktemp("toolchain-a")
    toolchain_b = tmp_path_factory.mktemp("toolchain-b")
    _fake_test_runner(toolchain_a)
    _fake_test_runner(toolchain_b)
    monkeypatch.setenv("PATH", str(toolchain_a))
    before = compute_tree_fingerprint(tmp_path)
    monkeypatch.setenv("PATH", str(toolchain_b))
    assert compute_tree_fingerprint(tmp_path) != before


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "Windows : fabrique un exécutable factice (script shell sans extension .exe/.cmd, bit x) que Windows ne lance pas par son nom"
    ),
)
def test_a_missing_test_runner_changes_the_fingerprint(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le même arbre sans binaire de test sur le PATH n'est pas la toolchain qui a produit le run."""
    _pytest_project(tmp_path)
    toolchain = tmp_path_factory.mktemp("toolchain")
    empty = tmp_path_factory.mktemp("empty-path")
    _fake_test_runner(toolchain)
    monkeypatch.setenv("PATH", str(toolchain))
    present = compute_tree_fingerprint(tmp_path)
    monkeypatch.setenv("PATH", str(empty))
    assert compute_tree_fingerprint(tmp_path) != present
