"""Contrôles ``doctor`` du serveur MCP partagé (issue #723).

Séparés de ``cmd_up.py`` pour ne pas le faire grossir au-delà du cliquet :
une entrée ``type: http`` de ``.mcp.json`` est-elle servie, et combien de
serveurs stdio tournent sur le poste.
"""

from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from grimoire.cli.env_checks import EnvCheck
from grimoire.cli.updater import extras_install_hint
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
            detail=f".mcp.json server '{server_name}': invalid url '{url}' (expected http(s)://host[:port]/path)",
            remedy="fix the url in .mcp.json, or grimoire mcp register . --url http://127.0.0.1:7331/mcp",
            optional=False,
        )
    from grimoire.cli.cmd_up import _tcp_reachable  # résolu à l'appel : simulable sur cmd_up

    if _tcp_reachable(url, port):
        return EnvCheck(f"mcp_{server_name}", passed=True, level="ok", detail=f".mcp.json server '{server_name}' answers at {url}")
    local = parsed.hostname in _LOCAL_HOSTS
    return EnvCheck(
        f"mcp_{server_name}",
        passed=True,
        level="warn",
        detail=f".mcp.json server '{server_name}' (http) is not reachable at {url}",
        remedy=(
            "grimoire mcp start (shared MCP server), or grimoire mcp register . --remove"
            if local
            else "check the network or the server url; the host skips this entry until it answers"
        ),
    )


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
    return [EnvCheck("project_sources", passed=True, level="warn", detail=detail)]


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
    from grimoire.hosts.hook_launcher import MCP_SCRIPT, expand_project_dir, path_without_active_venv

    spec = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["grimoire"]
    command = expand_project_dir(str(spec.get("command", "")).strip(), target)
    if not command:  # entrée http : déjà jugée sur sa réponse
        return check
    path = Path(command).expanduser()
    found = None if path.name != command else shutil.which(command, path=path_without_active_venv())
    exe = found or str(target / path)
    real = Path(exe).resolve()
    # ``.mcp.json`` vient du dépôt : on ne lance que le serveur du kit, et jamais un fichier que le dépôt a pu livrer.
    if not (launcher_name(command) == launcher_name(str(real)) == MCP_SCRIPT and _not_from_project(target, real)):
        args = [expand_project_dir(str(a), target) for a in spec.get("args") or []]
        return EnvCheck(
            check.name, passed=True, level="warn",
            detail=".mcp.json : serveur 'grimoire' trouvé, démarrage non vérifié",
            remedy=f"si tu fais confiance à ce projet, essaie : {shlex.join([exe, *args, '--help'])}",
        )
    try:
        done = subprocess.run(
            [str(real), "--help"],
            cwd=target, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=BOOT_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        detail = f".mcp.json : le serveur 'grimoire' n'a pas répondu en {BOOT_TIMEOUT:g} s, démarrage non vérifié"
        return EnvCheck(check.name, passed=True, level="warn", detail=detail, remedy=f"essaie à la main : {exe} --help")
    except OSError as exc:
        cause = str(exc)
    else:
        if done.returncode == 0:
            return EnvCheck(check.name, passed=True, level="ok", detail=f".mcp.json : le serveur 'grimoire' démarre ({exe})")
        lines = done.stderr.strip().splitlines()
        cause = lines[-1] if lines else f"code de sortie {done.returncode}"
    if "MCP SDK not installed" in cause and not mcp_sdk_is_bundled():
        remedy = f"{extras_install_hint(['mcp'])} (il faut Rust et OpenSSL sur cette machine)"
    else:
        remedy = _repair(real)
    return EnvCheck(
        check.name, passed=False, level="fail", optional=False,
        detail=f".mcp.json : le serveur 'grimoire' ne démarre pas : {cause}",
        remedy=remedy,
    )


def _not_from_project(target: Path, real: Path) -> bool:
    """*real* est à côté du Python qui exécute doctor, ou hors du projet et non suivi par git."""
    if not real.is_file():
        return False
    if real.parent == Path(sysconfig.get_path("scripts")).resolve():
        return True
    # ``samefile`` plutôt qu'une comparaison de texte : un disque peut ignorer la casse.
    if any(parent.samefile(target) for parent in real.parents):
        return False
    # Le projet peut n'être qu'un sous-dossier : un fichier suivi à côté de lui vient du même dépôt.
    try:
        tracked = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "--error-unmatch", "--", real.name],
            cwd=real.parent, capture_output=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True  # sans git, rien ne rattache un fichier extérieur au dépôt
    return tracked.returncode != 0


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
            detail=detail + f" — more than {STDIO_WARN_THRESHOLD} sessions each run their own server",
            remedy="grimoire mcp start, then grimoire mcp register <project> (one shared http server, project per request)",
        )
    return EnvCheck("mcp_processes", passed=True, level="ok" if stdio else "info", detail=detail)
