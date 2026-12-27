"""Ce que ``grimoire uninstall`` retire d'un projet, ce qu'il réécrit et ce qu'il garde.

Un fichier ne part que s'il porte la preuve qu'il vient du kit et que personne ne l'a touché : empreinte de
``host sync``, rendu identique à celui que ``up`` écrirait, catalogue des fichiers livrés ou empreintes du
standard. Dans le doute, il reste.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from grimoire.core import kit_hashes
from grimoire.core.standard_generation import (
    GITIGNORE_MARKER,
    GITIGNORE_SECTION,
    STANDARD_GENERATION_MANIFEST,
)
from grimoire.core.standard_state import _CACHE_RELPATH
from grimoire.hosts import collect
from grimoire.hosts.emitters import base
from grimoire.hosts.emitters.claude_code import _permission_rules
from grimoire.hosts.emitters.zed import _tasks_removal

__all__ = ["HOST_DIRS", "UninstallPlan", "files_in_reach", "plan_uninstall"]

#: Là où vivent les données de la personne : mémoire, preuves, tâches, contexte. Seul ``--with-data`` les retire.
_DATA_ROOTS = ("_grimoire", "_grimoire-output", "_grimoire-runtime-output", "project-context.yaml")
HOST_DIRS = (
    ".agents", ".claude", ".codex", ".cursor", ".gemini", ".github", ".kimi-code", ".opencode", ".vscode", ".zed",
)
_ROOT_FILES = (
    ".cursorrules", ".gitignore", ".mcp.json", ".project-context.yaml.lock", ".project-context.yaml.xlock", ".rules",
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "docker-compose.memory-target.yml", "docker-compose.memory.yml",
    "opencode.json",
)
#: JSON que le kit partage avec le projet : seules ses entrées partent.
_SHARED_JSON = frozenset({
    ".claude/settings.json", ".codex/hooks.json", ".cursor/hooks.json", ".gemini/settings.json",
    ".kimi-code/mcp.json", ".mcp.json", ".vscode/mcp.json", ".zed/settings.json", "opencode.json",
})
_SERVER_MAPS = frozenset({"mcpServers", "servers", "mcp", "context_servers"})
#: Ce qui reste d'un JSON que le kit a créé seul, une fois ses entrées retirées.
_KIT_LEFTOVERS: tuple[dict[str, Any], ...] = ({}, {"version": 1}, {"$schema": "https://opencode.ai/config.json"})
_CODEX_SERVER = re.compile(
    r'\n*# Serveur MCP ajouté par `grimoire host sync`[^\n]*\n\[mcp_servers\.grimoire\]\n'
    r'command = "[^"\n]*grimoire-mcp(?:\.exe)?"\n(?=\n|\[|\Z)'
)
#: La commande entière d'un hook du kit. Une sous-chaîne prendrait pour siens les scripts de la personne
#: dont le nom cite ``grimoire-hook``.
_KIT_HOOK = re.compile(
    r'(?:& )?(?:"\$\(git rev-parse --show-toplevel\)"/(?:\S*/)?|"[^"]*[/\\]|\S*[/\\])?'
    r'(?:(?:grimoire-hook(?:\.exe)?"?|grimoire host hook)'
    r" --host [a-z-]+ --event [A-Za-z]+(?: --decision [A-Za-z0-9_.-]+)?"
    r"|grimoire standard activation-context[^;&|]*)"
)
_COPILOT_FILE = ".github/copilot-instructions.md"


@dataclass
class UninstallPlan:
    root: Path
    remove: list[str] = field(default_factory=list)
    edit: dict[str, str] = field(default_factory=dict)
    """Fichiers partagés : chemin relatif -> texte une fois la part de Grimoire retirée."""
    keep: dict[str, str] = field(default_factory=dict)
    """Fichiers gardés qu'il faut nommer : chemin relatif -> pourquoi."""
    linked: dict[str, str] = field(default_factory=dict)
    """Part du kit atteinte par un lien, jamais suivi pour écrire : chemin relatif -> cible."""
    data: list[str] = field(default_factory=list)
    """Ce que la personne a écrit ou fait écrire. Gardé, sauf ``--with-data`` : alors aussi dans ``remove``."""
    staying: list[str] = field(default_factory=list, compare=False)
    """Tout ce qui reste dans les dossiers où le kit écrit, y compris ce qui n'a rien à voir avec lui."""
    with_data: bool = False
    directories: list[Path] = field(default_factory=list)
    """Dossiers que le kit crée même sans rien y mettre : retirés s'ils sont vides."""

    @property
    def empty(self) -> bool:
        return not self.remove and not self.edit


