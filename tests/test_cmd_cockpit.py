"""Tests for ``grimoire cockpit`` — registry management and site sync."""

from __future__ import annotations

import importlib.util
import json
import threading
from functools import partial
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_cockpit
from grimoire.cli.app import app
from grimoire.tools import project_registry

# ``tests/`` n'est pas un paquet : le client HTTP partagé des tests du cockpit
# (#857) est chargé par chemin, comme le demande
# ``tests/unit/test_no_tests_package_imports.py``.
_spec = importlib.util.spec_from_file_location(
    "_cockpit_http", Path(__file__).resolve().parent / "unit" / "_cockpit_http.py"
)
assert _spec is not None and _spec.loader is not None
_cockpit_http = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cockpit_http)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def _cockpit_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "ck"
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(home))
    return home


def _project(tmp_path: Path, name: str) -> Path:
    p = tmp_path / name
    (p / ".git").mkdir(parents=True)
    return p


def test_slug() -> None:
    """Le registre est partagé avec l'atelier : sa logique vit dans le module commun."""
    assert project_registry.slugify("Atlas Ops") == "atlas-ops"
    assert project_registry.slugify("Grimoire/Kit!") == "grimoire-kit"
    assert project_registry.slugify("///") == "project"


def test_add_and_list(runner: CliRunner, tmp_path: Path) -> None:
    proj = _project(tmp_path, "alpha")
    res = runner.invoke(app, ["cockpit", "add", str(proj), "--name", "Alpha"])
    assert res.exit_code == 0
    reg = project_registry.load_registry()
    assert reg == [{"name": "Alpha", "path": str(proj.resolve()), "slug": "alpha"}]

    res = runner.invoke(app, ["cockpit", "list"])
    assert res.exit_code == 0
    assert "alpha" in res.output


def test_add_is_idempotent(runner: CliRunner, tmp_path: Path) -> None:
    proj = _project(tmp_path, "beta")
    runner.invoke(app, ["cockpit", "add", str(proj)])
    runner.invoke(app, ["cockpit", "add", str(proj)])
    assert len(project_registry.load_registry()) == 1


def test_slug_collision_disambiguated(runner: CliRunner, tmp_path: Path) -> None:
    a = _project(tmp_path, "a")
    b = _project(tmp_path, "b")
    runner.invoke(app, ["cockpit", "add", str(a), "--name", "Same"])
    runner.invoke(app, ["cockpit", "add", str(b), "--name", "Same"])
    slugs = sorted(p["slug"] for p in project_registry.load_registry())
    assert slugs == ["same", "same-2"]


def test_add_rejects_missing_dir(runner: CliRunner, tmp_path: Path) -> None:
    res = runner.invoke(app, ["cockpit", "add", str(tmp_path / "nope")])
    assert res.exit_code == 1
    assert project_registry.load_registry() == []


def test_remove(runner: CliRunner, tmp_path: Path) -> None:
    proj = _project(tmp_path, "gamma")
    runner.invoke(app, ["cockpit", "add", str(proj), "--name", "Gamma"])
    res = runner.invoke(app, ["cockpit", "remove", "gamma"])
    assert res.exit_code == 0
    assert project_registry.load_registry() == []


class _FakeHTTPD:
    """Stand-in for ThreadingHTTPServer that exits serve_forever immediately."""

    def __init__(self, addr: tuple[str, int], handler: object) -> None:
        self.addr = addr

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        pass


def test_refresh_empty_registry(runner: CliRunner) -> None:
    """Registre vide = cockpit vide. Amorcer la démo montrait les chiffres d'un
    autre projet comme s'ils étaient ceux de la machine."""
    res = runner.invoke(app, ["cockpit", "refresh"])
    assert res.exit_code == 0
    assert "démo" not in res.output
    assert "scan" in res.output  # on dit comment le remplir


def test_serve_no_refresh_mocked(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_cockpit, "ThreadingHTTPServer", _FakeHTTPD)
    monkeypatch.setattr(cmd_cockpit.webbrowser, "open", lambda *a, **k: None)
    res = runner.invoke(app, ["cockpit", "serve", "--no-open", "--no-refresh", "--port", "0"])
    assert res.exit_code == 0
    assert "Cockpit" in res.output


