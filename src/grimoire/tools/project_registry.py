"""Registre local des projets Grimoire — source de vérité partagée.

Un seul registre par machine (``~/.grimoire/cockpit/registry.json``), lu et
écrit par les deux hôtes locaux : ``grimoire cockpit`` (portefeuille, lecture
seule multi-projets) et ``grimoire serve`` (atelier, écriture sur le projet
courant). Le module ne dépend ni de Typer ni de Rich : il est appelable depuis
un serveur HTTP comme depuis une commande.

Il porte aussi la découverte : ``crawl_projects`` (scan borné d'une racine) et
``browse`` (navigation dossier par dossier pour un sélecteur manuel).
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from grimoire.core.fsio import atomic_write, locked
from grimoire.core.scanner import _is_excluded_dir

logger = logging.getLogger(__name__)

# Marqueurs qui font d'un dossier un projet : un dépôt, ou une trace Grimoire.
GRIMOIRE_MARKERS = (".git", "project-context.yaml", "_grimoire", ".github/copilot-instructions.md")

# Profondeur de scan par défaut — assez pour ``~/Projets/<org>/<repo>``, pas
# assez pour parcourir un home entier.
DEFAULT_SCAN_DEPTH = 4

# Plafond dur : la profondeur vient d'une requête HTTP. Un scan de ``/`` à
# profondeur arbitraire immobiliserait un thread du serveur pendant des minutes
# pour un résultat que personne n'attend.
MAX_SCAN_DEPTH = 8

# Un scan ne doit jamais rendre une liste ingérable ni tourner sans fin.
MAX_SCAN_RESULTS = 500


def allowed_roots(*extra: Path | str | None) -> list[Path]:
    """Racines sous lesquelles la découverte par HTTP a le droit de regarder.

    Le répertoire personnel, plus le dossier parent de chaque projet déjà au
    registre — c'est ainsi qu'un dépôt hors de ``$HOME`` (``/mnt/...``) reste
    atteignable sans ouvrir la machine entière.

    Un chemin venu d'une requête ne doit pas pouvoir désigner n'importe quel
    dossier du système : le garde d'hôte empêche une page tierce d'appeler ces
    routes, mais un contrôle d'accès n'est pas une raison de laisser la surface
    illimitée. Pour ouvrir une racine nouvelle, on passe par la CLI
    (``grimoire cockpit add <chemin>``), qui n'est pas exposée au réseau.
    """
    roots = [Path.home().resolve()]
    # Le projet servi est autorisé par définition : c'est celui qu'on a ouvert.
    # Son dossier parent l'est aussi, sinon on ne pourrait pas découvrir ses
    # voisins — le cas de figure exact d'un premier scan.
    for candidate in extra:
        if not candidate:
            continue
        try:
            resolved = Path(candidate).resolve()
        except OSError:
            continue
        roots.append(resolved)
        if resolved.parent != resolved:
            roots.append(resolved.parent)
    for entry in load_registry():
        raw = str(entry.get("path", "")).strip()
        if not raw:
            continue
        try:
            registered = Path(raw).resolve()
        except OSError:
            continue
        roots.append(registered)
        if registered.parent != registered:
            roots.append(registered.parent)
    return roots


def resolve_within_allowed(raw: str | Path | None, *extra: Path | str | None) -> Path:
    """Chemin demandé, résolu et vérifié comme contenu dans une racine permise.

    Résolution d'abord — ``..`` et liens symboliques compris — puis comparaison
    de préfixe sur les chemins canoniques : l'ordre inverse laisserait passer
    ``~/../../etc``. La comparaison ajoute le séparateur pour que ``/home/uX``
    ne soit pas accepté comme contenu dans ``/home/u``.

    La forme ``realpath`` + ``startswith`` est aussi celle que l'analyse
    statique reconnaît comme assainissement ; l'écrire autrement laissait la
    vérification invisible à l'outil qui l'exige.
    """
    home = str(Path.home())
    requested = str(raw) if raw else home
    # Expansion du tilde par substitution de texte, sans toucher au disque :
    # la première opération de fichier appliquée à une valeur venue d'une
    # requête doit être celle qui l'assainit, pas une commodité d'écriture.
    # Les formes ``~autre-utilisateur`` ne sont donc pas reconnues, et c'est
    # aussi bien : la découverte parle du compte courant.
    if requested == "~" or requested.startswith("~/"):
        requested = home + requested[1:]
    # ``realpath`` plutôt que ``Path.resolve`` : c'est la forme que l'analyse
    # statique reconnaît comme assainissement d'un chemin venu d'une requête.
    resolved = os.path.realpath(requested)
    for root in allowed_roots(*extra):
        root_path = os.path.realpath(str(root))
        # Deux gardes distinctes, pas un ``or`` : l'analyse statique ne
        # reconnaît comme assainissement que le ``startswith`` isolé, dont la
        # branche vraie est la seule à laisser sortir le chemin.
        if resolved.startswith(root_path + os.sep):
            return Path(resolved)
        if resolved == root_path:
            return Path(root_path)
    msg = f"chemin hors des racines autorisées : {resolved}"
    raise PermissionError(msg)


# ── Chemins ──────────────────────────────────────────────────────────────────

def registry_home() -> Path:
    """Racine de l'état local. ``GRIMOIRE_COCKPIT_HOME`` prime (tests, isolation)."""
    env = os.environ.get("GRIMOIRE_COCKPIT_HOME")
    return Path(env).expanduser() if env else Path.home() / ".grimoire" / "cockpit"


