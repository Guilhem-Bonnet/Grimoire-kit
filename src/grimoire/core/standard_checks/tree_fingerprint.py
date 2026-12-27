"""Empreinte de l'arbre de travail — détecte un run de test périmé (issue #582 lot B, suite).

Un run enregistré par ``record_acceptance_test_run`` (:mod:`grimoire.core.
standard_checks.acceptance_test_run`) n'a de valeur que s'il correspond
encore au code présent : sans cette empreinte, un agent peut lancer
``gate run-tests`` tôt puis modifier le code sans jamais relancer les tests,
et le gate reste vert sur du code jamais exercé — exactement le trou que ce
lot doit fermer (revue de la PR #585). Ce module calcule l'empreinte, une
seule fois, pour l'écrivain (au moment du run) et le lecteur (à la
vérification) — jamais deux implémentations qui pourraient diverger.

Dans un dépôt git : sha256 de ``git rev-parse HEAD`` + ``git status
--porcelain=v1 -z`` + ``git diff HEAD`` + ``(chemin, sha256 du contenu)`` de
chaque fichier derrière une entrée non suivie (``??``) du status — un fichier
non suivi n'est représenté par git que par son chemin ; sans ce complément,
retoucher son contenu après le run ne changerait jamais l'empreinte, alors
que c'est le cas courant d'un agent qui crée un fichier puis le retouche
(revue de la PR #585, point 2). Hors dépôt git (ou si git échoue) : sha256
de la liste triée ``(chemin, sha256 du contenu)`` de tout fichier sous la
racine.

Le contenu, jamais la ``mtime`` : un ``touch`` (ou une copie qui réécrit les
dates) ne doit pas périmer un run dont le code n'a pas bougé. Les deux modes
mêlent aussi l'identité de la toolchain qui exécute la commande de test
(:func:`_toolchain_identity`) : un même arbre testé avec un autre interpréteur
ou un autre binaire ne réutilise pas le run.

``_grimoire-output/`` et les caches d'outillage non déterministes
(``.pytest_cache``, ``__pycache__``, ``.ruff_cache``, ``.mypy_cache``,
``.hypothesis``, ``.coverage``) sont exclus des deux modes — le premier
parce que le mécanisme mesuré y écrit lui-même (auto-invalidation), les
seconds parce qu'une commande de test les régénère à chaque run, avec un
contenu qui change sans que le code change (revue de la PR #585, point 1) :
sur un projet sans ``.gitignore`` adapté, les compter aurait périmé le run
dès son propre enregistrement.

Un affichage n'attend pas un gros dossier : dans un
:func:`~grimoire.core.file_memo.view_scope`, l'empreinte n'est calculée qu'une
fois, et au-delà de :data:`VIEW_MAX_FILES` ou :data:`VIEW_MAX_BYTES` elle
renonce (:class:`TreeTooLargeForViewError`) avant d'ouvrir un fichier. Tout
ce qui décide (enregistrer un run, fermer une tâche) relit toujours tout.
"""

from __future__ import annotations

import functools
import hashlib
import os
import shlex
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path

from grimoire.core import file_memo
from grimoire.core.regular_file import open_regular
from grimoire.core.safe_git import git_env

__all__ = ["VIEW_MAX_BYTES", "VIEW_MAX_FILES", "TreeTooLargeForViewError", "compute_tree_fingerprint", "same_tree"]

#: Dossiers jamais comptés dans l'empreinte, quel que soit le mode de calcul —
#: `_grimoire-output` parce que le mécanisme lui-même y écrit (auto-
#: invalidation) ; les caches d'outillage parce qu'une commande de test les
#: régénère à chaque run sans que le code change (revue de la PR #585, point
#: 1) ; les autres parce qu'ils ne sont pas des sources (dépendances
#: installées, artefacts de build, métadonnées VCS).
_EXCLUDED_DIRS = frozenset({
    "_grimoire-output",
    "_grimoire-runtime-output",
    ".venv",
    "node_modules",
    "target",
    ".git",
    ".pytest_cache",
    "__pycache__",
    ".ruff_cache",
    ".mypy_cache",
    ".hypothesis",
    ".coverage",
})

#: Hors de tout dépôt git, rien ne dit au kit ce qui n'est pas le projet : ces dossiers en plus, que leur outil
#: télécharge ou reconstruit (sur un vrai projet Terraform, 16 Go d'extensions relus à chaque contrôle). Dans un dépôt,
#: c'est ``.gitignore`` qui le dit, et un fichier suivi sous l'un de ces noms compte toujours — y compris quand
#: l'empreinte se passe de git : projet dans un sous-dossier du dépôt, dépôt que git refuse de lire.
_FS_EXCLUDED_DIRS = _EXCLUDED_DIRS | {".cache", ".gradle", ".next", ".nox", ".terraform", ".terragrunt-cache", ".tox"}

