"""Garde d'origine et de type de contenu des écritures — atelier et cockpit.

Le contrôle d'hôte ferme le rebinding DNS ; il ne dit rien d'une page tierce
ouverte dans le navigateur de l'utilisateur, qui peut émettre un ``POST``
« simple » (``text/plain``, sans préflight) vers la loopback. Ces tests jouent
cette requête contre un vrai serveur HTTP, pour CHAQUE route d'écriture, sur les
deux hôtes : elle doit être refusée avant toute lecture du corps, et rien ne doit
être écrit sur le disque.

Un test d'énumération échoue si une route d'écriture est ajoutée à l'un des
deux hôtes sans passer par la garde commune.
"""

from __future__ import annotations

import http.client
import inspect
import json
import re
import threading
from collections.abc import Iterator
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from grimoire.cli import cmd_cockpit
from grimoire.tools import forge_http, project_registry
from grimoire.tools.forge_server import ForgeAPI, make_handler
from grimoire.tools.workspace_routes import POST_ROUTES, PREFIX, TASK_ACTIONS

ROOT = Path(__file__).resolve().parents[2]

# ── Routes d'écriture, une requête concrète par route ──────────────────────

#: Littéraux de ``do_POST`` (cockpit) → chemins concrets joués.
COCKPIT_LITERALS: dict[str, list[str]] = {
    "/api/projects/select": ["/api/projects/select"],
    "/api/projects/update": ["/api/projects/update"],
    "/api/projects/add": ["/api/projects/add"],
    "/api/projects/scan": ["/api/projects/scan"],
    "/api/projects/remove": ["/api/projects/remove"],
    "/api/projects/prune": ["/api/projects/prune"],
    "/api/projects/create": ["/api/projects/create"],
    "/api/setup": ["/api/setup"],
    "/api/setup/plan": ["/api/setup/plan"],
    "/api/blueprints/": [
        "/api/blueprints/x/compile",
        "/api/blueprints/x/validate",
        "/api/blueprints/x/simulate",
    ],
    "/api/memory": ["/api/memory"],
}

#: Littéraux de ``do_POST`` (atelier) → chemins concrets joués.
ATELIER_LITERALS: dict[str, list[str]] = {
    "/api/extensions/add": ["/api/extensions/add"],
    "/api/extensions/remove": ["/api/extensions/remove"],
    "/api/setup": ["/api/setup"],
    "/api/setup/plan": ["/api/setup/plan"],
    "/api/projects/select": ["/api/projects/select"],
    "/api/projects/add": ["/api/projects/add"],
    "/api/projects/scan": ["/api/projects/scan"],
    "/api/data/refresh": ["/api/data/refresh"],
    "/api/projects/update": ["/api/projects/update"],
    "/api/features/": ["/api/features/stigmergy-hooks"],
    "/api/blueprints/": [
        "/api/blueprints/x/compile",
        "/api/blueprints/x/validate",
        "/api/blueprints/x/simulate",
    ],
}


def _workspace_paths() -> list[str]:
    """Toute la table de la vue de travail, lue depuis le code et non recopiée."""
    paths = list(POST_ROUTES)
    paths += [f"{PREFIX}tasks/T-1/{a}" for a in TASK_ACTIONS]
    paths += [f"{PREFIX}portfolio/tasks/T-1/{a}" for a in TASK_ACTIONS]
    paths += [
        f"{PREFIX}agents/amelia/fields",
        f"{PREFIX}agents/amelia/skill",
        f"{PREFIX}proposals/p/accept",
        f"{PREFIX}proposals/p/reject",
    ]
    paths += [f"{PREFIX}data/actions/x/{verb}" for verb in ("plan", "apply", "rollback")]
    chantiers = f"{PREFIX}atelier/chantiers"
    paths += [chantiers, f"{chantiers}/c/suggestions/s", f"{chantiers}/c/comments/k"]
    paths += [
        f"{chantiers}/c/{part}"
        for part in ("suggestions", "comments", "assistant", "decoupage", "restore", "conversation")
    ]
    return paths


def _flat(table: dict[str, list[str]]) -> list[str]:
    return [p for paths in table.values() for p in paths] + _workspace_paths()


COCKPIT_POSTS = _flat(COCKPIT_LITERALS)
ATELIER_POSTS = _flat(ATELIER_LITERALS)

