"""Contrôles ``doctor`` du serveur MCP partagé (issue #723).

Séparés de ``cmd_up.py`` pour ne pas le faire grossir au-delà du cliquet :
une entrée ``type: http`` de ``.mcp.json`` est-elle servie, et combien de
serveurs stdio tournent sur le poste.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from grimoire.cli.env_checks import EnvCheck
from grimoire.cli.updater import extras_install_hint
from grimoire.core.command_line import join_command
from grimoire.core.safe_sources import Exclusion, describe_exclusions, exclusion_lines


def check_mcp_spec_http(server_name: str, spec: dict[str, Any]) -> EnvCheck | None:
    """Le contrôle d'une entrée http pure (``url`` sans ``command``), sinon ``None``."""
    url = str(spec.get("url", "")).strip()
    if url and not str(spec.get("command", "")).strip():
        return check_mcp_http_entry(server_name, url)
    return None


_SCHEME_PORTS = {"http": 80, "https": 443}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def check_mcp_http_entry(server_name: str, url: str) -> EnvCheck:
    """Une entrée ``type: http`` : le serveur répond-il ?

    Sans port explicite, le port est celui du schéma (80, 443) : un serveur
    tiers en https n'en écrit jamais. Injoignable n'est pas une panne : l'hôte
    échoue cette entrée et garde les autres (l'entrée stdio ``grimoire`` reste
    le défaut). WARN, pas FAIL. Seule une URL inutilisable est un FAIL.
    """
    try:
        parsed = urlparse(url)
        port = parsed.port or _SCHEME_PORTS.get(parsed.scheme)
    except ValueError:
        parsed, port = None, None
    if parsed is None or port is None or parsed.scheme not in _SCHEME_PORTS or not parsed.hostname:
        return EnvCheck(
            f"mcp_{server_name}",
            passed=False,
            level="fail",
            detail=f"L'adresse '{url}' de l'outil '{server_name}' dans .mcp.json est invalide : ton assistant ne l'aura pas.",
            remedy=f"corrige l'adresse de '{server_name}' dans .mcp.json : elle commence par http:// ou https://",
            optional=False,
        )
    from grimoire.cli.cmd_up import _tcp_reachable  # résolu à l'appel : simulable sur cmd_up

    if _tcp_reachable(url, port):
        return EnvCheck(f"mcp_{server_name}", passed=True, level="ok", detail=f".mcp.json server '{server_name}' answers at {url}")
    if parsed.hostname not in _LOCAL_HOSTS:
        remedy = "vérifie le réseau et l'adresse du serveur"
    elif server_name.startswith("grimoire"):
        remedy = "grimoire mcp start"
    else:
        remedy = f"démarre ce serveur, ou retire '{server_name}' de .mcp.json"
    return EnvCheck(
        f"mcp_{server_name}",
        passed=True,
        level="warn",
        detail=f"L'outil '{server_name}' ne répond pas à {url} : ton assistant s'en passe pour l'instant.",
        remedy=remedy,
    )


def check_session_weight(target: Path) -> list[EnvCheck]:
    """Ce que Grimoire ajoute à chaque conversation : une information, jamais un reproche."""
    from grimoire.hosts.session_weight import added_tokens_text

    weight = added_tokens_text(target)
    return [EnvCheck("session_weight", passed=True, level="info", detail=f"Poids de Grimoire : {weight}")] if weight else []


def check_mcp_skills(target: Path) -> EnvCheck:
    """Combien de skills le serveur MCP sert par l'extension officielle, et lesquels il écarte.

    Information seulement, jamais bloquante : un skill écarté reste émis en
    fichier pour les hôtes qui ne lisent pas l'extension. Même catalogue que le
    serveur (:func:`grimoire.mcp.skills_catalogue.build_catalogue`), sans le SDK.
    """
    from grimoire.mcp.skills_catalogue import build_catalogue

    try:
        catalogue = build_catalogue(target)
    except Exception as exc:  # une sonde de doctor ne lève jamais
        return EnvCheck("mcp_skills", passed=True, level="info", detail=f"skills servis par MCP : non mesuré ({exc.__class__.__name__})")
    detail = f"skills servis par MCP : {len(catalogue.served)} (extension io.modelcontextprotocol/skills)"
    if catalogue.served:
        kit = sum(1 for s in catalogue.served if s.origin == "kit")
        detail += f" ; origine : kit {kit}, projet {len(catalogue.served) - kit}"
    if catalogue.excluded:
        # Borné : un projet hostile peut produire des centaines d'exclusions (10 lignes, puis « … et N autres »).
        skipped = ", ".join(exclusion_lines((e.slug, e.reason) for e in catalogue.excluded))
        detail += f" ; non servis : {skipped}"
    return EnvCheck("mcp_skills", passed=True, level="info", detail=detail)