def files_in_reach(root: Path) -> Iterator[str]:
    """Les fichiers des dossiers où le kit écrit ; un lien est rendu tel quel, jamais suivi."""
    for name in _ROOT_FILES:
        if os.path.lexists(root / name):
            yield name
    for top in (*HOST_DIRS, *_DATA_ROOTS):
        start = root / top
        if start.is_symlink() or start.is_file():
            yield top
            continue
        for current, dirs, files in os.walk(start):
            here = Path(current)
            links = [d for d in dirs if (here / d).is_symlink()]
            # ``.claude/worktrees`` : d'autres copies de travail, pas ce projet.
            dirs[:] = [d for d in dirs if d not in links and d not in ("worktrees", "node_modules")]
            for name in (*files, *links):
                yield (here / name).relative_to(root).as_posix()


def _kit_writes(root: Path) -> tuple[dict[str, bytes], list[Path]]:
    """Ce que ``up`` écrirait aujourd'hui (fichiers sans empreinte) et les dossiers qu'il crée."""
    from grimoire.cli.cmd_up import kit_refresh_plan
    from grimoire.core.scaffold import _render_placeholders

    expected: dict[str, bytes] = {}
    directories: list[Path] = []
    try:
        plan = kit_refresh_plan(root)
        directories = list(plan.directories)
        for copy in plan.copies:
            sources = copy.src.rglob("*") if copy.src.is_dir() else [copy.src]
            for src in (s for s in sources if s.is_file()):
                dst = copy.dst / src.relative_to(copy.src) if copy.src.is_dir() else copy.dst
                data = src.read_bytes()
                if copy.render_vars:
                    data = _render_placeholders(data.decode("utf-8"), copy.render_vars).encode("utf-8")
                expected[dst.relative_to(root.resolve()).as_posix()] = data
        for template in plan.templates:
            expected[template.dst.relative_to(root.resolve()).as_posix()] = template.content.encode("utf-8")
    except Exception:  # contexte projet cassé : moins de fichiers reconnus, donc plus de fichiers gardés
        return expected, directories
    return expected, directories


def _kit_server(entry: Any) -> bool:
    """L'entrée MCP telle que le kit la pose : le lanceur seul, sans argument ni variable ajoutés."""
    if not isinstance(entry, dict) or set(entry) - {"type", "command", "args", "env", "enabled"}:
        return False
    command = entry.get("command")
    if isinstance(command, list):
        command = command[0] if len(command) == 1 else None
    if not isinstance(command, str) or entry.get("args") or entry.get("env") or entry.get("enabled") is False:
        return False
    return PurePosixPath(command.replace("\\", "/")).name in ("grimoire-mcp", "grimoire-mcp.exe")


def _kit_entry(item: Any) -> bool:
    """Un hook qui appelle le kit, ou la référence d'instructions d'opencode."""
    if item == ".opencode/grimoire.md":
        return True
    command = item.get("command") if isinstance(item, dict) else None
    return isinstance(command, str) and _KIT_HOOK.fullmatch(command.strip()) is not None


def _without_kit(value: Any, key: str = "") -> Any:
    """*value* sans les entrées du kit ; un conteneur que ce retrait vide disparaît avec elles."""
    if isinstance(value, list):
        kept: list[Any] = []
        for item in value:
            if _kit_entry(item):
                continue
            new = _without_kit(item)
            # Un groupe de hooks dont tous les hooks étaient au kit ne garde que son ``matcher``.
            if isinstance(item, dict) and item.get("hooks") and isinstance(new, dict) and "hooks" not in new:
                continue
            kept.append(new)
        return kept
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for name, child in value.items():
        if key in _SERVER_MAPS and name == "grimoire" and _kit_server(child):
            continue
        new = _without_kit(child, name)
        if new in ({}, []) and new != child:
            continue
        out[name] = new
    return out


def _kit_permissions(root: Path) -> dict[str, list[str]]:
    """Les règles de permission que ``host sync`` ajoute à ``.claude/settings.json``."""
    try:
        return _permission_rules(collect.build_surface(root))
    except Exception:  # surface illisible : les règles restent dans le fichier
        return {}