#: Les écritures de la page « Modèles autorisés » (épique #1477, lot B1) : nommées ici en plus de l'énumération
#: automatique, pour qu'une route retirée de la table ne sorte pas silencieusement de la matrice.
DIRECT_USE_POSTS = [
    f"{PREFIX}providers/direct-use",
    f"{PREFIX}providers/direct-use/verify",
    f"{PREFIX}providers/direct-use/verify-remote",
]


def test_direct_use_writes_are_in_both_host_matrices() -> None:
    for path in DIRECT_USE_POSTS:
        assert path in COCKPIT_POSTS, path
        assert path in ATELIER_POSTS, path

# ── Serveurs ───────────────────────────────────────────────────────────────


class Host:
    def __init__(self, httpd: ThreadingHTTPServer, root: Path, slug: str, watched: Path) -> None:
        self.httpd = httpd
        self.port: int = httpd.server_address[1]
        self.root = root
        self.slug = slug
        self.watched = watched

    def request(self, method: str, path: str, body: bytes | None, headers: dict[str, str]) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            resp.read()
            return resp.status
        finally:
            conn.close()

    def snapshot(self) -> dict[str, tuple[int, int]]:
        # Le journal de la garde (ADR-008 D3) grossit à CHAQUE verdict, refus
        # compris : c'est la seule écriture attendue d'une requête refusée.
        return {
            str(p): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(self.watched.rglob("*"))
            if p.is_file() and p.name != "write-guard.jsonl"
        }

    def journal_lines(self) -> list[dict[str, Any]]:
        lines: list[dict[str, Any]] = []
        for p in sorted(self.watched.rglob("write-guard.jsonl")):
            lines += [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
        return lines

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "home"
    (project / ".git").mkdir(parents=True)
    (project / "_grimoire" / "blueprints").mkdir(parents=True)
    (project / "_grimoire" / "overrides").mkdir(parents=True)
    return project


@pytest.fixture
def cockpit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Host]:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "ck"))
    project = _project(tmp_path)
    slug = project_registry.register_project(project)
    monkeypatch.setattr(cmd_cockpit, "_OPENING_SLUG", slug)
    project_registry.set_selected_slug(slug)
    serve_dir = tmp_path / "serve"
    (serve_dir / "data").mkdir(parents=True)
    handler = partial(cmd_cockpit._CockpitHandler, directory=str(serve_dir))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield Host(httpd, project, slug, tmp_path)
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def atelier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Host]:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "ck"))
    project = _project(tmp_path)
    slug = project_registry.register_project(project)
    api = ForgeAPI(project, ROOT, ROOT / "web")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield Host(httpd, project, slug, tmp_path)
    finally:
        httpd.shutdown()
        httpd.server_close()


BODY = json.dumps({"slug": "x", "path": "/tmp/x", "text": "t", "confirm": True}).encode()
JSON = {"Content-Type": "application/json"}
EVIL = "https://evil.example"

#: Requêtes qu'une page tierce sait émettre, avec ce qui les trahit.
HOSTILE: dict[str, dict[str, str]] = {
    "simple-text-plain": {"Content-Type": "text/plain", "Origin": EVIL},
    "simple-form-urlencoded": {"Content-Type": "application/x-www-form-urlencoded", "Origin": EVIL},
    "json-foreign-origin": {**JSON, "Origin": EVIL},
    "json-null-origin": {**JSON, "Origin": "null"},
    "json-cross-site-fetch-metadata": {**JSON, "Sec-Fetch-Site": "cross-site"},
    "json-same-site-fetch-metadata": {**JSON, "Sec-Fetch-Site": "same-site"},
    "text-plain-null-origin": {"Content-Type": "text/plain", "Origin": "null"},
    "no-content-type": {"Origin": EVIL},
}


def _assert_refused(host: Host, method: str, path: str, headers: dict[str, str], label: str) -> None:
    before = host.snapshot()
    code = host.request(method, f"{path}?project={host.slug}", BODY, headers)
    assert code in (403, 415), f"{method} {path} [{label}] a répondu {code}"
    assert host.snapshot() == before, f"{method} {path} [{label}] a écrit sur le disque"



# ── 1. Toutes les routes d'écriture refusent la requête tierce ─────────────


@pytest.mark.parametrize("path", COCKPIT_POSTS)
def test_every_cockpit_post_refuses_a_foreign_page(cockpit: Host, path: str) -> None:
    for label, headers in HOSTILE.items():
        _assert_refused(cockpit, "POST", path, headers, label)


def test_the_cockpit_put_refuses_a_foreign_page(cockpit: Host) -> None:
    for label, headers in HOSTILE.items():
        _assert_refused(cockpit, "PUT", "/api/blueprints/x", headers, label)