#: Le plus gros dossier qu'une page relit avant de s'ouvrir : quelques dixièmes de seconde. Le dépôt du kit en est loin.
VIEW_MAX_FILES = 10_000
VIEW_MAX_BYTES = 100_000_000
_TOO_LARGE = "dossier trop gros pour être relu à chaque affichage"

#: Magie de pathspec git : chaque nom exclu de la commande elle-même, jamais
#: un filtrage a posteriori de la sortie. La magie ``glob`` est nécessaire —
#: sans elle, ``**`` n'a pas le sens « n'importe quelle profondeur » que ce
#: module lui donne (vérifié empiriquement : ``:(exclude)**/<nom>/**`` seul,
#: sans ``glob``, ne filtre qu'une occurrence à la racine). Les deux formes
#: sont nécessaires ensemble : ``**/<nom>/**`` filtre un dossier (l'entrée
#: elle-même, neuve et non suivie, ou son contenu énuméré individuellement
#: sous un répertoire déjà suivi) mais jamais un fichier plat du même nom
#: (``.coverage``) ; ``**/<nom>`` (sans le ``/**`` final) filtre ce fichier
#: plat mais jamais le contenu d'un dossier.
_EXCLUDE_PATHSPECS: tuple[str, ...] = tuple(
    spec
    for name in _EXCLUDED_DIRS
    for spec in (f":(exclude,glob)**/{name}", f":(exclude,glob)**/{name}/**")
)

#: Court : une empreinte doit être quasi instantanée, jamais un budget de
#: temps notable dans un `gate check` par ailleurs volontairement sûr.
_GIT_TIMEOUT_S = 15.0

#: Un fichier par lequel git désigne un dossier ne tient qu'un chemin.
_POINTER_MAX_BYTES = 8192


class TreeTooLargeForViewError(Exception):
    """Dans un affichage seulement : relire ce dossier ferait attendre la page. L'appelant dit qu'il n'a pas comparé."""


def _is_git_repo(root: Path) -> bool:
    return (root / ".git").exists()


def _run_git(root: Path, *args: str) -> str | None:
    """Une commande git, sortie texte UTF-8 ; ``None`` sur tout échec — jamais une exception.

    C'est le dépôt de *root* qui répond : lancé depuis le crochet git d'un autre dépôt, ``GIT_DIR`` désignerait celui-là.
    """
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            check=False,
            env=git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):  # silent-ok — git indisponible : None, repli filesystem
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def _untracked_paths(status: str) -> list[str]:
    """Les chemins des entrées ``??`` d'un ``git status --porcelain=v1 -z``."""
    return [entry[3:] for entry in status.split("\0") if entry.startswith("?? ")]


def _content_digest(path: Path) -> str | None:
    """sha256 du contenu de *path* ; ``None`` si le fichier a disparu ou n'est pas lisible.

    Le contenu, jamais la ``mtime`` : un ``touch`` ne doit pas périmer un run.
    """
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 16), b""):
                digest.update(chunk)
    except OSError:  # silent-ok — fichier disparu ou illisible entre listage et lecture : hors empreinte
        return None
    return digest.hexdigest()


def _excluded(rel_posix: str, parts: tuple[str, ...], extra: Sequence[str], names: frozenset[str] = _EXCLUDED_DIRS) -> bool:
    """*rel_posix* est-il hors empreinte : sous un dossier exclu par nom, ou sous un chemin de *extra* ?"""
    if any(part in names for part in parts):
        return True
    return any(rel_posix == prefix or rel_posix.startswith(f"{prefix}/") for prefix in extra)


def _extra_pathspecs(extra: Sequence[str]) -> tuple[str, ...]:
    """Les exclusions d'un appelant, chemins relatifs à la racine : le chemin lui-même et tout ce qu'il contient."""
    return tuple(spec for prefix in extra for spec in (f":(exclude,glob){prefix}", f":(exclude,glob){prefix}/**"))


def _in_git_repo(root: Path) -> bool:
    """*root* est-il dans un dépôt git, lisible ou non : le sien, ou celui d'un dossier au-dessus ?"""
    real = Path(os.path.realpath(root))
    return any((folder / ".git").exists() for folder in (real, *real.parents))