def _strip_permissions(data: dict[str, Any], rules: dict[str, list[str]]) -> None:
    """Retirer les seules autorisations du kit. ``deny`` et ``ask`` restent : elles ne font que protéger,
    et la personne avait peut-être écrit la même règle avant lui."""
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        return
    current = permissions.get("allow")
    if not isinstance(current, list):
        return
    left = [r for r in current if r not in rules.get("allow", [])]
    if left == current:
        return
    if left:
        permissions["allow"] = left  # en place : l'ordre des clés de la personne ne bouge pas
    else:
        del permissions["allow"]
        if not permissions:
            del data["permissions"]


def _only_kit_guards(data: Any, rules: dict[str, list[str]]) -> bool:
    """Un fichier qui n'a plus que les protections du kit a été créé par lui : il part en entier."""
    if not isinstance(data, dict) or set(data) != {"permissions"}:
        return False
    return all(
        bucket in ("deny", "ask") and set(left) <= set(rules.get(bucket, []))
        for bucket, left in data["permissions"].items()
    )


def _guards(text: str, rules: dict[str, list[str]]) -> list[str]:
    """Les règles ``deny`` et ``ask`` de *text* que le kit pose aussi."""
    try:
        permissions = json.loads(text)["permissions"]
        return [r for bucket in ("deny", "ask") for r in permissions.get(bucket, []) if r in rules.get(bucket, [])]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


def _strip_json(text: str, rules: dict[str, list[str]]) -> str | None:
    """Le JSON sans la part du kit : inchangé s'il n'y en a pas, ``None`` s'il ne reste rien."""
    data = base.load_json_unique(text)
    stripped = _without_kit(data)
    if isinstance(stripped, dict):
        _strip_permissions(stripped, rules)
    if stripped == data:
        return text
    if stripped in _KIT_LEFTOVERS or _only_kit_guards(stripped, rules):
        return None
    # Même mise en forme que la fusion qui l'a écrit.
    return json.dumps(stripped, indent=2, ensure_ascii=False) + "\n"


def _strip_gitignore(text: str) -> str | None:
    lines = text.splitlines(keepends=True)
    ours = {line for line in GITIGNORE_SECTION.splitlines() if line}
    start = next((i for i, line in enumerate(lines) if line.strip() == GITIGNORE_MARKER), None)
    if start is None:
        return text
    end = start
    for index in range(start, len(lines)):
        bare = lines[index].rstrip("\r\n")
        if bare in ours:
            end = index + 1
        elif bare:
            break
    before, after = lines[:start], lines[end:]
    if before and not before[-1].strip() and (not after or not after[0].strip()):
        before = before[:-1]  # la ligne vide que le kit a mise avant sa section
    result = "".join(before + after)
    return result if result.strip() else None


def _strip_block(text: str) -> str | None:
    """Le fichier sans le bloc géré ; inchangé si le bloc a été modifié."""
    found = base._BLOCK.search(text)
    if found is None or base._block_body_digest(found.group(2)) != found.group(1):
        return text
    before, after = text[: found.start()], text[found.end() :]
    if not after.strip() and before.strip():
        before = before.rstrip("\r\n") + ("\r\n" if "\r\n" in text else "\n")
    result = before + after
    return result if result.strip() else None


def _shared(rel: str, text: str, rules: dict[str, list[str]]) -> str | None:
    """Le texte d'un fichier partagé sans Grimoire (``None`` : plus rien à garder)."""
    if rel == ".gitignore":
        return _strip_gitignore(text)
    if rel == ".codex/config.toml":
        result = _CODEX_SERVER.sub("", text)
        if result == text:
            return text
        return result.rstrip("\n") + "\n" if result.strip() else None
    if rel == ".zed/tasks.json":
        result = _tasks_removal().merge(text)
        return None if json.loads(result) == [] else result  # liste vide : il ne reste rien à garder
    return _strip_json(text, rules if rel == ".claude/settings.json" else {})


def _is_shared(rel: str) -> bool:
    if rel.startswith(".github/hooks/") and rel.endswith(".json"):
        return True
    return rel in _SHARED_JSON or rel in (".gitignore", ".codex/config.toml", ".zed/tasks.json")