def check_project_sources(target: Path) -> list[EnvCheck]:
    """Les skills, commandes et agents du projet que la collecte a ignorés, et pourquoi.

    Même lecture que ``grimoire host sync`` (:mod:`grimoire.hosts.collect`) : un fichier illisible
    (lien, tube, trop gros, pas de l'UTF-8…) est exclu *seul* et dit ici, nom et raison assainis, au plus
    10 lignes. Rien à dire, rien d'affiché. Jamais bloquant, jamais une exception.
    """
    from grimoire.hosts import collect

    excluded: list[Exclusion] = []
    try:
        skills = collect.collect_skills(target, excluded=excluded)
        collect.collect_commands(target, excluded=excluded)
        collect.collect_agents(target, known_skills=frozenset(s.slug for s in skills), excluded=excluded)
    except Exception:  # noqa: S110 - un agent invalide est le sujet des autres contrôles ; les exclusions déjà vues restent dites
        pass
    header, lines = describe_exclusions(excluded)
    if not header:
        return []
    detail = f"{header} {', '.join(lines)}"
    return [EnvCheck("project_sources", passed=True, level="warn", detail=detail, remedy="corrige ou retire ces fichiers")]


def launcher_name(command: str) -> str:
    """Base executable name for *command*, lowercased and without extension."""
    name = Path(command).name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


#: Secondes laissées au serveur pour répondre à ``--help``. Au-delà, rien n'est prouvé : on avertit.
BOOT_TIMEOUT = 10.0


def check_grimoire_boot(target: Path, checks: list[EnvCheck]) -> list[EnvCheck]:
    """Démarre le serveur ``grimoire`` déclaré : une commande qui existe peut planter à l'import."""
    return [_boot(target, c) if c.name == "mcp_grimoire" and c.level == "ok" else c for c in checks]


def mcp_sdk_is_bundled() -> bool:
    """Faux sur Mac Intel et Windows lui-même en 32 bits : le SDK n'y est pas livré d'office (voir ``pyproject.toml``)."""
    machine = platform.machine()
    return not (machine == "x86" or (sys.platform == "darwin" and machine == "x86_64"))