def _pointed(pointer: Path, prefix: str = "") -> Path | None:
    """Le chemin écrit dans un fichier par lequel git désigne un dossier ; ``None`` si ce n'en est pas un."""
    try:
        with open_regular(pointer) as handle:
            text = os.fsdecode(handle.read(_POINTER_MAX_BYTES))
        if not text.startswith(prefix):
            return None
        return Path(os.path.realpath(pointer.parent / text.removeprefix(prefix).rstrip("\r\n")))
    except (OSError, ValueError):  # silent-ok — illisible : le dossier n'est pas une copie connue, donc il compte
        return None


def _worktree_records(root: Path) -> Path | None:
    """Le dossier où ce dépôt tient une fiche par copie de travail ; ``None`` si git ne répond pas : tout compte alors."""
    common = _run_git(root, "rev-parse", "--git-common-dir")
    return Path(os.path.realpath(root / common.rstrip("\r\n") / "worktrees")) if common else None


def _is_own_worktree(folder: Path, records: Path | None) -> bool:
    """*folder* est-il une copie de travail de CE dépôt : son ``.git`` et sa fiche se désignent-ils l'un l'autre ?

    L'un sans l'autre ne prouve rien. Un fichier ``.git`` peut mener à un autre dépôt — une bibliothèque du projet —, ou
    avoir été recopié ; et le dépôt garde la fiche d'une copie effacée à la main, dont le dossier a pu être repris.
    """
    record = _pointed(folder / ".git", "gitdir: ") if records else None
    return record is not None and record.parent == records and _pointed(record / "gitdir") == folder / ".git"


def _walk(
    root: Path,
    start: Path,
    extra: Sequence[str],
    names: frozenset[str] = _EXCLUDED_DIRS,
    records: Callable[[], Path | None] = lambda: None,
) -> Iterator[Path]:
    """Les fichiers sous *start*, hors exclusions. Un dossier exclu n'est jamais ouvert : il pèse souvent plus que le reste.

    *records* : où le dépôt tient la fiche de ses copies de travail, demandé à git au premier dossier qui en a l'air. Ces
    copies sont sautées : c'est là que Claude Code range celles de ses agents (``.claude/worktrees/``). Les compter
    relisait autant de fois le projet, et le travail d'un autre agent périmait les tests de celui-ci. Seule la racine est
    mise au clair : un lien vers une copie n'est pas la copie, et compte.
    """
    real_root = Path(os.path.realpath(root))
    for base, dirs, files in os.walk(start):
        here = Path(base)
        parent = here.relative_to(root).as_posix()
        if ".git" in files and _is_own_worktree(real_root / parent, records()):
            dirs.clear()
            continue
        prefix = "" if parent == "." else f"{parent}/"
        dirs[:] = [name for name in dirs if not _excluded(prefix + name, (name,), extra, names)]
        yield from (here / name for name in files if not _excluded(prefix + name, (name,), extra, names))


def _regular_size(path: Path) -> int | None:
    """La taille d'un fichier ordinaire, lien suivi ; ``None`` pour tout le reste, ou s'il vient de disparaître."""
    try:
        info = path.stat()
    except OSError:  # silent-ok — disparu, illisible ou lien cassé : hors empreinte
        return None
    return info.st_size if stat.S_ISREG(info.st_mode) else None


def _readable(files: Iterable[Path]) -> list[Path]:
    """Les fichiers ordinaires de *files* ; dans un affichage, renonce dès que les relire ferait attendre la page."""
    limited = file_memo.in_view()
    kept: list[Path] = []
    weight = 0
    for path in files:
        size = _regular_size(path)
        if size is None:
            continue
        kept.append(path)
        weight += size
        if limited and (len(kept) > VIEW_MAX_FILES or weight > VIEW_MAX_BYTES):
            raise TreeTooLargeForViewError(_TOO_LARGE)
    return kept


def _digest_lines(root: Path, files: Iterable[Path]) -> list[str]:
    """``(chemin, sha256 du contenu)`` de chaque fichier, dans l'ordre de *files*."""
    digests = ((path, _content_digest(path)) for path in files)
    return [f"{path.relative_to(root).as_posix()}\t{digest}" for path, digest in digests if digest is not None]