def test_serve_refresh_empty_registry_mocked(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_cockpit, "ThreadingHTTPServer", _FakeHTTPD)
    monkeypatch.setattr(cmd_cockpit.webbrowser, "open", lambda *a, **k: None)
    res = runner.invoke(app, ["cockpit", "serve", "--no-open", "--port", "0"])
    assert res.exit_code == 0  # empty registry → no subprocess, demo fallback


def _mock_daemon(monkeypatch: pytest.MonkeyPatch, pid: int = 4321, alive: bool = True) -> list[str]:
    """Mock the daemon side-effects (spawn, liveness, browser, sleep). Returns opened URLs."""
    opened: list[str] = []
    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", lambda cmd: pid)
    monkeypatch.setattr(cmd_cockpit, "_port_alive", lambda port: alive)
    monkeypatch.setattr(cmd_cockpit.webbrowser, "open", lambda url, *a, **k: opened.append(url))
    monkeypatch.setattr(cmd_cockpit.time, "sleep", lambda s: None)
    return opened


def test_default_callback_invokes_start(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    # Basculement, pas 2 (ADR-006) : la vue de travail est la page par défaut
    # depuis que les cinq lots sont mergés — `portfolio.html` reste servie
    # mais redirige désormais vers elle (workspace_legacy.LEGACY_PAGES).
    opened = _mock_daemon(monkeypatch, pid=555)
    res = runner.invoke(app, ["cockpit"])
    assert res.exit_code == 0
    assert opened and opened[0].endswith("/workspace/index.html")


def test_start_status_stop_lifecycle(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_daemon(monkeypatch, pid=4321)
    killed: dict[str, int] = {}
    monkeypatch.setattr(cmd_cockpit, "_terminate", lambda pid: bool(killed.update(pid=pid)) or True)

    res = runner.invoke(app, ["cockpit", "start", "--no-open", "--port", "9191"])
    assert res.exit_code == 0
    state = cmd_cockpit._read_state()
    assert state is not None and state["pid"] == 4321 and state["port"] == 9191

    res = runner.invoke(app, ["cockpit", "status"])
    assert "En cours" in res.output

    res = runner.invoke(app, ["cockpit", "start", "--no-open"])  # already running
    assert "déjà démarré" in res.output

    res = runner.invoke(app, ["cockpit", "stop"])
    assert res.exit_code == 0
    assert killed["pid"] == 4321
    assert cmd_cockpit._read_state() is None


def test_stop_when_not_running(runner: CliRunner) -> None:
    res = runner.invoke(app, ["cockpit", "stop"])
    assert "Aucun cockpit" in res.output


def test_status_when_stopped(runner: CliRunner) -> None:
    res = runner.invoke(app, ["cockpit", "status"])
    assert "arrêté" in res.output


def test_start_timeout_fails(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_daemon(monkeypatch, pid=1, alive=False)
    res = runner.invoke(app, ["cockpit", "start", "--no-open", "--port", "9192"])
    assert res.exit_code == 1
    # Un démarrage raté ne laisse aucun état de démon. On vérifie l'absence de
    # ces clés-là, et non un fichier vide : `selected_project` partage le même
    # fichier et peut légitimement y avoir été posé par une sélection
    # antérieure, sans rien dire du démon.
    state = cmd_cockpit._read_state() or {}
    assert "pid" not in state
    assert "port" not in state
    assert "url" not in state


def test_serve_port_in_use(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(addr: object, handler: object) -> None:
        raise OSError("address already in use")

    monkeypatch.setattr(cmd_cockpit, "ThreadingHTTPServer", _boom)
    res = runner.invoke(app, ["cockpit", "serve", "--no-open", "--no-refresh", "--port", "0"])
    assert res.exit_code == 1


class _FakeProc:
    def __init__(self, returncode: int, stderr: str = "", stdout: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout


def test_refresh_generates_when_project_registered(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _project(tmp_path, "delta")
    runner.invoke(app, ["cockpit", "add", str(proj)])
    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(0))
    res = runner.invoke(app, ["cockpit", "refresh"])
    assert res.exit_code == 0
    assert "régénérées" in res.output


def _spy_gen(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Les appels à ``gen-site-data.py``, sans les lancer."""
    ran: list[list[str]] = []

    def _run(cmd: list[str], *a: Any, **k: Any) -> _FakeProc:
        ran.extend([cmd] if any("gen-site-data" in str(part) for part in cmd) else [])
        return _FakeProc(0)

    monkeypatch.setattr(cmd_cockpit.subprocess, "run", _run)
    return ran


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["cockpit", "start", "--no-open"], 0),
        (["cockpit", "serve", "--no-open"], 0),
        (["serve", "--no-open"], 0),
        (["cockpit", "serve", "--no-open", "--refresh"], 1),
        (["cockpit", "serve", "--no-open", "--with-tests"], 1),
        (["cockpit", "start", "--no-open", "--with-tests"], 1),
    ],
)
def test_les_donnees_ne_se_generent_qu_a_la_demande(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], expected: int
) -> None:
    runner.invoke(app, ["cockpit", "add", str(_project(tmp_path, "vivant"))])
    ran = _spy_gen(monkeypatch)
    _mock_daemon(monkeypatch)
    monkeypatch.setattr(cmd_cockpit, "ThreadingHTTPServer", _FakeHTTPD)
    monkeypatch.setattr(cmd_cockpit, "_sync_site", lambda serve_dir: None)

    res = runner.invoke(app, argv)

    assert res.exit_code == 0, res.output
    assert len(ran) == expected


def test_list_signale_les_chemins_disparus(runner: CliRunner, tmp_path: Path) -> None:
    project_registry.save_registry([{"name": "fantome", "path": str(tmp_path / "disparu"), "slug": "fantome"}])

    res = runner.invoke(app, ["cockpit", "list"])

    assert "1 entrée(s) ignorée(s), chemin disparu" in res.output
    assert "prune" in res.output


def test_un_projet_inscrit_pendant_que_le_cockpit_tourne_sort_de_api_projects(tmp_path: Path) -> None:
    """``grimoire start`` compte là-dessus : il ne régénère rien pour un nouveau projet."""
    handler = partial(cmd_cockpit._CockpitHandler, directory=str(tmp_path))
    httpd = cmd_cockpit.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/projects"

    def _paths() -> list[str]:
        with urlopen(url, timeout=10) as said:  # noqa: S310 - boucle locale
            return [p["path"] for p in json.load(said)["projects"]]

    try:
        assert _paths() == []
        project = _project(tmp_path, "nouveau")
        project_registry.register_project(project)
        assert _paths() == [str(project)]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_refresh_signale_les_chemins_morts_sans_toucher_au_registre(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#340 : un chemin disparu est signalé, jamais retiré d'office.

    Un chemin absent n'est pas toujours mort — disque débranché, montage réseau
    tombé. Retirer l'entrée à la place de l'utilisateur perdrait sa
    configuration sans qu'il l'ait demandé ; `prune` reste son geste.
    """
    proj = _project(tmp_path, "vivant")
    runner.invoke(app, ["cockpit", "add", str(proj)])
    ghost = tmp_path / "disparu"
    projects = project_registry.load_registry()
    projects.append({"name": "fantome", "path": str(ghost), "slug": "fantome"})
    project_registry.save_registry(projects)

    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(0))
    res = runner.invoke(app, ["cockpit", "refresh"])

    assert res.exit_code == 0
    assert "1 entrée(s) ignorée(s), chemin disparu" in res.output
    assert "prune" in res.output
    remaining = project_registry.load_registry()
    assert sorted(p["slug"] for p in remaining) == ["fantome", "vivant"]


def test_generate_data_warns_on_subprocess_failure(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _project(tmp_path, "epsilon")
    runner.invoke(app, ["cockpit", "add", str(proj)])
    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(1, "trace\nlast error line"))
    res = runner.invoke(app, ["cockpit", "refresh"])
    assert res.exit_code == 0  # partial generation is non-fatal


def test_resolve_project_path(tmp_path: Path) -> None:
    proj = _project(tmp_path, "zeta")
    project_registry.save_registry([{"name": "Zeta", "path": str(proj), "slug": "zeta"}])
    assert cmd_cockpit._resolve_project_path("zeta") == proj
    assert cmd_cockpit._resolve_project_path("") == proj  # empty → first
    assert cmd_cockpit._resolve_project_path("unknown") is None


def test_register_project_helper(tmp_path: Path) -> None:
    proj = _project(tmp_path, "reg")
    assert cmd_cockpit.register_project(proj, "Reg") == "reg"
    assert cmd_cockpit.register_project(proj) is None  # idempotent
    assert cmd_cockpit.register_project(tmp_path / "nope") is None  # not a directory


def test_register_project_slug_collision(tmp_path: Path) -> None:
    a = _project(tmp_path, "a")
    b = _project(tmp_path, "b")
    cmd_cockpit.register_project(a, "Same")
    assert cmd_cockpit.register_project(b, "Same") == "same-2"


def test_init_hook_registers_project(tmp_path: Path) -> None:
    from grimoire.cli import cmd_init

    proj = _project(tmp_path, "fromsetup")
    cmd_init._maybe_register_cockpit(proj, "From Setup", "text")
    assert "from-setup" in [p["slug"] for p in project_registry.load_registry()]


def test_init_hook_opt_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.cli import cmd_init

    monkeypatch.setenv("GRIMOIRE_NO_COCKPIT", "1")
    cmd_init._maybe_register_cockpit(_project(tmp_path, "skip"), "Skip", "text")
    assert project_registry.load_registry() == []


def _post_path(port: int, path: str, payload: dict[str, Any]) -> int:
    """POST brut sur un chemin arbitraire — la query string comprise."""
    return _cockpit_http.post(port, path, payload, timeout=5)[0]


def _post_api(port: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return _cockpit_http.post(port, "/api/memory", payload, timeout=5)


@pytest.fixture
def api_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    proj = _project(tmp_path, "served")
    project_registry.save_registry([{"name": "Served", "path": str(proj), "slug": "served"}])
    # Les mutations mémoire n'agissent que sur le projet servi (P02).
    monkeypatch.setattr(cmd_cockpit, "_OPENING_SLUG", "served")
    monkeypatch.setattr(cmd_cockpit, "_OPENING_PATH", proj.resolve())
    httpd = cmd_cockpit.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(cmd_cockpit._CockpitHandler, directory=str(tmp_path))
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def test_api_dispatches_allowlisted_action(
    api_server: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    def _fake_invoke(proot: Path, argv: list[str]) -> cmd_cockpit._CliResult:
        captured["argv"] = argv
        captured["proot"] = proot
        return cmd_cockpit._CliResult(0, '{"backend": "qdrant"}', "")

    monkeypatch.setattr(cmd_cockpit, "_invoke_memory_cli", _fake_invoke)
    status, body = _post_api(api_server, {"action": "status", "project": "served"})
    assert status == 200
    assert body["ok"] is True
    assert "qdrant" in body["stdout"]
    assert "status" in captured["argv"]
    assert captured["proot"].name == "served"


def test_api_rejects_unknown_action(api_server: int) -> None:
    status, body = _post_api(api_server, {"action": "rm -rf", "project": "served"})
    assert status == 400
    assert body["ok"] is False


def test_api_search_requires_query(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(0))
    status, _ = _post_api(api_server, {"action": "search", "project": "served", "query": ""})
    assert status == 400


def test_api_unknown_project(api_server: int) -> None:
    status, _ = _post_api(api_server, {"action": "status", "project": "ghost"})
    assert status == 400


def test_api_mutation_requires_confirm(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(0))
    status, body = _post_api(api_server, {"action": "gc", "project": "served"})
    assert status == 403
    assert body["ok"] is False


def test_api_gc_runs_with_confirm(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_invoke(proot: Path, argv: list[str]) -> cmd_cockpit._CliResult:
        captured["argv"] = argv
        return cmd_cockpit._CliResult(0, '{"consolidated": 3}', "")

    monkeypatch.setattr(cmd_cockpit, "_invoke_memory_cli", _fake_invoke)
    status, body = _post_api(api_server, {"action": "gc", "project": "served", "confirm": True})
    assert status == 200
    assert body["ok"] is True and body["mutation"] is True
    assert captured["argv"][-1] == "gc"


def test_api_delete_requires_id(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_cockpit.subprocess, "run", lambda *a, **k: _FakeProc(0))
    status, _ = _post_api(api_server, {"action": "delete", "project": "served", "confirm": True})
    assert status == 400


def test_api_delete_dispatches_id_with_yes(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_invoke(proot: Path, argv: list[str]) -> cmd_cockpit._CliResult:
        captured["cmd"] = argv
        return cmd_cockpit._CliResult(0, '{"deleted": true}', "")

    monkeypatch.setattr(cmd_cockpit, "_invoke_memory_cli", _fake_invoke)
    status, body = _post_api(
        api_server, {"action": "delete", "project": "served", "confirm": True, "id": "dec-03"}
    )
    assert status == 200
    assert body["ok"] is True
    # Les valeurs de la requête passent après ``--`` (cf. _is_plain_argument).
    assert captured["cmd"][-4:] == ["delete", "--yes", "--", "dec-03"]


def test_api_sync_maps_to_gate_with_confirm(api_server: int, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_invoke(proot: Path, argv: list[str]) -> cmd_cockpit._CliResult:
        captured["cmd"] = argv
        return cmd_cockpit._CliResult(0, '{"synced": true}', "")

    monkeypatch.setattr(cmd_cockpit, "_invoke_memory_cli", _fake_invoke)
    status, body = _post_api(api_server, {"action": "sync", "project": "served", "confirm": True})
    assert status == 200
    assert body["ok"] is True and body["mutation"] is True
    assert captured["cmd"][-3:] == ["gate", "--sync", "--soft"]


def test_api_sync_requires_confirm(api_server: int) -> None:
    status, _ = _post_api(api_server, {"action": "sync", "project": "served"})
    assert status == 403


def test_api_404_on_other_path(api_server: int) -> None:
    status, _ = _cockpit_http.post(api_server, "/api/other", timeout=5)

    assert status == 404


def test_sync_site_copies_kit_layers_but_never_the_vitrine_snapshot(tmp_path: Path) -> None:
    serve = tmp_path / "serve"

    cmd_cockpit._sync_site(serve)
    assert (serve / "forge-nav.js").is_file()
    # Références du kit : identiques pour tout le monde, aucune donnée projet.
    assert (serve / "data" / "catalogue-export.json").is_file()
    # Instantané de la vitrine : projets inventés, chiffres d'un autre dépôt.
    for layer in ("projects.json", "memory.json", "observatory.json", "taskboard.json"):
        assert not (serve / "data" / layer).exists(), f"{layer} amorcé depuis la vitrine"
    assert not (serve / "data" / "projects").exists()


def test_sync_site_preserves_generated_data(tmp_path: Path) -> None:
    """``_generate_data`` est propriétaire de ``data/`` : une resync ne l'écrase pas."""
    serve = tmp_path / "serve"
    cmd_cockpit._sync_site(serve)
    sentinel = serve / "data" / "projects.json"
    sentinel.write_text('{"generated": true}', encoding="utf-8")
    cmd_cockpit._sync_site(serve)
    assert json.loads(sentinel.read_text(encoding="utf-8")) == {"generated": True}


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/memory", {}),
        ("/api/projects/select", {"slug": "served"}),
        ("/api/projects/add", {}),
        ("/api/projects/scan", {}),
    ],
)
def test_post_routes_survivent_a_une_query_string(
    api_server: int, path: str, payload: dict[str, Any]
) -> None:
    """Une route POST reste joignable quand l'URL porte `?project=<slug>`.

    L'interface ajoute ce paramètre à *toute* requête dès qu'un projet est
    sélectionné, POST comprises. `do_POST` comparait le chemin brut à des
    chemins exacts : plus aucune route ne correspondait, et l'intégralité des
    écritures du cockpit répondait 404 — sans qu'aucun test existant ne le
    voie, faute d'en émettre une avec query string.

    Le verdict retenu est « pas 404 » plutôt que « 200 » : ces routes refusent
    légitimement une charge incomplète, et c'est l'injoignabilité qu'on garde
    ici, pas leur logique métier.
    """
    assert _post_path(api_server, f"{path}?project=served", payload) != 404