def _boot(target: Path, check: EnvCheck) -> EnvCheck:
    from grimoire.hosts.hook_launcher import expand_project_dir, path_without_active_venv

    spec = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["grimoire"]
    command = expand_project_dir(str(spec.get("command", "")).strip(), target)
    if not command:  # entrée http : déjà jugée sur sa réponse
        return check
    path = Path(command).expanduser()
    found = None if path.name != command else shutil.which(command, path=path_without_active_venv())
    asked = target / (found or path)
    server = next((own for own in _installed_servers(target) if asked.exists() and own.samefile(asked)), None)
    if server is None:
        args = [expand_project_dir(str(a), target) for a in spec.get("args") or []]
        return EnvCheck(
            check.name, passed=True, level="warn",
            detail="Le serveur d'outils 'grimoire' de ce projet n'est pas celui que tu as installé : démarrage non vérifié.",
            remedy=f"si tu fais confiance à ce projet, essaie : {join_command(str(asked), *args, '--help')}",
        )
    try:
        done = subprocess.run(
            [str(server), "--help"],
            cwd=target, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=BOOT_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        detail = f"Le serveur d'outils 'grimoire' n'a pas répondu en {BOOT_TIMEOUT:g} s : démarrage non vérifié."
        return EnvCheck(check.name, passed=True, level="warn", detail=detail, remedy=f"essaie à la main : {server} --help")
    except OSError as exc:
        cause = str(exc)
    else:
        if done.returncode == 0:
            return EnvCheck(check.name, passed=True, level="ok", detail=f".mcp.json : le serveur 'grimoire' démarre ({server})")
        lines = done.stderr.strip().splitlines()
        cause = lines[-1] if lines else f"code de sortie {done.returncode}"
    if "MCP SDK not installed" in cause and not mcp_sdk_is_bundled():
        cause = "il lui manque un composant, qui demande Rust et OpenSSL sur cette machine"
        remedy = extras_install_hint(["mcp"])
    else:
        remedy = _repair(server.resolve())
    return EnvCheck(
        check.name, passed=False, level="fail", optional=False,
        detail=f"Ton assistant n'a pas les outils de Grimoire, le serveur 'grimoire' ne démarre pas : {cause}",
        remedy=remedy,
    )


def _installed_servers(target: Path) -> list[Path]:
    """Les serveurs du kit que la personne a installés : à côté du Python qui exécute doctor, et dans son PATH.

    ``.mcp.json`` vient du dépôt : il ne choisit pas ce que doctor lance, il désigne l'un de ceux-là ou rien n'est lancé.
    """
    from grimoire.hosts.hook_launcher import MCP_SCRIPT, path_without_active_venv, script_next_to

    beside = script_next_to(sys.executable, MCP_SCRIPT)
    on_path = shutil.which(MCP_SCRIPT, path=path_without_active_venv())
    # Un PATH qui passe par le projet ne dit pas que la personne a installé ce fichier. ``samefile`` : un disque peut ignorer la casse.
    if on_path and any(parent.exists() and parent.samefile(target) for parent in Path(on_path).resolve().parents):
        on_path = None
    return [Path(own) for own in (beside, on_path) if own]


def _repair(script: Path) -> str:
    """La commande qui réinstalle le kit là où vit *script*, sans perdre ses extras."""
    if "/uv/tools/" in script.as_posix():
        return "uv tool upgrade --reinstall grimoire-kit"
    if "/pipx/venvs/" in script.as_posix():
        return "pipx reinstall grimoire-kit"
    python = _python_of(script)
    try:
        has_pip = subprocess.run([python, "-P", "-c", "import pip"], capture_output=True, timeout=BOOT_TIMEOUT, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        has_pip = False
    quoted = f'"{python}"' if " " in python else python
    pip = f"{quoted} -m pip install" if has_pip else f"uv pip install --python {quoted}"
    return f"{pip} --upgrade grimoire-kit"


def _python_of(script: Path) -> str:
    """L'interpréteur écrit en première ligne de *script* ; à défaut (``.exe`` de Windows), celui d'à côté."""
    with script.open("rb") as handle:
        first = handle.readline(1000).decode("utf-8", errors="replace").strip()
    written = first.removeprefix("#!").strip()
    if first.startswith("#!") and "python" in Path(written).name and Path(written).is_file():
        return written
    return str(script.with_name("python.exe" if os.name == "nt" else "python"))


def check_mcp_processes() -> EnvCheck:
    """Compte les serveurs MCP stdio vivants sur le poste (issue #723).

    Un par session d'hôte : au-delà de ``STDIO_WARN_THRESHOLD``, la RSS cumulée
    justifie le démon partagé. Sans ``/proc`` : « non mesuré », jamais deviné.
    """
    from grimoire.tools.mcp_processes import STDIO_WARN_THRESHOLD, scan, stdio_servers, total_rss_kb

    processes = scan()
    if processes is None:
        return EnvCheck("mcp_processes", passed=True, level="info", detail="grimoire-mcp processes: not measured (no /proc)")
    stdio = stdio_servers(processes)
    shared = [p for p in processes if p.shared]
    mb = total_rss_kb(stdio) / 1024
    detail = f"{len(stdio)} grimoire-mcp stdio process(es) alive, {mb:.0f} MB RSS"
    if shared:
        detail += f"; shared http server running (pid {shared[0].pid})"
    if len(stdio) > STDIO_WARN_THRESHOLD:
        return EnvCheck(
            "mcp_processes",
            passed=True,
            level="warn",
            detail=f"{len(stdio)} copies du serveur d'outils de Grimoire tournent en même temps ({mb:.0f} Mo) : ta machine peut ralentir.",
            remedy="lance grimoire mcp start, puis grimoire mcp register <projet>",
        )
    return EnvCheck("mcp_processes", passed=True, level="ok" if stdio else "info", detail=detail)