def _content_entries(
    root: Path, rel_path: str, extra: Sequence[str] = (), records: Callable[[], Path | None] = lambda: None
) -> list[str]:
    """``(chemin, sha256 du contenu)`` pour *rel_path* — un fichier, ou récursivement un dossier.

    Les caches d'outillage restent exclus même s'ils apparaissent à
    l'intérieur d'un dossier par ailleurs neuf et non suivi (ex. un dossier
    de sortie de test qui contiendrait aussi un ``__pycache__``) — même
    filtre que le mode filesystem, pour ne jamais diverger.
    """
    target = root / rel_path
    if target.is_dir():
        return _digest_lines(root, sorted(_readable(_walk(root, target, extra, records=records))))
    rel = target.relative_to(root)
    return [] if _excluded(rel.as_posix(), rel.parts, extra) else _digest_lines(root, _readable([target]))


def _toolchain_identity(root: Path) -> str:
    """Ce qui exécute la commande de test : la commande, et le binaire résolu sur le ``PATH`` courant.

    Un ``PATH`` qui change (autre toolchain installée, binaire absent) change
    l'identité, donc l'empreinte : un run vert obtenu avec un autre
    interpréteur ou sans le binaire ne vaut pas pour la toolchain présente.
    Ce n'est pas une version du binaire (lancer ``--version`` coûterait un
    sous-processus à chaque gate) : une mise à jour en place du même binaire
    n'est pas détectée — limite écrite dans le rapport.
    """
    from grimoire.core.execution_needs import resolve_need

    need = resolve_need("test-runner", root)
    if not need.resolved or need.command is None:
        return "test-runner:unresolved"
    try:
        tokens = shlex.split(need.command)
    except ValueError:  # silent-ok — commande non découpable : son texte seul fait l'identité
        tokens = []
    executable = shutil.which(tokens[0]) if tokens else None
    return f"test-runner:{need.command}\n{executable or 'absent'}"


def _git_fingerprint(root: Path, extra: Sequence[str] = (), *, include_toolchain: bool = True) -> str | None:
    head = _run_git(root, "rev-parse", "HEAD")
    if head is None:
        return None
    specs = (*_EXCLUDE_PATHSPECS, *_extra_pathspecs(extra))
    status = _run_git(root, "status", "--porcelain=v1", "-z", "--", ".", *specs)
    diff = _run_git(root, "diff", "HEAD", "--", ".", *specs)
    if status is None or diff is None:
        return None
    untracked_entries: list[str] = []
    records = functools.cache(functools.partial(_worktree_records, root))
    for rel_path in _untracked_paths(status):
        untracked_entries.extend(_content_entries(root, rel_path, extra, records))
    digest = hashlib.sha256()
    digest.update(head.encode("utf-8"))
    digest.update(status.encode("utf-8"))
    digest.update(diff.encode("utf-8"))
    digest.update("\n".join(sorted(untracked_entries)).encode("utf-8"))
    if include_toolchain:
        digest.update(_toolchain_identity(root).encode("utf-8"))
    return digest.hexdigest()


def _git_content_fingerprint(root: Path, extra: Sequence[str] = ()) -> str | None:
    """Empreinte de contenu seul d'un dépôt git : ``(chemin, sha256 du contenu)`` des fichiers présents.

    Les fichiers suivis et les non suivis non ignorés (``git ls-files --cached
    --others --exclude-standard``), jamais ``HEAD``, le status ni le diff : un
    ``git commit`` du même contenu ne change aucun octet de l'arbre, donc pas
    l'empreinte. Même format d'entrées que le mode filesystem, mêmes exclusions.
    Un fichier ignoré par git n'y compte pas (comme dans l'empreinte d'un run de test).
    """
    specs = (*_EXCLUDE_PATHSPECS, *_extra_pathspecs(extra))
    listing = _run_git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".", *specs)
    if listing is None:
        return None
    # Un nom encore dans l'index mais supprimé de l'arbre, un dossier ou un sous-module : `_readable` les écarte.
    names = sorted({name for name in listing.split("\0") if name})
    files = _readable(root / name for name in names if not _excluded(name, Path(name).parts, extra))
    return hashlib.sha256("\n".join(_digest_lines(root, files)).encode("utf-8")).hexdigest()


def _fs_fingerprint(root: Path, extra: Sequence[str] = (), *, include_toolchain: bool = True) -> str:
    names = _EXCLUDED_DIRS if _in_git_repo(root) else _FS_EXCLUDED_DIRS
    entries = _digest_lines(root, sorted(_readable(_walk(root, root, extra, names))))
    fingerprint = hashlib.sha256()
    fingerprint.update("\n".join(entries).encode("utf-8"))
    if include_toolchain:
        fingerprint.update(_toolchain_identity(root).encode("utf-8"))
    return fingerprint.hexdigest()