@pytest.mark.parametrize("path", ATELIER_POSTS)
def test_every_atelier_post_refuses_a_foreign_page(atelier: Host, path: str) -> None:
    for label, headers in HOSTILE.items():
        _assert_refused(atelier, "POST", path, headers, label)


def test_the_atelier_put_refuses_a_foreign_page(atelier: Host) -> None:
    for label, headers in HOSTILE.items():
        _assert_refused(atelier, "PUT", "/api/blueprints/x", headers, label)


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_origin_must_match_the_port_not_only_the_hostname(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """Un autre service local (autre port) n'est pas l'interface de ce serveur."""
    host: Host = request.getfixturevalue(fixture_name)
    other = host.port + 1 if host.port < 65535 else host.port - 1
    for origin in (
        f"http://127.0.0.1:{other}",
        f"http://localhost:{other}",
        f"https://127.0.0.1:{host.port}",
        "http://127.0.0.1",
        f"http://evil.example:{host.port}",
    ):
        _assert_refused(host, "POST", "/api/projects/select", {**JSON, "Origin": origin}, origin)


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_a_json_body_is_required_even_from_the_same_origin(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    host: Host = request.getfixturevalue(fixture_name)
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        code = host.request(
            "POST", "/api/projects/select", BODY, {"Content-Type": ctype, "Origin": host.origin}
        )
        assert code == 415, f"{ctype} accepté"
    assert host.request("POST", "/api/projects/select", BODY, {"Origin": host.origin}) == 415


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
@pytest.mark.parametrize(
    "body", [b"[]", b"null", b"{", b"[" * 200_000 + b"]" * 200_000], ids=["liste", "nul", "illisible", "trop-imbrique"]
)
def test_a_body_that_is_not_an_object_is_refused_with_an_answer(
    fixture_name: str, body: bytes, request: pytest.FixtureRequest
) -> None:
    """Sur chaque route d'écriture : la page lisait une connexion coupée, sans savoir si l'écriture était passée."""
    host: Host = request.getfixturevalue(fixture_name)
    routes = [("POST", path) for path in (COCKPIT_POSTS if fixture_name == "cockpit" else ATELIER_POSTS)]
    routes += [("PUT", "/api/blueprints/x"), ("PUT", "/api/workspace/atelier/chantiers/c/blocs/b")]
    before = host.snapshot()
    answers = {
        f"{method} {path}": host.request(method, f"{path}?project={host.slug}", body, {**JSON, "Origin": host.origin})
        for method, path in routes
    }
    assert {route: code for route, code in answers.items() if code != 400} == {}
    assert host.snapshot() == before


# ── 2. L'interface légitime continue de passer ─────────────────────────────


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_product_pages_still_pass(fixture_name: str, request: pytest.FixtureRequest) -> None:
    host: Host = request.getfixturevalue(fixture_name)
    ok_body = json.dumps({"slug": host.slug}).encode()
    variants = [
        {**JSON},  # outil local, curl, tests
        {**JSON, "Origin": host.origin},
        {**JSON, "Origin": f"http://localhost:{host.port}"},
        {**JSON, "Origin": host.origin, "Sec-Fetch-Site": "same-origin"},
        {"Content-Type": "application/json; charset=utf-8", "Origin": host.origin},
        {**JSON, "Sec-Fetch-Site": "none"},
    ]
    for headers in variants:
        code = host.request("POST", "/api/projects/select", ok_body, headers)
        assert code == 200, f"{headers} refusé ({code})"


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_a_bodyless_post_from_the_same_origin_passes_the_guard(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """Le type de contenu ne se réclame que d'un corps : ``refresh`` part sans."""
    host: Host = request.getfixturevalue(fixture_name)
    code = host.request("POST", "/api/projects/scan", None, {"Origin": host.origin})
    assert code not in (403, 415)


# ── 3. Aucune route d'écriture sans garde ──────────────────────────────────


def _literals(func: Any) -> set[str]:
    return set(re.findall(r'"(/api/[^"]*)"', inspect.getsource(func)))


def test_every_cockpit_post_literal_is_covered_by_the_matrix() -> None:
    """Une route ajoutée à ``do_POST`` sans ligne dans ``COCKPIT_LITERALS`` échoue ici."""
    from grimoire.tools.cockpit_registry_routes import REGISTRY_ROUTES

    seen = (_literals(cmd_cockpit._CockpitHandler.do_POST) | set(REGISTRY_ROUTES)) - {"/api/"}
    assert seen <= set(COCKPIT_LITERALS), f"route non couverte : {sorted(seen - set(COCKPIT_LITERALS))}"


def test_every_atelier_post_literal_is_covered_by_the_matrix() -> None:
    handler = make_handler(ForgeAPI.__new__(ForgeAPI))
    seen = _literals(handler.do_POST) - {"/api/"}
    assert seen <= set(ATELIER_LITERALS), f"route non couverte : {sorted(seen - set(ATELIER_LITERALS))}"


def test_no_unguarded_write_method_exists() -> None:
    """Toute méthode d'écriture HTTP ajoutée à un hôte doit être listée ici,
    donc testée par la matrice ci-dessus, et appeler la garde commune."""
    allowed = {"do_GET", "do_HEAD", "do_POST", "do_PUT"}
    atelier = make_handler(ForgeAPI.__new__(ForgeAPI))
    for cls in (cmd_cockpit._CockpitHandler, atelier):
        methods = {n for n in dir(cls) if n.startswith("do_")}
        assert methods <= allowed, f"{cls.__name__} : méthode non couverte {sorted(methods - allowed)}"
        for name in ("do_POST", "do_PUT"):
            source = inspect.getsource(getattr(cls, name))
            assert "_guard_mutation()" in source, f"{cls.__name__}.{name} n'appelle pas la garde"


def test_both_hosts_share_one_guard() -> None:
    """Deux copies de la règle divergeraient : c'est ce qui a laissé le cockpit ouvert."""
    from grimoire.tools import request_guard, workspace_write_guard

    assert hasattr(request_guard, "check_mutation")
    assert hasattr(workspace_write_guard, "guard_write")
    for module in (forge_http, cmd_cockpit):
        source = inspect.getsource(module)
        assert "request_guard" in source, f"{module.__name__} ne l'utilise pas"
        assert "guard_write" in source, f"{module.__name__} ne passe pas par la garde commune"


# ── 4. Chaque verdict est journalisé (ADR-008 D3) ──────────────────────────


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_a_refused_write_is_journaled(fixture_name: str, request: pytest.FixtureRequest) -> None:
    host: Host = request.getfixturevalue(fixture_name)
    host.request("POST", "/api/projects/select", BODY, {**JSON, "Origin": EVIL})
    lines = host.journal_lines()
    assert lines, "aucune ligne de journal pour une écriture refusée"
    last = lines[-1]
    assert last["verdict"] == "refusée"
    assert last["route"] == "/api/projects/select"
    assert last["method"] == "POST"
    assert last["code"] == 403
    assert last["reason"]
    assert last["ts"]


@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_an_accepted_write_is_journaled_by_append(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    host: Host = request.getfixturevalue(fixture_name)
    ok_body = json.dumps({"slug": host.slug}).encode()
    before = len(host.journal_lines())
    assert host.request("POST", "/api/projects/select", ok_body, {**JSON}) == 200
    assert host.request("POST", "/api/projects/select", ok_body, {**JSON}) == 200
    lines = host.journal_lines()
    assert len(lines) == before + 2, "le journal n'est pas en ajout seul"
    assert all(x["verdict"] == "acceptée" for x in lines[before:])


# ── 5. La route de décision de l'Atelier (suggestions) : seule la page décide ──────────────────────────────


def _armed_suggestion(host: Host) -> tuple[str, Path, str]:
    """Un chantier avec une suggestion en attente ; rend (id, fichier de phase, chemin de la route de décision)."""
    from grimoire.core.chantiers import new_chantier
    from grimoire.tools import workspace_atelier as wa
    from grimoire.tools import workspace_atelier_suggestions as sugg

    (host.root / "project-context.yaml").write_text("project:\n  name: demo\n", encoding="utf-8")
    wa.set_atelier(host.root, True)
    new_chantier(host.root, "Un")
    phase = host.root / "_grimoire" / "cadrage" / "un" / "02-brainstorm.md"
    phase.write_text(phase.read_text(encoding="utf-8") + "\n- Une piste\n", encoding="utf-8", newline="\n")
    block = next(b for p in wa.document(host.root, "un")["phases"] for b in p["blocks"] if b["text"] == "- Une piste")
    made = sugg.deposit(host.root, "un", {"block_id": block["id"], "texte": "- Une piste, par l'agent"})["suggestion"]
    return str(made["id"]), phase, f"/api/workspace/atelier/chantiers/un/suggestions/{made['id']}"


@pytest.mark.no_session_token  # le conftest pose sinon le jeton sur toute écriture : ici on prouve le refus sans lui
@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_atelier_decision_route_refuses_everything_but_the_page(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """Sans jeton, avec un faux, depuis une origine tierce, hors JSON, par PUT ou par GET : rien n'est écrit."""
    from grimoire.core import atelier_suggestions as store
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    host: Host = request.getfixturevalue(fixture_name)
    sid, phase, route = _armed_suggestion(host)
    token = {SESSION_HEADER: session_token()}
    accept = json.dumps({"decision": "accept"}).encode()
    before_phase = phase.read_bytes()
    before = host.snapshot()
    url = f"{route}?project={host.slug}"
    attempts = {
        "POST sans jeton": ("POST", JSON, accept),
        "POST jeton faux": ("POST", {**JSON, SESSION_HEADER: "pas-le-bon"}, accept),
        "POST origine tierce": ("POST", {**JSON, **token, "Origin": EVIL}, accept),
        "POST fetch inter-sites": ("POST", {**JSON, **token, "Sec-Fetch-Site": "cross-site"}, accept),
        "POST hors JSON": ("POST", {"Content-Type": "text/plain", **token}, accept),
        "PUT": ("PUT", {**JSON, **token}, accept),
        "GET": ("GET", {}, None),
    }
    for label, (method, headers, body) in attempts.items():
        code = host.request(method, url, body, headers)
        assert code in (400, 403, 404, 405, 415, 501), f"{label} a répondu {code}"
        assert phase.read_bytes() == before_phase, f"{label} a écrit dans la phase"
    assert host.snapshot() == before
    assert [s.etat for s in store.load(phase.parent)] == ["proposee"]
    # Et la page, elle, décide : même requête avec le jeton valide.
    assert host.request("POST", url, accept, {**JSON, **token}) == 200
    assert b"- Une piste, par l'agent" in phase.read_bytes()
    assert [s.etat for s in store.load(phase.parent)] == ["acceptee"]
    assert sid


def test_atelier_writes_leave_their_governed_trace(atelier: Host) -> None:
    """Décision, dépôt et création de chantier passent par le journal des mutations, comme toute écriture de la vue."""
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    _sid, phase, route = _armed_suggestion(atelier)
    headers = {**JSON, SESSION_HEADER: session_token()}
    assert atelier.request("POST", route, json.dumps({"decision": "accept"}).encode(), headers) == 200
    assert atelier.request("POST", "/api/workspace/atelier/chantiers", json.dumps({"titre": "Deux"}).encode(), headers) == 200
    journal = atelier.root / "_grimoire-runtime-output" / "hook-runtime" / "serve-mutations.jsonl"
    entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    routes = [e["route"] for e in entries if e["action"] == "workspace.post"]
    assert any(r.startswith("atelier/chantiers/un/suggestions/sug-") for r in routes), routes
    assert "atelier/chantiers" in routes
    assert phase.read_bytes()


def _armed_comment(host: Host) -> tuple[str, Path, str]:
    """Un chantier avec un fil ouvert ; rend (id, magasin des commentaires, chemin de la route du fil)."""
    from grimoire.tools import workspace_atelier as wa
    from grimoire.tools import workspace_atelier_comments as com

    _sid, phase, _route = _armed_suggestion(host)
    block = next(b for p in wa.document(host.root, "un")["phases"] for b in p["blocks"] if b["text"] == "- Une piste")
    made = com.create(host.root, "un", {"block_id": block["id"], "texte": "Une question"}, "humain")["comment"]
    return str(made["id"]), phase.parent / "comments.json", f"/api/workspace/atelier/chantiers/un/comments/{made['id']}"


@pytest.mark.no_session_token
@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_atelier_comment_routes_refuse_everything_but_the_page(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """Résoudre, répondre, supprimer et commenter : sans jeton, avec un faux, d'une origine tierce, hors JSON, par PUT ou GET."""
    from grimoire.core import atelier_comments as store
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    host: Host = request.getfixturevalue(fixture_name)
    cid, saved, route = _armed_comment(host)
    token = {SESSION_HEADER: session_token()}
    before_store = saved.read_bytes()
    before = host.snapshot()
    for target, body in (
        (route, json.dumps({"action": "resolve"}).encode()),
        (route, json.dumps({"action": "delete"}).encode()),
        (route, json.dumps({"action": "reply", "texte": "x"}).encode()),
        (route, json.dumps({"action": "attach", "block_id": "brainstorm.x"}).encode()),
        (route.rsplit("/", 1)[0], json.dumps({"block_id": "brainstorm.x", "texte": "x"}).encode()),
    ):
        url = f"{target}?project={host.slug}"
        attempts = {
            "POST sans jeton": ("POST", JSON, body),
            "POST jeton faux": ("POST", {**JSON, SESSION_HEADER: "pas-le-bon"}, body),
            "POST origine tierce": ("POST", {**JSON, **token, "Origin": EVIL}, body),
            "POST fetch inter-sites": ("POST", {**JSON, **token, "Sec-Fetch-Site": "cross-site"}, body),
            "POST hors JSON": ("POST", {"Content-Type": "text/plain", **token}, body),
            "PUT": ("PUT", {**JSON, **token}, body),
        }
        for label, (method, headers, payload) in attempts.items():
            code = host.request(method, url, payload, headers)
            assert code in (400, 403, 404, 405, 415, 501), f"{label} a répondu {code}"
            assert saved.read_bytes() == before_store, f"{label} a écrit dans les commentaires"
    assert host.snapshot() == before
    assert [c.etat for c in store.load(saved.parent)] == ["ouvert"]
    # Et la page, elle, tranche : même requête avec le jeton valide.
    assert host.request("POST", f"{route}?project={host.slug}", json.dumps({"action": "resolve"}).encode(), {**JSON, **token}) == 200
    assert [c.etat for c in store.load(saved.parent)] == ["resolu"]
    assert cid


def test_atelier_comment_writes_leave_their_governed_trace(atelier: Host) -> None:
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    cid, _saved, route = _armed_comment(atelier)
    headers = {**JSON, SESSION_HEADER: session_token()}
    assert atelier.request("POST", route, json.dumps({"action": "resolve"}).encode(), headers) == 200
    journal = atelier.root / "_grimoire-runtime-output" / "hook-runtime" / "serve-mutations.jsonl"
    entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    routes = [e["route"] for e in entries if e["action"] == "workspace.post"]
    assert f"atelier/chantiers/un/comments/{cid}" in routes, routes


@pytest.mark.no_session_token
def test_the_atelier_split_is_guarded_and_leaves_its_governed_trace(atelier: Host) -> None:
    """« Valider et découper » : refusé sans le jeton de la page, journalisé avec lui, et aucune route ne valide."""
    from grimoire.core.cadrage import CADRAGE_DIR
    from grimoire.core.chantiers import new_chantier
    from grimoire.tools import workspace_atelier as wa
    from grimoire.tools import workspace_atelier_trace as live
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    (atelier.root / "project-context.yaml").write_text("project:\n  name: demo\n", encoding="utf-8")
    wa.set_atelier(atelier.root, True)
    made = new_chantier(atelier.root, "Deux")
    (atelier.root / CADRAGE_DIR / made.slug / "04-exigences.md").write_text(
        "- REQ-001 (Could) : une idée\n  - `pytest tests/x.py`\n", encoding="utf-8"
    )
    route = f"/api/workspace/atelier/chantiers/{made.slug}/decoupage?project={atelier.slug}"
    digest = live.decoupage_preview(atelier.root, made.slug)["digest"]
    body = json.dumps({"confirm": True, "digest": digest}).encode()
    before = atelier.snapshot()
    assert atelier.request("POST", route, body, JSON) in (400, 403, 404)  # sans jeton
    assert atelier.snapshot() == before
    headers = {**JSON, SESSION_HEADER: session_token()}
    assert atelier.request("POST", route, body, headers) == 200
    valider = route.replace("/decoupage", "/exigences/REQ-001/valider")
    assert atelier.request("POST", valider, json.dumps({}).encode(), headers) in (400, 403, 404)
    journal = atelier.root / "_grimoire-runtime-output" / "hook-runtime" / "serve-mutations.jsonl"
    entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert f"atelier/chantiers/{made.slug}/decoupage" in [e["route"] for e in entries if e["action"] == "workspace.post"]


def _armed_restore(host: Host) -> tuple[Path, str, str, str]:
    """Un dépôt git réel, un chantier à deux versions du brief ; rend (brief, route, empreinte lue, première version)."""
    import os
    import subprocess

    from grimoire.core.chantiers import new_chantier
    from grimoire.tools import atelier_blocs
    from grimoire.tools import workspace_atelier as wa

    def git(*args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_AUTHOR_NAME": "A",
                    "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@x"})
        done = subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=host.root, capture_output=True, text=True,
                              check=True, env=env)
        return done.stdout.strip()

    (host.root / "project-context.yaml").write_text("project:\n  name: demo\n", encoding="utf-8")
    wa.set_atelier(host.root, True)
    made = new_chantier(host.root, "Trois")
    brief = host.root / "_grimoire" / "cadrage" / made.slug / "01-brief.md"
    git("init", "-q", "-b", "main")
    brief.write_text("# Brief\n\nPremière version.\n", encoding="utf-8", newline="\n")
    git("add", "--", str(brief.relative_to(host.root)))
    git("commit", "-q", "-m", "v1")
    first = git("rev-parse", "HEAD")
    brief.write_text("# Brief\n\nSeconde version.\n", encoding="utf-8", newline="\n")
    fp = atelier_blocs.fingerprint(brief.read_text(encoding="utf-8"))
    return brief, f"/api/workspace/atelier/chantiers/{made.slug}/restore", fp, first


@pytest.mark.no_session_token
@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_atelier_restore_route_refuses_everything_but_the_page(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """« Restaurer cette phase » : sans jeton, avec un faux, d'une origine tierce, hors JSON, par PUT ou GET : rien n'est écrit."""
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    host: Host = request.getfixturevalue(fixture_name)
    brief, route, fp, first = _armed_restore(host)
    token = {SESSION_HEADER: session_token()}
    body = json.dumps({"phase": "brief", "expected": fp, "version": first}).encode()
    before_brief = brief.read_bytes()
    before = host.snapshot()
    url = f"{route}?project={host.slug}"
    attempts = {
        "POST sans jeton": ("POST", JSON, body),
        "POST jeton faux": ("POST", {**JSON, SESSION_HEADER: "pas-le-bon"}, body),
        "POST origine tierce": ("POST", {**JSON, **token, "Origin": EVIL}, body),
        "POST fetch inter-sites": ("POST", {**JSON, **token, "Sec-Fetch-Site": "cross-site"}, body),
        "POST hors JSON": ("POST", {"Content-Type": "text/plain", **token}, body),
        "PUT": ("PUT", {**JSON, **token}, body),
        "GET": ("GET", {}, None),
    }
    for label, (method, headers, payload) in attempts.items():
        code = host.request(method, url, payload, headers)
        assert code in (400, 403, 404, 405, 415, 501), f"{label} a répondu {code}"
        assert brief.read_bytes() == before_brief, f"{label} a écrit dans la phase"
    assert host.snapshot() == before
    # Et la page, elle, restaure : même requête avec le jeton valide ; la trace gouvernée la nomme.
    assert host.request("POST", url, body, {**JSON, **token}) == 200
    assert brief.read_text(encoding="utf-8") == "# Brief\n\nPremière version.\n"
    if fixture_name == "atelier":
        journal = host.root / "_grimoire-runtime-output" / "hook-runtime" / "serve-mutations.jsonl"
        entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        assert route.removeprefix("/api/workspace/") in [e["route"] for e in entries if e["action"] == "workspace.post"]


# ── 6. La conversation de cadrage (épique #1477, lots A et E) : onze gestes, mêmes gardes que les écritures voisines ──────


def _armed_conversation(host: Host) -> tuple[Path, int, str]:
    """Un chantier au drapeau allumé, sa conversation démarrée ; rend (fichier, version vue, préfixe des routes)."""
    from grimoire.core import cadrage_interview as interview
    from grimoire.tools import workspace_atelier as wa

    _armed_suggestion(host)
    interview.interview_plan(host.root, "un", depth="standard")
    prefix = "/api/workspace/atelier/chantiers/un/conversation"
    started = wa.post(host.root, f"{prefix}/demarrer", {})
    return host.root / "_grimoire" / "cadrage" / "un" / "conversation.json", int(started["conversation"]["rev"]), prefix


def _conversation_gestures(rev: int) -> dict[str, dict[str, Any]]:
    """Chacune des routes d'écriture de la conversation, avec un corps valide : c'est ce qu'une page tierce tenterait."""
    return {
        "demarrer": {},
        "tour": {"rev": rev, "texte": "Les mainteneurs"},
        "elements/e1": {"rev": rev, "decision": "confirmer"},
        "pause": {"rev": rev},
        "terminer": {"rev": rev},
        "classer": {"rev": rev},
        "rouvrir": {"rev": rev},
        # Lot E : le document à la fin. Seule l'acceptation écrit dans un fichier de phase.
        "redaction/proposer": {"rev": rev, "rubrique": "brief/L'utilisateur"},
        "redaction/r1/accepter": {"rev": rev, "texte": "- Les mainteneurs"},
        "redaction/r1/ecarter": {"rev": rev},
        "redaction/r1/reprendre": {"rev": rev},
    }


@pytest.mark.no_session_token
@pytest.mark.parametrize("fixture_name", ["cockpit", "atelier"])
def test_the_atelier_conversation_routes_refuse_everything_but_the_page(
    fixture_name: str, request: pytest.FixtureRequest
) -> None:
    """Les onze gestes : sans jeton, avec un faux, d'une origine tierce, hors JSON, par PUT ou GET : rien n'est écrit."""
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    host: Host = request.getfixturevalue(fixture_name)
    saved, rev, prefix = _armed_conversation(host)
    token = {SESSION_HEADER: session_token()}
    before_file = saved.read_bytes()
    before_docs = {p.name: p.read_bytes() for p in saved.parent.glob("0*.md")}
    before = host.snapshot()
    for gesture, body in _conversation_gestures(rev).items():
        url = f"{prefix}/{gesture}?project={host.slug}"
        payload = json.dumps(body).encode()
        attempts = {
            "POST sans jeton": ("POST", JSON, payload),
            "POST jeton faux": ("POST", {**JSON, SESSION_HEADER: "pas-le-bon"}, payload),
            "POST origine tierce": ("POST", {**JSON, **token, "Origin": EVIL}, payload),
            "POST fetch inter-sites": ("POST", {**JSON, **token, "Sec-Fetch-Site": "cross-site"}, payload),
            "POST hors JSON": ("POST", {"Content-Type": "text/plain", **token}, payload),
            "PUT": ("PUT", {**JSON, **token}, payload),
        }
        for label, (method, headers, data) in attempts.items():
            code = host.request(method, url, data, headers)
            assert code in (400, 403, 404, 405, 415, 501), f"{gesture} [{label}] a répondu {code}"
            assert saved.read_bytes() == before_file, f"{gesture} [{label}] a écrit dans la conversation"
            assert {p.name: p.read_bytes() for p in saved.parent.glob("0*.md")} == before_docs
    assert host.snapshot() == before
    # Et la page, elle, parle : même requête avec le jeton valide ; la trace gouvernée la nomme.
    url = f"{prefix}/tour?project={host.slug}"
    body = json.dumps({"rev": rev, "texte": "Les mainteneurs"}).encode()
    assert host.request("POST", url, body, {**JSON, **token}) == 200
    assert saved.read_bytes() != before_file
    if fixture_name == "atelier":
        journal = host.root / "_grimoire-runtime-output" / "hook-runtime" / "serve-mutations.jsonl"
        entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        assert prefix.removeprefix("/api/workspace/") + "/tour" in [e["route"] for e in entries if e["action"] == "workspace.post"]


@pytest.mark.no_session_token
def test_no_conversation_route_accepts_document_content(atelier: Host) -> None:
    """Même avec le jeton valide : un corps qui porte un fichier de phase, une rubrique ou un chemin est refusé, rien n'est écrit."""
    from grimoire.tools.request_guard import SESSION_HEADER, session_token

    saved, rev, prefix = _armed_conversation(atelier)
    headers = {**JSON, SESSION_HEADER: session_token()}
    before_file = saved.read_bytes()
    before_docs = {p.name: p.read_bytes() for p in saved.parent.glob("0*.md")}
    for extra in ({"phase": "brief"}, {"section": "L'utilisateur"}, {"contenu": "## Pirate"}, {"chemin": "../../x"}):
        body = json.dumps({"rev": rev, "texte": "x", **extra}).encode()
        assert atelier.request("POST", f"{prefix}/tour?project={atelier.slug}", body, headers) == 400
    # La rédaction (lot E) : proposer ne porte qu'une rubrique de la liste fermée, jamais de texte ni de chemin.
    for extra in ({"texte": "## Pirate"}, {"phase": "brief"}, {"chemin": "../../x"}, {"phrases": ["x"]}):
        body = json.dumps({"rev": rev, "rubrique": "brief/L'utilisateur", **extra}).encode()
        assert atelier.request("POST", f"{prefix}/redaction/proposer?project={atelier.slug}", body, headers) == 400
    assert saved.read_bytes() == before_file
    assert {p.name: p.read_bytes() for p in saved.parent.glob("0*.md")} == before_docs