def _linked(root: Path, rules: dict[str, list[str]]) -> dict[str, str]:
    """Les fichiers partagés atteints par un lien et qui portent une part du kit."""
    hooks = (f".github/hooks/{p.name}" for p in (root / ".github/hooks").glob("*.json"))
    found: dict[str, str] = {}
    for rel in sorted({*_SHARED_JSON, ".codex/config.toml", ".zed/tasks.json", *_ROOT_FILES, *hooks}):
        path = root / rel
        target = path.resolve()
        if target == path or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if base.MANAGED_MARKER in text or base._BLOCK.search(text):
                part = True
            else:
                part = _is_shared(rel) and _shared(rel, text, rules) != text
        except (OSError, ValueError):
            part = False
        if part:
            found[rel] = str(target)
    return found


def _git_hooks(root: Path) -> list[str]:
    """Les hooks Git posés par ``grimoire hooks install`` : on les nomme, on n'y touche pas."""
    from grimoire.cli.cmd_hooks import _HOOK_MAP, _is_grimoire_hook

    hooks = root / ".git" / "hooks"
    return [name for name in _HOOK_MAP if (hooks / name).is_file() and _is_grimoire_hook(hooks / name)]


#: La seule date que l'installation écrit dans un fichier de la personne (``failure-museum.md``).
_INSTALL_DATE = re.compile(r"^(\*Initialisé le : )[0-9-]{10}".encode(), re.MULTILINE)


def _comparable(rel: str, data: bytes) -> bytes:
    """*data* sans ce que l'installation y a mis de changeant : la date du jour ; et dans les instructions Copilot, qui
    n'avaient pas d'empreinte avant la 3.138, le numéro de version et un agent cité deux fois."""
    data = _INSTALL_DATE.sub(rb"\1", data.replace(b"\r\n", b"\n"))
    if rel != _COPILOT_FILE:
        return data
    data = base._SEED_STAMP.sub("", data.decode("utf-8", errors="surrogateescape")).encode("utf-8", errors="surrogateescape")
    data = re.sub(rb"(Grimoire Kit v)[0-9][\w.+-]*", rb"\1", data)
    return re.sub(rb"^(\|.*\n)\1+", rb"\1", data, flags=re.MULTILINE)


def _is_data(rel: str) -> bool:
    if rel.startswith(("_grimoire/kit/", "_grimoire/hosts/")):
        return False
    return any(rel == top or rel.startswith(f"{top}/") for top in _DATA_ROOTS)


def _is_leftover(rel: str) -> bool:
    """Un verrou ou un cache, que le kit refait à chaque usage."""
    if rel == _CACHE_RELPATH.as_posix():
        return True
    name = PurePosixPath(rel).name
    is_lock = name.startswith(".") and name.endswith((".lock", ".xlock"))
    return is_lock and (_is_data(rel) or rel.startswith(".project-context.yaml."))