def registry_file() -> Path:
    return registry_home() / "registry.json"


def state_file() -> Path:
    """L'état du serveur (processus, port) : écrit à son démarrage, effacé à son arrêt."""
    return registry_home() / "cockpit.json"


def preferences_file() -> Path:
    """Les choix de la personne qui valent pour tous ses projets. À part de :func:`state_file`, qui s'efface."""
    return registry_home() / "preferences.json"


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "project"


# ── Registre ─────────────────────────────────────────────────────────────────

def _read_json(file: Path) -> Any:
    """Le contenu de *file*, ou ``None`` : absent, illisible ou abîmé, il ne fait rien tomber."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_registry() -> list[dict[str, str]]:
    data = _read_json(registry_file())
    return data if isinstance(data, list) else []


def save_registry(projects: list[dict[str, str]]) -> None:
    f = registry_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(projects, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_state() -> dict[str, Any]:
    data = _read_json(state_file())
    return data if isinstance(data, dict) else {}


def write_state(state: dict[str, Any]) -> None:
    f = state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def read_preference(key: str) -> Any:
    """Le choix de la personne rangé sous *key*, ou ``None`` si elle n'a rien choisi."""
    data = _read_json(preferences_file())
    return data.get(key) if isinstance(data, dict) else None


def write_preference(key: str, value: Any) -> None:
    """Range un choix (``None`` l'oublie) sans perdre celui qu'une autre page range au même moment."""
    file = preferences_file()
    with locked(file):
        data = _read_json(file)
        choices = {**(data if isinstance(data, dict) else {}), key: value}
        atomic_write(file, json.dumps({k: v for k, v in choices.items() if v is not None}, indent=2, ensure_ascii=False) + "\n")


def looks_grimoire(p: Path) -> bool:
    """Vrai si le dossier porte au moins un marqueur de projet."""
    return any((p / marker).exists() for marker in GRIMOIRE_MARKERS)


def is_grimoire_managed(p: Path) -> bool:
    """Vrai si le projet est *initialisé* Grimoire (pas seulement un dépôt git)."""
    return (p / "project-context.yaml").exists() or (p / "_grimoire").exists()


def is_scratch_path(path: Path) -> bool:
    """Vrai si ``path`` est un dossier jeté à même la racine temporaire du système.

    Cible précisément la forme ``<tmp>/<nom>`` ou ``<tmp>/tmpXXXXXXXX/<nom>``
    — exactement ce que produit un ``mkdir``/``tempfile.mkdtemp()`` manuel
    (smoke test, session d'un agent), et ce qui a été trouvé au registre réel
    de la machine (#492 : une entrée ``probe`` ; 2026-09-14 : sept entrées
    ``x``/``x-2``…``x-7`` sous ``/tmp/tmpXXXXXXXX/…``). Ce garde coupe
    l'enrôlement *automatique* (``_maybe_register_cockpit``, déclenché par
    ``init``/``up``) pour ces chemins, sans toucher aux actions explicites
    (``cockpit add``/``create``, ``grimoire serve --project-root``).

    Volontairement **peu profond** (un ou deux niveaux sous la racine
    temporaire, pas plus) : le ``tmp_path`` isolé de pytest vit toujours au
    moins trois niveaux sous cette racine
    (``<tmp>/pytest-of-<user>/pytest-<n>/<test>0/…``), donc jamais confondu
    avec un scratch manuel — un test qui enregistre un projet réel sous
    ``tmp_path`` continue de fonctionner sans changement.
    """
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return False
    tmp_root = Path(tempfile.gettempdir()).resolve()
    if resolved == tmp_root:
        return True
    relative = resolved.relative_to(tmp_root) if tmp_root in resolved.parents else None
    return relative is not None and len(relative.parts) <= 2


