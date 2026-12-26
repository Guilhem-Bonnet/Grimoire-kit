"""Self-update logic for grimoire-kit — PyPI version resolution + upgrade.

Kept out of ``app.py`` so the command surface stays thin and the install-method
detection can be unit-tested in isolation. The one subtlety worth stating: the
upgrade command must match how grimoire-kit was installed. ``uv tool`` (the
recommended path) and ``pipx`` manage isolated environments that usually lack
``pip``, so a blind ``python -m pip install --upgrade`` fails there — that is
the bug this module exists to prevent.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import typer

from grimoire.core.command_line import join_command


def resolve_latest_version(pypi_data: dict[str, Any]) -> str | None:
    """Highest *stable* release advertised on PyPI — never a pre-release.

    ``info.version`` can lag the CDN by minutes after a publish, which would
    make ``grimoire update`` report "already up to date" (or upgrade to a stale
    version) right after a release. Prefer the max of the ``releases`` keys —
    skipping yanked and pre-releases — and fall back to ``info.version`` only
    when it is itself a readable stable version: PyPI reports a pre-release
    there when nothing stable exists, and the ``stable`` channel must not take it.
    Pre-releases are not on PyPI at all (``publish.yml``); the ``preview``
    channel reads them from GitHub (:mod:`grimoire.tools.update_channels`).
    """
    from grimoire.tools.update_channels import stable_only

    info_raw = pypi_data.get("info", {})
    info_version = stable_only(info_raw.get("version") if isinstance(info_raw, dict) else None)

    releases = pypi_data.get("releases")
    if not isinstance(releases, dict):
        return info_version
    try:
        from packaging.version import InvalidVersion, Version
    except Exception:  # pragma: no cover - packaging ships with our deps
        return info_version

    best: Version | None = None
    for ver, files in releases.items():
        # Skip fully-yanked releases (every artifact yanked) and pre-releases.
        if isinstance(files, list) and files and all(f.get("yanked") for f in files):
            continue
        try:
            parsed = Version(ver)
        except InvalidVersion:
            continue
        if parsed.is_prerelease or parsed.is_devrelease:
            continue
        if best is None or parsed > best:
            best = parsed
    return str(best) if best is not None else info_version


def is_newer(candidate: str, installed: str) -> bool:
    """True when *candidate* is strictly newer than *installed*.

    Falls back to string inequality when versions can't be parsed, so a dev
    build never trips a spurious downgrade.
    """
    try:
        from packaging.version import Version

        return Version(candidate) > Version(installed)
    except Exception:  # pragma: no cover - defensive, unparseable dev builds
        return candidate != installed


def _detect_manager() -> tuple[str, str | None]:
    """Gestionnaire qui a installé le grimoire en cours : ``("uv" | "pipx" | "pip", binaire)``.

    ``uv tool`` et ``pipx`` laissent leur reçu à la racine de l'environnement qu'ils gèrent. Il faut aussi que
    leur commande écrive là : installé avec ``UV_TOOL_DIR`` ou ``pipx --global``, elle en poserait un autre à côté.
    """
    import shutil

    for kind, receipt in (("uv", "uv-receipt.toml"), ("pipx", "pipx_metadata.json")):
        if (Path(sys.prefix) / receipt).is_file() and (binary := shutil.which(kind)):
            theirs = _receipt_file((kind, binary))
            if theirs is not None and theirs.parent.resolve() == Path(sys.prefix).resolve():
                return kind, binary
    return "pip", None


def _pip(verb: str) -> list[str]:
    """``pip <verb>`` pour cet environnement ; un ``.venv`` créé par uv n'a pas ``pip``, uv fait le travail."""
    import shutil

    if find_spec("pip") is None:
        return [shutil.which("uv") or "uv", "pip", verb, "--python", sys.executable]
    return [sys.executable, "-m", "pip", verb]