def plan_uninstall(root: Path, *, with_data: bool = False) -> UninstallPlan:
    """Lire le projet et décider, fichier par fichier ; n'écrit rien."""
    root = root.resolve()
    plan = UninstallPlan(root, with_data=with_data)
    enrolled = (root / "project-context.yaml").is_file()
    expected, plan.directories = _kit_writes(root) if enrolled else ({}, [])
    try:
        generated = json.loads((root / STANDARD_GENERATION_MANIFEST).read_text(encoding="utf-8"))["artifacts"]
    except (OSError, ValueError, KeyError, TypeError):
        generated = {}
    try:
        from grimoire.core.config import GrimoireConfig

        preserved = set(GrimoireConfig.from_yaml(root / "project-context.yaml").hosts.preserve)
    except Exception:  # pas de contexte lisible : rien n'est déclaré
        preserved = set()

    rules = _kit_permissions(root) if enrolled else {}
    plan.linked = _linked(root, rules)
    git_hooks = _git_hooks(root)
    if git_hooks:
        plan.keep[".git/hooks"] = f"hooks Git de Grimoire ({', '.join(git_hooks)}) : à supprimer à la main"
    try:
        if "_grimoire/kit/hooks/" in (root / ".pre-commit-config.yaml").read_text(encoding="utf-8"):
            plan.keep[".pre-commit-config.yaml"] = "appelle des scripts du kit : à retirer à la main"
    except (OSError, ValueError):
        pass
    kit_found = False
    seen = sorted(set(files_in_reach(root)))
    for rel in seen:
        path = root / rel
        ours = rel.startswith("_grimoire/kit/") or rel in expected
        if path.is_symlink() or not path.is_file():
            if ours or rel in (*_ROOT_FILES, *HOST_DIRS, *_DATA_ROOTS):
                plan.keep[rel] = "lien symbolique, non suivi"
            continue
        if _is_leftover(rel):
            plan.remove.append(rel)
            continue
        if rel in preserved:
            plan.keep[rel] = "déclaré à toi (hosts.preserve)"
            continue
        try:
            content = path.read_bytes()
        except OSError:
            plan.keep[rel] = "illisible"
            continue
        text = content.decode("utf-8", errors="replace")
        as_delivered = rel in expected and _comparable(rel, content) == _comparable(rel, expected[rel])
        # Les données d'abord : une note de mémoire qui cite un marqueur du kit reste une donnée.
        if rel.startswith("_grimoire/kit/hooks/") and (git_hooks or ".pre-commit-config.yaml" in plan.keep):
            plan.keep[rel] = "tes hooks Git l'appellent"  # le retirer bloquerait tes commits
        elif rel == STANDARD_GENERATION_MANIFEST.as_posix():
            plan.remove.append(rel)
        elif _is_data(rel):
            untouched = rel.startswith("_grimoire/standard/") and generated.get(rel) == kit_hashes.digest_of(path)
            blank_form = bool(text.strip()) and kit_hashes.shipped_by_kit(path)  # un modèle de preuve jamais rempli
            # Les réglages ne prouvent rien : ``up`` les rend depuis ce même fichier, ils s'y ressemblent toujours.
            settings = rel == "project-context.yaml"
            if rel.startswith("_grimoire/overrides/"):
                plan.keep[rel] = "ta personnalisation"
            elif not settings and (as_delivered or untouched or blank_form):
                plan.remove.append(rel)
            else:
                plan.data.append(rel)
                if with_data:
                    plan.remove.append(rel)
        elif _is_shared(rel):
            try:
                new = _shared(rel, content.decode("utf-8"), rules)
            except ValueError:
                new = text
                if "grimoire" in text.lower():
                    plan.keep[rel] = "illisible (commentaires ?), retire l'entrée Grimoire à la main"
                continue
            if rel == ".claude/settings.json" and new and (guards := _guards(new, rules)):
                plan.keep[rel] = (
                    f"{len(guards)} règle{'s restent' if len(guards) > 1 else ' reste'}, pour que ton assistant ne lise pas "
                    "tes mots de passe et demande avant d'effacer. Ôte-les de ce fichier si tu n'en veux plus"
                )
            if new is None:
                plan.remove.append(rel)
            else:
                if '"grimoire"' in new:
                    plan.keep[rel] = "entrée Grimoire que tu as modifiée"
                elif any(marker in new for marker in base.OWNED_COMMAND_MARKERS):
                    plan.keep[rel] = "une commande cite encore grimoire : je la laisse, vérifie-la"
                if new == text:
                    continue
                plan.edit[rel] = new
        elif base._BEGIN_LINE.search(text):
            try:
                # Décodage strict, fins de ligne comprises : le reste du fichier est rendu à l'octet près.
                new = _strip_block(content.decode("utf-8"))
            except UnicodeDecodeError:
                plan.keep[rel] = "illisible (pas de l'UTF-8)"
                continue
            if new is None:
                plan.remove.append(rel)
            elif new != text:
                plan.edit[rel] = new
            else:
                plan.keep[rel] = "tu as modifié le bloc Grimoire"
        elif base._STAMP.search(text) or base._SEED_STAMP.search(text.replace("\r\n", "\n")):
            if base.written_by_kit(text.replace("\r\n", "\n")):
                plan.remove.append(rel)
            else:
                plan.keep[rel] = "tu l'as modifié"
        elif as_delivered or (ours and kit_hashes.shipped_by_kit(path)):
            plan.remove.append(rel)
        elif re.search(rf"^(<!--|#|//) {base.MANAGED_MARKER}", text[:4096], re.MULTILINE):
            # Marqueur sans empreinte : rien ne dit si la personne l'a retouché depuis.
            plan.keep[rel] = "posé par une ancienne version, je ne sais pas si tu l'as modifié"
        elif rel.startswith("_grimoire/kit/") or (rel in expected and "grimoire" in text.lower()):
            plan.keep[rel] = "je ne reconnais pas ce contenu, je le laisse"
        else:
            continue
        kit_found = True
    if not kit_found and not enrolled:
        return UninstallPlan(root, linked=plan.linked, with_data=with_data)
    plan.staying = sorted(set(seen) - set(plan.remove))
    return plan