#: Dossiers du répertoire personnel où une exécution (agent, cache, session)
#: crée des projets qui ne sont pas destinés à durer.
_DISPOSABLE_HOME_DIRS = (".cache", ".claude/jobs")

#: Marqueur d'un arbre de travail git : ``<dépôt>/.git/grimoire/worktrees/<tâche>``.
_WORKTREE_MARKERS = (".git", "grimoire", "worktrees")


def is_disposable_path(path: Path) -> bool:
    """Vrai si ``path`` est un dossier jetable qu'un enrôlement IMPLICITE ignore.

    Trois familles, toutes trouvées dans un registre réel (2026-11-12 : douze
    entrées parasites sur quinze) :

    - la racine temporaire du système, à faible profondeur (``/tmp/tmpXXXX``) ;
    - ``~/.cache`` et ``~/.claude/jobs``, où vivent caches et sessions d'agents ;
    - un arbre de travail git sous ``.git/grimoire/worktrees/``.

    Le garde ne vaut que pour l'enrôlement implicite (``serve``/``start``,
    ``init``, routes de ``forge_server``). ``grimoire cockpit add`` explicite
    reste possible partout : là, la personne a désigné le dossier.
    """
    if is_scratch_path(path):
        return True
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return False
    home = Path.home()
    for rel in _DISPOSABLE_HOME_DIRS:
        root = (home / rel).resolve()
        if resolved == root or root in resolved.parents:
            return True
    parts = resolved.parts
    width = len(_WORKTREE_MARKERS)
    return any(
        tuple(parts[i : i + width]) == _WORKTREE_MARKERS for i in range(len(parts) - width + 1)
    )


def register_project(path: Path, name: str | None = None, *, implicit: bool = False) -> str | None:
    """Enregistre un projet (idempotent).

    Renvoie le slug attribué si l'entrée est neuve, ``None`` si le chemin n'est
    pas un dossier, est déjà au registre, ou — pour un enrôlement ``implicit``
    (``serve``/``start``/``init``/``forge_server``) — s'il s'agit d'un dossier
    jetable au sens de :func:`is_disposable_path`. ``grimoire cockpit add``
    garde le défaut ``implicit=False`` et n'exclut donc rien.
    """
    proot = path.expanduser().resolve()
    if not proot.is_dir():
        return None
    if implicit and is_disposable_path(proot):
        return None
    projects = load_registry()
    if any(p.get("path") == str(proot) for p in projects):
        return None
    disp = name or proot.name
    slug = slugify(disp)
    existing = {p.get("slug") for p in projects}
    base_slug, n = slug, 2
    while slug in existing:
        slug = f"{base_slug}-{n}"
        n += 1
    projects.append({"name": disp, "path": str(proot), "slug": slug})
    save_registry(projects)
    return slug


def slug_for_path(path: Path) -> str | None:
    """Slug du projet enregistré à ce chemin, ou ``None`` s'il est inconnu."""
    target = str(path.expanduser().resolve())
    for p in load_registry():
        if p.get("path") == target:
            return str(p.get("slug", "")) or None
    return None


def registered_root(*, slug: str = "", path: str = "") -> Path | None:
    """Racine d'un projet connu du registre — et du registre seul.

    Une valeur venue d'une requête (``slug`` ou ``path``) ne devient jamais un
    chemin : elle sert de clé de recherche, et c'est le chemin *enregistré*
    qui est rendu. ``None`` si aucune entrée ne correspond ou si le dossier a
    disparu. Un ``path`` n'est comparé qu'en texte, sans toucher au disque.
    """
    wanted_path = path.strip()
    wanted_slug = slug.strip()
    for entry in load_registry():
        by_slug = bool(wanted_slug) and entry.get("slug") == wanted_slug
        by_path = bool(wanted_path) and entry.get("path") == wanted_path
        if by_slug or by_path:
            root = Path(str(entry.get("path", "")))
            return root.resolve() if root.is_dir() else None
    return None