def _uv_project(here: Path) -> Path | None:
    """Le projet dont ``uv.lock`` fixe la version du grimoire de *here* : ``uv run`` y remettrait l'ancienne."""
    chosen = os.environ.get("UV_PROJECT_ENVIRONMENT") or ".venv"  # relatif au projet, comme pour uv
    for root in (here.parent, Path.cwd(), *Path.cwd().parents):
        lock = root / "uv.lock"
        if (root / chosen).resolve() == here and lock.is_file() and 'name = "grimoire-kit"' in lock.read_text(encoding="utf-8"):
            return root
    return None


def _throwaway(here: Path) -> str | None:
    """La commande qui relance en dernière version, si *here* est l'environnement jetable d'``uvx`` ou de ``pipx run``."""
    if re.fullmatch(r"[0-9a-f]{15}", here.name) and (here / "pipx_metadata.json").is_file():
        return "pipx run --no-cache --spec grimoire-kit grimoire"
    if any(re.fullmatch(r"(archive|builds|environments)-v\d+", p.name) and (p.parent / "CACHEDIR.TAG").is_file() for p in here.parents):
        return "uvx --from grimoire-kit@latest grimoire"
    return None


def _would_not_last() -> str | None:
    """Pourquoi une mise à jour sur place échouerait ou serait perdue, et le bon geste ; sinon ``None``."""
    import shutil

    from grimoire.tools import install_trust as trust

    here = Path(sys.prefix).resolve()
    if (sources := trust.editable_sources()) is not None:
        return f"ce Grimoire tourne depuis ses sources. Mets-les à jour avec git pull, dans {sources}"
    if (project := _uv_project(here)) is not None:
        # Pas ``uv sync`` tout court : sans les options de la personne, il retirerait ses compléments.
        lock = "uv lock --upgrade-package grimoire-kit"
        return f"uv fixe sa version dans ce projet. Lance dans {project} : {lock}, puis ta commande uv habituelle"
    if (run := _throwaway(here)) is not None:
        return f"ce Grimoire est dans un dossier temporaire, la mise à jour serait perdue. Lance-le avec : {run}"
    if find_spec("pip") is None and shutil.which("uv") is None:
        return "il faut uv pour cet environnement, et uv est introuvable. Installe-le ou ajoute-le à ton PATH, puis relance"
    return None