def _fingerprint(root: Path, extra: Sequence[str], *, include_toolchain: bool, content_only: bool) -> str:
    if _is_git_repo(root):
        fingerprint = (
            _git_content_fingerprint(root, extra)
            if content_only
            else _git_fingerprint(root, extra, include_toolchain=include_toolchain)
        )
        if fingerprint is not None:
            return fingerprint
    return _fs_fingerprint(root, extra, include_toolchain=include_toolchain)


def compute_tree_fingerprint(
    root: Path,
    *,
    extra_excludes: Sequence[str] = (),
    include_toolchain: bool = True,
    content_only: bool = False,
) -> str:
    """L'empreinte de l'arbre de travail, calculée maintenant — jamais gardée d'un appel à l'autre.

    Seule exception, un affichage (:func:`~grimoire.core.file_memo.view_scope`) : une fois pour toutes ses tâches, et
    :class:`TreeTooLargeForViewError` au-delà de ce qu'une page peut attendre.

    *extra_excludes* : chemins relatifs à *root* (POSIX, fichier ou dossier)
    ignorés en plus des exclusions communes, dans les deux modes. Le reçu de
    revue (:mod:`grimoire.missions.review_receipt`, W3-01) y met l'état que le
    kit réécrit lui-même entre le reçu et le gate (journal des tâches, board
    projeté) : sans quoi le premier geste du kit périmerait le reçu. Vide par
    défaut — l'empreinte d'un run de test ne change pas.

    *include_toolchain* : mêle (défaut) l'identité de la toolchain de test
    (:func:`_toolchain_identity`, dont le binaire résolu sur le ``PATH``
    courant). Voulu pour l'empreinte d'un run de test ; faux pour une
    empreinte de contenu seul, comme celle du reçu de revue : relire un code
    ne dépend pas du ``PATH`` du processus qui lance ensuite le gate.

    *content_only* : empreinte de contenu seul, y compris en dépôt git
    (:func:`_git_content_fingerprint`) : ni ``HEAD``, ni status, ni diff, donc
    un ``git commit`` du même contenu ne la change pas. C'est celle du reçu de
    revue (W3-01) : valider ce qui a été relu n'est pas changer le code. Sans
    la toolchain (implique ``include_toolchain=False``). Faux par défaut :
    l'empreinte d'un run de test garde ``HEAD``.

    Git-aware (voir le docstring du module) ; retombe sur le parcours du
    système de fichiers quand *root* n'est pas un dépôt git, ou quand git
    échoue lui-même (dépôt cloné en profondeur 1 sans historique exploitable,
    par exemple) — hors d'un affichage, cette fonction ne lève jamais, un dépôt git cassé ou
    incomplet retombe sur l'empreinte filesystem plutôt que de bloquer
    l'appelant.

    Appelée par ``record_acceptance_test_run`` **après** l'exécution de la
    commande de test (revue de la PR #585, point 1) : l'état de référence
    d'un run est celui qu'il a laissé derrière lui, pas celui d'avant — les
    caches d'outillage qu'une commande de test régénère (voir
    ``_EXCLUDED_DIRS``) sont de toute façon exclus, donc ce choix ne les
    concerne plus, mais il reste le bon modèle pour tout ce qu'une commande
    de test pourrait légitimement écrire sous les sources (fichiers générés
    commités par la suite, par exemple).
    """
    extra = tuple(prefix.strip("/") for prefix in extra_excludes if prefix.strip("/"))
    toolchain = include_toolchain and not content_only
    if not file_memo.in_view():
        return _fingerprint(root, extra, include_toolchain=toolchain, content_only=content_only)

    def once() -> str | None:
        try:
            return _fingerprint(root, extra, include_toolchain=toolchain, content_only=content_only)
        except TreeTooLargeForViewError:  # silent-ok — relevée plus bas, une fois retenue : le dossier n'est listé qu'une fois
            return None

    known = file_memo.view_once(("tree", root, extra, toolchain, content_only), once)
    if known is None:
        raise TreeTooLargeForViewError(_TOO_LARGE)
    return known


def same_tree(root: Path, stored: object) -> bool | None:
    """*stored* est-elle l'empreinte de l'arbre courant ? ``None`` : pas comparé, une page n'attend pas un tel dossier.

    ``None`` n'arrive que dans un affichage ; l'appelant le dit, et ne le prend jamais pour un « oui ».
    """
    if not stored:
        return False
    try:
        return bool(stored == compute_tree_fingerprint(root))
    except TreeTooLargeForViewError:  # silent-ok — « pas comparé » : à l'appelant de le dire
        return None