def body_project_refusal(project_root: Path, body: Any) -> str | None:
    """Refus si le ``project`` du corps ne désigne pas ``project_root`` dans le registre.

    Pendant de :func:`grimoire.cli.cockpit_write_target.body_confirms_slug`, côté
    route : le transport compare le corps au slug de l'URL, mais une route ne
    reçoit que la racine déjà résolue. Absent, le champ ne dit rien — les appels
    historiques ne le portent pas. Présent, il doit nommer CETTE racine et rester
    un slug du registre : un slug non enrôlé n'est jamais accepté, et un chemin
    fourni par le client ne résout rien (``registered_root`` ne lit que des slugs).
    """
    wanted = str(body.get("project") or "").strip() if isinstance(body, dict) else ""
    if not wanted:
        return None
    if registered_root(slug=wanted) != project_root.resolve():
        return f"le corps visait le projet {wanted!r}, la cible résolue diffère"
    return None


def refuse_foreign_body(project_root: Path, body: Any) -> None:
    """Lève ``ValueError`` (400) si le ``project`` du corps vise une autre racine.

    Variante levante de :func:`body_project_refusal` : les routes d'écriture du
    workspace traduisent ``ValueError`` en 400, ce qui évite de répéter le test
    dans chaque geste d'autorité (mandat, pilote, fournisseurs) — lot 3.
    """
    refusal = body_project_refusal(project_root, body)
    if refusal is not None:
        raise ValueError(refusal)


def primary_slug() -> str:
    projects = load_registry()
    return str(projects[0].get("slug", "")) if projects else ""


def selected_slug() -> str:
    """Projet courant : choix explicite s'il est encore valide, sinon primaire."""
    chosen = str(read_preference("selected_project") or "")
    if chosen and any(p.get("slug") == chosen for p in load_registry()):
        return chosen
    return primary_slug()


def set_selected_slug(slug: str) -> bool:
    """Persiste le projet courant. ``False`` si le slug n'est pas au registre."""
    if not any(p.get("slug") == slug for p in load_registry()):
        return False
    write_preference("selected_project", slug)
    return True


def forget_selection_if_gone(kept: list[dict[str, str]]) -> None:
    """Oublie la sélection courante si son projet vient d'être retiré du registre.

    Une sélection qui pointe une entrée retirée fait retomber le cockpit sur le
    projet primaire à chaque lecture, sans jamais le dire. Autant l'effacer au
    moment où l'entrée disparaît (``cockpit prune``, retrait depuis le cockpit).
    """
    chosen = read_preference("selected_project")
    if chosen is not None and chosen not in {str(p.get("slug", "")) for p in kept}:
        write_preference("selected_project", None)


def projects_payload(*, selected: str | None = None) -> dict[str, Any]:
    """Registre tel que servi à l'UI — chaque entrée dit si son chemin existe encore."""
    projects = [
        {
            "slug": str(p.get("slug", "")),
            "name": str(p.get("name", "")),
            "path": str(p.get("path", "")),
            "exists": Path(str(p.get("path", ""))).is_dir(),
            "is_grimoire": looks_grimoire(Path(str(p.get("path", "")))),
            "managed": is_grimoire_managed(Path(str(p.get("path", "")))),
        }
        for p in load_registry()
    ]
    return {
        "projects": projects,
        "selected": selected if selected is not None else selected_slug(),
        "primary": primary_slug(),
    }