def _still_old(latest: str) -> str | None:
    """Où vit le Grimoire que cette commande lance, s'il ne répond pas *latest* ; ``None`` si tout va bien.

    Installé dans un dossier à part et trouvé par ``PYTHONPATH``, il n'est pas celui que l'installation remplace.
    """
    import subprocess

    code = "import grimoire, os; print(grimoire.__version__, os.path.dirname(grimoire.__file__))"
    try:
        done = subprocess.run(
            [sys.executable, "-P", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version, _, folder = done.stdout.strip().partition(" ")
    return folder if done.returncode == 0 and folder and is_newer(latest, version) else None


def detect_update_cmd() -> tuple[list[str], str]:
    """Upgrade command matching how grimoire-kit was installed.

    Order matters: ``uv tool`` and ``pipx`` manage isolated environments that
    usually lack ``pip``, so a bare ``python -m pip install --upgrade`` fails —
    or silently upgrades the wrong environment. Detect those managers first,
    and only fall back to pip for a plain ``pip install`` layout. Returns
    ``(argv, manual_hint)``. Sert au conseil manuel ; l'installation elle-même
    passe par :func:`verified_install_cmd`.
    """
    kind, binary = _detect_manager()
    if kind == "uv" and binary:
        return [binary, "tool", "upgrade", "grimoire-kit"], "uv tool upgrade grimoire-kit"
    if kind == "pipx" and binary:
        return [binary, "upgrade", "grimoire-kit"], "pipx upgrade grimoire-kit"
    cmd = [*_pip("install"), "--upgrade", "grimoire-kit"]
    return cmd, join_command(*cmd)


def uninstall_hint() -> str:
    """La commande qui retire l'outil, selon la façon dont il a été installé."""
    kind, _ = _detect_manager()
    return {"uv": "uv tool uninstall grimoire-kit", "pipx": "pipx uninstall grimoire-kit"}.get(
        kind, join_command(*_pip("uninstall"), "grimoire-kit")
    )


def reinstall_hint() -> str:
    """La commande qui remet les fichiers de l'outil tels qu'ils ont été publiés, à la même place."""
    from grimoire.__version__ import __version__

    kind, _ = _detect_manager()
    return {"uv": "uv tool upgrade --reinstall grimoire-kit", "pipx": "pipx reinstall grimoire-kit"}.get(
        kind, join_command(*_pip("install"), "--force-reinstall", "--no-deps", f"grimoire-kit=={__version__}")
    )


def extras_install_cmd(
    extras: Sequence[str],
    *,
    manager: tuple[str, str | None] | None = None,
) -> tuple[list[str], str]:
    """Commande qui ajoute des extras au kit déjà installé : ``(argv, conseil_manuel)``.

    Source unique des remèdes « il manque un extra » : un kit installé par
    ``uv tool`` ou ``pipx`` vit dans un environnement isolé sans ``pip`` ; un
    ``pip install`` nu y échoue, ou installe dans un autre environnement. Le
    gestionnaire est détecté comme pour la mise à jour (:func:`_detect_manager`).
    """
    kind, binary = manager or _detect_manager()
    wanted = list(extras)
    if kind in ("uv", "pipx"):
        # ``uv tool install --force`` / ``pipx install --force`` recréent l'environnement avec les
        # seuls extras demandés : on reporte ceux qui sont déjà installés, sinon l'ajout d'un extra
        # en retirerait d'autres.
        from grimoire.tools import install_trust

        try:
            current = install_trust.installed_extras()
        except Exception:  # best-effort : sans lecture des extras actuels, on n'ajoute rien
            current = []
        wanted = sorted({*current, *wanted})
    name = f"grimoire-kit[{','.join(wanted)}]" if wanted else "grimoire-kit"
    carry = _carried_uv_options(kind, binary)
    hint = registry_install_cmd((kind, binary), wanted, carry)
    if kind == "uv" and binary:
        return [binary, "tool", "install", "--force", *carry, name], hint
    if kind == "pipx" and binary:
        return [binary, "install", "--force", name], hint
    return [*_pip("install"), name], hint


def extras_install_hint(extras: Sequence[str]) -> str:
    """Le conseil manuel de :func:`extras_install_cmd`, pour un message ou une étape."""
    return extras_install_cmd(extras)[1]


def _carried_uv_options(kind: str, binary: str | None) -> list[str]:
    """Options ``--with`` / ``--python`` de l'installation d'origine (uv seulement), sinon rien."""
    if kind != "uv" or not binary:
        return []
    from grimoire.tools import install_receipt as receipt

    receipt_file = _receipt_file((kind, binary))
    if receipt_file is None:
        return []
    try:
        return list(receipt.uv_carried_options(receipt_file))
    except Exception:  # reçu absent ou d'une forme inconnue : on propose sans les options
        return []


def verified_install_cmd(
    wheel: Path,
    extras: list[str],
    *,
    manager: tuple[str, str | None] | None = None,
    carry: Sequence[str] = (),
    offline_dir: Path | None = None,
) -> list[str]:
    """Installe le fichier déjà vérifié, jamais « la dernière version » : rien n'est retéléchargé.

    Les dépendances, elles, viennent toujours de l'index (leurs empreintes ne
    sont pas publiées par le kit), sauf avec *offline_dir* (bundle hors ligne) : aucun index,
    aucun socket, les dépendances ne viennent que des wheels de ce dossier (ou de ce que
    l'environnement possède déjà), jamais d'une source à compiler. *carry* : options ``uv tool install`` qui
    rejouent l'installation d'origine (``--with``, ``--python``) ; sans elles
    ``--force`` repart de zéro et les paquets ajoutés par l'utilisateur sont perdus.
    """
    name = f"grimoire-kit[{','.join(extras)}]" if extras else "grimoire-kit"
    spec = f"{name} @ {wheel.resolve().as_uri()}"
    kind, binary = manager or _detect_manager()
    where = str(offline_dir) if offline_dir is not None else None
    if kind == "uv" and binary:
        local = ["--offline", "--no-build", "--find-links", where] if where else []
        return [binary, "tool", "install", "--force", *local, *carry, spec]
    if kind == "pipx" and binary:
        pip_args = shlex.join(["--no-index", "--only-binary", ":all:", "--find-links", where]) if where else ""
        return [binary, "install", "--force", *([f"--pip-args={pip_args}"] if where else []), spec]
    local = ["--no-index", "--only-binary", ":all:", "--find-links", where] if where else []
    return [*_pip("install"), "--upgrade", *local, spec]


def _query_dir(argv: list[str]) -> Path | None:
    """Dossier que le gestionnaire annonce (``uv tool dir``, ``pipx environment --value ...``)."""
    import subprocess

    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except Exception:  # best-effort : sans dossier, on n'a ni options à rejouer ni reçu à corriger
        return None
    if result.returncode != 0 or not isinstance(result.stdout, str) or not result.stdout.strip():
        return None
    found = Path(result.stdout.strip().splitlines()[0])
    return found if found.is_dir() else None


def _receipt_file(manager: tuple[str, str | None]) -> Path | None:
    """Fichier où ``uv`` / ``pipx`` consignent la façon dont grimoire-kit a été installé."""
    from grimoire.tools import install_receipt as receipt

    kind, binary = manager
    if kind == "uv" and binary:
        tools = _query_dir([binary, "tool", "dir"])
        return receipt.uv_receipt_path(tools) if tools else None
    if kind == "pipx" and binary:
        venvs = _query_dir([binary, "environment", "--value", "PIPX_LOCAL_VENVS"])
        return receipt.pipx_metadata_path(venvs) if venvs else None
    return None


def registry_install_cmd(manager: tuple[str, str | None], extras: list[str], carry: Sequence[str] = ()) -> str:
    """Commande qui refait une installation du registre (reçu sans chemin de fichier)."""
    name = f"grimoire-kit[{','.join(extras)}]" if extras else "grimoire-kit"
    kind, _ = manager
    if kind == "uv":
        return join_command("uv", "tool", "install", "--force", *carry, name)
    if kind == "pipx":
        return join_command("pipx", "install", "--force", name)
    return join_command(*_pip("install"), "--upgrade", name)




def _report(console: Any, as_json: bool, status: str, **fields: Any) -> None:
    """Résultat de ``--check`` : un statut parmi ``up-to-date``, ``update-available``, ``offline``."""
    if as_json:
        typer.echo(json.dumps({"status": status, **fields}, indent=2, ensure_ascii=False))
        return
    installed, latest, channel = fields.get("installed"), fields.get("latest"), fields.get("channel")
    detail = {
        "up-to-date": f"Grimoire {installed} : à jour (canal {channel}).",
        "update-available": f"Grimoire {latest} est disponible (installé : {installed}, canal {channel}).",
        "offline": "pas de réseau, rien n'a été vérifié (sans réseau : --from <bundle>).",
    }[status]
    console.print(f"status: {status} — {detail}", highlight=False, soft_wrap=True)


def _fetch_json(url: str, opener: Any, timeout: float) -> Any:
    with opener(url, timeout=timeout) as resp:
        return json.loads(resp.read())


def run_update(
    installed: str,
    *,
    online: bool,
    console: Any,
    channel: str = "stable",
    check: bool = False,
    offline: bool = False,
    source: Path | None = None,
    as_json: bool = False,
    extra: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Update grimoire-kit from PyPI (``stable``), GitHub pre-releases (``preview``) or a local bundle.

    *console* is the caller's Rich console; *online* is the connectivity check
    result (injected so the CLI layer owns the probe and tests can patch it).
    *offline* est une demande : aucune requête réseau n'est faite, *online* est ignoré.
    *check* ne télécharge ni n'installe rien : il rend ``up-to-date``,
    ``update-available`` ou ``offline``. *source* : bundle hors ligne (voir
    :mod:`grimoire.tools.update_bundle`).

    La wheel est téléchargée, vérifiée (empreinte PyPI et ``SHA256SUMS`` de la
    release ; ``SHA256SUMS`` seul pour une pré-version ou un bundle, niveau dit à
    l'écran), puis installée depuis ce fichier : si une vérification échoue,
    rien n'est installé.

    Rend ``(version installée à la sortie, phrase de résultat)`` ; la phrase est vide avec *check*,
    qui a déjà tout dit (*extra* s'ajoute à son JSON). Un refus ou un échec sort par ``typer.Exit(1)``.
    """
    import subprocess
    import tempfile
    import urllib.request

    from rich.markup import escape

    from grimoire.tools import install_receipt as receipt
    from grimoire.tools import install_trust as trust
    from grimoire.tools import update_bundle as bundles
    from grimoire.tools import update_channels as channels

    extra = extra or {}

    if channel not in channels.CHANNELS:
        console.print(f"[red]Canal inconnu « {escape(channel)} » : {', '.join(channels.CHANNELS)}.[/red]")
        raise typer.Exit(1)

    def refuse(message: str) -> typer.Exit:
        console.print(f"[red]Mise à jour refusée : {escape(message)}[/red]", soft_wrap=True)
        console.print("Rien n'a été installé.")
        return typer.Exit(1)

    pypi_data: dict[str, Any] = {}
    release: channels.ReleaseRef | None = None
    bundle: bundles.Bundle | None = None
    latest: str | None
    origin: str
    if source is not None:
        try:
            bundle = bundles.open_bundle(source)
        except trust.TrustError as exc:
            raise refuse(str(exc)) from None
        latest, origin = str(bundle.version), "bundle"
        if bundle.version.is_prerelease and channel != "preview":
            raise refuse(f"{latest} est une pré-version : ajouter --channel preview pour l'accepter")
    elif offline or not online:
        if check:
            _report(console, as_json, "offline", installed=installed, latest=None, channel=channel, source=None, **extra)
            return installed, ""
        if offline:
            console.print("[red]--offline : pas de réseau. Pour l'outil : --from <dossier|wheel>.[/red]")
        else:
            console.print("[red]Pas de connexion : je ne peux pas chercher de mise à jour.[/red]")
            console.print("Sans réseau : grimoire self update --from <dossier|wheel>.")
        raise typer.Exit(1)
    else:
        try:
            pypi_data = _fetch_json("https://pypi.org/pypi/grimoire-kit/json", urllib.request.urlopen, 5)
        except Exception:
            console.print("[red]PyPI ne répond pas : la version de l'outil n'est pas vérifiée.[/red]")
            raise typer.Exit(1) from None
        latest, origin = resolve_latest_version(pypi_data), "pypi"
        if channel == "preview":
            try:
                listing = _fetch_json(channels.releases_url(), urllib.request.urlopen, 10)
            except Exception:
                console.print("[red]GitHub ne répond pas (le canal preview en a besoin).[/red]")
                raise typer.Exit(1) from None
            chosen = channels.choose(latest, channels.select_preview(listing))
            latest, release = (chosen[0], chosen[1]) if chosen else (None, None)
            origin = "github-release" if release is not None else "pypi"

    if latest is None:
        console.print("[red]Impossible de connaître la dernière version.[/red]")
        raise typer.Exit(1)

    if not is_newer(latest, installed):
        if check:
            _report(
                console, as_json, "up-to-date",
                installed=installed, latest=latest, channel=channel, source=origin, **extra,
            )
            return installed, ""
        return installed, f"Grimoire {installed} : à jour."

    if check and bundle is None:
        _report(
            console, as_json, "update-available",
            installed=installed, latest=latest, channel=channel, source=origin, **extra,
        )
        return installed, ""

    if not check and (why := _would_not_last()) is not None:
        raise refuse(why)

    with tempfile.TemporaryDirectory(prefix="grimoire-update-") as scratch:
        try:
            if bundle is not None:
                wheel, verdict = bundles.stage_and_verify(bundle, Path(scratch))
            elif release is not None:
                wheel = trust.download_wheel(release.wheel, Path(scratch), urllib.request.urlopen)
                sums = trust.fetch_sums(release.version, urllib.request.urlopen, tag=release.tag)
                verdict = trust.check_release_wheel(wheel, version=release.version, sums=sums)
            else:
                ref = trust.select_wheel(pypi_data, latest)
                wheel = trust.download_wheel(ref, Path(scratch), urllib.request.urlopen)
                sums = trust.fetch_sums(latest, urllib.request.urlopen)
                verdict = trust.check_wheel(wheel, version=latest, pypi_sha256=ref.sha256, sums=sums)
        except trust.TrustError as exc:
            raise refuse(str(exc)) from None

        if check:  # bundle : lu et vérifié, rien d'installé
            _report(
                console, as_json, "update-available", installed=installed, latest=latest, channel=channel,
                source=origin, trust_level=verdict.level, **extra,
            )
            return installed, ""

        if verdict.level != "verified":  # un niveau plus faible se dit en toutes lettres
            console.print(f"[yellow]trust_level: {verdict.level}[/yellow] — {escape(verdict.detail)}", soft_wrap=True)

        extras = trust.installed_extras()
        manager = _detect_manager()
        receipt_file = _receipt_file(manager)
        carry: list[str] = []
        if manager[0] == "uv" and receipt_file is not None:
            try:
                carry = receipt.uv_carried_options(receipt_file)
            except receipt.UnsupportedReceiptError as exc:
                _, manual_hint = detect_update_cmd()
                console.print(f"[red]Mise à jour refusée : {escape(str(exc))}[/red]", soft_wrap=True)
                console.print("Rien n'a été installé. Sans vérification du fichier, tu peux encore lancer :")
                console.print(f"  [dim]{escape(manual_hint)}[/dim]")
                raise typer.Exit(1) from None

        # le dossier temporaire, jamais celui du bundle : il ne contient que les wheels vérifiées
        offline_dir = Path(scratch) if bundle is not None else None
        cmd = verified_install_cmd(wheel, extras, manager=manager, carry=carry, offline_dir=offline_dir)
        try:
            update_result = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            console.print(f"[red]La mise à jour de l'outil a échoué : {escape(str(exc))}[/red]", soft_wrap=True)
            raise typer.Exit(1) from None
        if update_result.returncode == 0 and receipt_file is not None:
            # L'outil retient le chemin de la wheel du dossier temporaire, supprimé juste après.
            pin = receipt.pin_uv_receipt if manager[0] == "uv" else receipt.pin_pipx_metadata
            reason = pin(receipt_file, wheel)
            if reason is not None:
                console.print(f"[yellow]L'outil retient encore un fichier temporaire ({escape(reason)}).[/yellow]")
                console.print("Sa propre commande de mise à jour échouerait ; réinstalle depuis le registre avec :")
                console.print(f"  [dim]{escape(registry_install_cmd(manager, extras, carry))}[/dim]")
    if update_result.returncode != 0:
        console.print("[red]La mise à jour de l'outil a échoué.[/red] Commande lancée :")
        console.print(f"  $ {escape(' '.join(cmd))}", soft_wrap=True)
        for line in str(update_result.stderr or update_result.stdout or "").strip().splitlines()[-5:]:
            console.print(f"  {line}", markup=False, soft_wrap=True)
        if bundle is not None:
            # Le conseil du registre rouvrirait le réseau : on ne le propose pas pour un bundle.
            console.print("Elle tournait sans réseau : il manque peut-être une dépendance au bundle.")
            raise typer.Exit(1)
        _, manual_hint = detect_update_cmd()
        console.print("À la main :")
        console.print(f"  {escape(manual_hint)}", soft_wrap=True)
        raise typer.Exit(1)

    if (elsewhere := _still_old(latest)) is not None:
        console.print(
            f"[red]Grimoire {latest} est installé, mais celui que tu lances reste en {installed}.[/red] "
            f"Il vient de {escape(elsewhere)} : mets-le à jour avec la commande qui l'y a installé.", soft_wrap=True,
        )
        raise typer.Exit(1)

    checked = {
        "verified": "fichier vérifié",
        "pypi-only": "fichier vérifié auprès de PyPI seulement",
        "release-only": "fichier vérifié auprès de la release GitHub seulement",
        "bundle": "fichier vérifié contre la liste du bundle",
    }.get(verdict.level, f"niveau de vérification {verdict.level}")
    return latest, f"Grimoire {installed} → {latest} : outil mis à jour, {checked}."
