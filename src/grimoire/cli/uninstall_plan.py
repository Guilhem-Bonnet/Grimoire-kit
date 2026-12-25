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
from grimoire.core.standard_generation import GITIGNORE_MARKER, GITIGNORE_SECTION, STANDARD_GENERATION_MANIFEST
from grimoire.hosts import collect
from grimoire.hosts.emitters import base
from grimoire.hosts.emitters.claude_code import _permission_rules
from grimoire.hosts.emitters.zed import _tasks_removal

__all__ = ["UninstallPlan", "plan_uninstall"]

#: Données de la personne : mémoire, preuves, tâches, contexte. Seul ``--with-data`` les retire.
_DATA_ROOTS = ("_grimoire", "_grimoire-output", "_grimoire-runtime-output", "project-context.yaml")
_HOST_DIRS = (
    ".agents", ".claude", ".codex", ".cursor", ".gemini", ".github", ".kimi-code", ".opencode", ".vscode", ".zed",
)
_ROOT_FILES = (
    ".gitignore", ".mcp.json", ".project-context.yaml.lock", ".project-context.yaml.xlock", ".rules", "AGENTS.md",
    "CLAUDE.md", "GEMINI.md", "opencode.json",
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


@dataclass
class UninstallPlan:
    root: Path
    remove: list[str] = field(default_factory=list)
    edit: dict[str, str] = field(default_factory=dict)
    """Fichiers partagés : chemin relatif -> texte une fois la part de Grimoire retirée."""
    keep: dict[str, str] = field(default_factory=dict)
    """Fichiers gardés qu'il faut nommer : chemin relatif -> pourquoi."""
    data: list[str] = field(default_factory=list)
    """Données gardées (présentes, et ``--with-data`` absent)."""
    directories: list[Path] = field(default_factory=list)
    """Dossiers que le kit crée même sans rien y mettre : retirés s'ils sont vides."""

    @property
    def empty(self) -> bool:
        return not self.remove and not self.edit


def _walk(root: Path) -> Iterator[str]:
    """Les fichiers des dossiers où le kit écrit ; un lien est rendu tel quel, jamais suivi."""
    for name in _ROOT_FILES:
        if os.path.lexists(root / name):
            yield name
    for top in (*_HOST_DIRS, *_DATA_ROOTS):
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
    return isinstance(command, str) and any(marker in command for marker in base.OWNED_COMMAND_MARKERS)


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
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        return
    removed = False
    for bucket, ours in rules.items():
        current = permissions.get(bucket)
        if isinstance(current, list) and (left := [r for r in current if r not in ours]) != current:
            removed = True
            if left:
                permissions[bucket] = left  # en place : l'ordre des clés de la personne ne bouge pas
            else:
                del permissions[bucket]
    if removed and not permissions:
        del data["permissions"]


def _strip_json(text: str, rules: dict[str, list[str]]) -> str | None:
    """Le JSON sans la part du kit : inchangé s'il n'y en a pas, ``None`` s'il ne reste rien."""
    data = base.load_json_unique(text)
    stripped = _without_kit(data)
    if isinstance(stripped, dict):
        _strip_permissions(stripped, rules)
    if stripped == data:
        return text
    if stripped in _KIT_LEFTOVERS:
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


def _is_data(rel: str) -> bool:
    if rel.startswith(("_grimoire/kit/", "_grimoire/hosts/")):
        return False
    return any(rel == top or rel.startswith(f"{top}/") for top in _DATA_ROOTS)


def plan_uninstall(root: Path, *, with_data: bool = False) -> UninstallPlan:
    """Lire le projet et décider, fichier par fichier ; n'écrit rien."""
    root = root.resolve()
    plan = UninstallPlan(root)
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
    kit_found = False
    for rel in sorted(set(_walk(root))):
        path = root / rel
        ours = rel.startswith("_grimoire/kit/") or rel in expected
        if path.is_symlink() or not path.is_file():
            if ours or rel in (*_ROOT_FILES, *_HOST_DIRS, *_DATA_ROOTS):
                plan.keep[rel] = "lien symbolique, non suivi"
            continue
        is_lock = path.name.startswith(".") and path.name.endswith((".lock", ".xlock"))
        if is_lock and (_is_data(rel) or rel.startswith(".project-context.yaml.")):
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
        # Les données d'abord : une note de mémoire qui cite un marqueur du kit reste une donnée.
        if rel == STANDARD_GENERATION_MANIFEST.as_posix():
            plan.remove.append(rel)
        elif _is_data(rel):
            untouched = not rel.startswith("_grimoire-output/") and generated.get(rel) == kit_hashes.digest_of(path)
            if rel.startswith("_grimoire/overrides/"):
                plan.keep[rel] = "ta personnalisation"
            elif untouched or with_data:
                plan.remove.append(rel)
            else:
                plan.data.append(rel)
        elif _is_shared(rel):
            try:
                new = _shared(rel, content.decode("utf-8"), rules)
            except ValueError:
                if "grimoire" in text.lower():
                    plan.keep[rel] = "illisible (commentaires ?), retire l'entrée Grimoire à la main"
                continue
            if new is None:
                plan.remove.append(rel)
            else:
                if '"grimoire"' in new:
                    plan.keep[rel] = "entrée Grimoire que tu as modifiée"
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
        elif stamp := base._STAMP.search(text):
            if base._digest(base._unstamped(text.replace("\r\n", "\n"))) == stamp.group(1):
                plan.remove.append(rel)
            else:
                plan.keep[rel] = "tu l'as modifié"
        elif (
            re.search(rf"^(<!--|#|//) {base.MANAGED_MARKER}", text[:4096], re.MULTILINE)
            or expected.get(rel) in (content, content.replace(b"\r\n", b"\n"))
            or (ours and kit_hashes.shipped_by_kit(path))
        ):
            plan.remove.append(rel)
        elif rel.startswith("_grimoire/kit/") or (rel in expected and "grimoire" in text.lower()):
            plan.keep[rel] = "différent de ce que le kit pose"
        else:
            continue
        kit_found = True
    if not kit_found and not enrolled:
        return UninstallPlan(root)
    return plan