def classify_registry(
    projects: list[dict[str, str]], *, stale: bool = False
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Sépare le registre en (à garder, à retirer).

    Par défaut, seule l'absence du chemin justifie un retrait : un répertoire
    qui existe encore peut avoir été enrôlé délibérément, et supprimer une
    entrée valide coûte plus cher que d'en garder une douteuse. ``stale``
    élargit aux chemins présents mais sans marqueur Grimoire.
    """
    keep: list[dict[str, str]] = []
    drop: list[dict[str, str]] = []
    for entry in projects:
        raw = str(entry.get("path", "")).strip()
        if not raw:
            drop.append(entry)
            continue
        path = Path(raw)
        if not path.is_dir() or (stale and not looks_grimoire(path)):
            drop.append(entry)
            continue
        keep.append(entry)
    return keep, drop


# ── Découverte ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Candidate:
    """Un projet découvert sous une racine."""

    path: Path
    managed: bool  # initialisé Grimoire vs simple dépôt git


def crawl_projects(root: Path, max_depth: int = DEFAULT_SCAN_DEPTH) -> list[Candidate]:
    """Trouve les projets candidats sous ``root``, borné par ``max_depth``.

    Un candidat est un dossier portant ``.git``, ``project-context.yaml`` ou
    ``_grimoire/``. Un projet détecté est une feuille (jamais parcourue) ; les
    dossiers de dépendances / build sont sautés, les liens symboliques ne sont
    jamais suivis et les dossiers illisibles sont ignorés.
    """
    found: list[Candidate] = []

    def _walk(directory: Path, depth: int) -> None:
        if len(found) >= MAX_SCAN_RESULTS:
            return
        managed = is_grimoire_managed(directory)
        if managed or (directory / ".git").exists():
            found.append(Candidate(path=directory, managed=managed))
            return  # un dépôt = une feuille
        if depth >= max_depth:
            return
        try:
            children = sorted(
                (p for p in directory.iterdir() if not p.is_symlink() and p.is_dir()),
                key=lambda p: p.name,
            )
        except (PermissionError, OSError):
            return
        for child in children:
            if _is_excluded_dir(child.name):
                continue
            _walk(child, depth + 1)

    _walk(root, 0)
    return found


def scan_payload(
    root: str | Path, depth: int = DEFAULT_SCAN_DEPTH, *extra: Path | str | None
) -> dict[str, Any]:
    """Résultat d'un scan, prêt pour l'UI — rien n'est enrôlé ici.

    L'enrôlement reste un acte explicite : le scan propose, l'utilisateur
    dispose. Un scan qui enrôle tout seul finit par remplir le registre de
    dossiers jetables, comme l'a montré la pollution par les campagnes d'évals.
    """
    base = resolve_within_allowed(root, *extra)
    if not base.is_dir():
        msg = f"pas un dossier : {base}"
        raise FileNotFoundError(msg)
    depth = max(1, min(int(depth), MAX_SCAN_DEPTH))
    registered = {p.get("path") for p in load_registry()}
    candidates = crawl_projects(base, depth)
    return {
        "root": str(base),
        "depth": depth,
        "truncated": len(candidates) >= MAX_SCAN_RESULTS,
        "candidates": [
            {
                "path": str(c.path),
                "name": c.path.name,
                "managed": c.managed,
                "registered": str(c.path) in registered,
            }
            for c in candidates
        ],
    }


def browse(path: str | Path | None = None, *extra: Path | str | None) -> dict[str, Any]:
    """Liste les sous-dossiers d'un chemin, pour une navigation manuelle.

    Lecture seule et sans récursion : l'UI descend un niveau à la fois. Les
    liens symboliques ne sont pas suivis et les dossiers cachés sont écartés —
    un sélecteur de projet n'a rien à faire dans ``.git`` ou ``.venv``.
    """
    base = resolve_within_allowed(path, *extra)
    if not base.is_dir():
        msg = f"pas un dossier : {base}"
        raise FileNotFoundError(msg)
    try:
        children = sorted(
            (p for p in base.iterdir() if p.is_dir() and not p.is_symlink()),
            key=lambda p: p.name.lower(),
        )
    except (PermissionError, OSError) as exc:
        msg = f"dossier illisible : {base}"
        raise PermissionError(msg) from exc
    entries = [
        {
            "name": p.name,
            "path": str(p),
            "isProject": looks_grimoire(p),
            "managed": is_grimoire_managed(p),
        }
        for p in children
        if not p.name.startswith(".") and not _is_excluded_dir(p.name)
    ]
    parent = base.parent
    return {
        "path": str(base),
        "parent": str(parent) if parent != base else None,
        "home": str(Path.home()),
        "isProject": looks_grimoire(base),
        "entries": entries,
    }
