"""La route d'écriture du cockpit : code HTTP et corps de chaque refus, figés.

Un vrai ``_CockpitHandler`` sur la loopback. Les cas à deux fautes disent quelle
garde parle la première : clé d'écriture, projet enrôlé, corps qui confirme le
projet, puis la route. Déplacer une garde change la réponse attendue ici.

Un corps JSON qui n'est pas un objet, ou trop imbriqué pour être lu, reçoit le
même refus qu'un JSON illisible : la connexion n'est jamais coupée sans réponse.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from grimoire.cli import cmd_cockpit
from grimoire.tools import project_registry, workspace_routes

from .. import _cockpit_http

#: Valide pour JSON, mais au-delà de ce que Python sait empiler.
TOO_DEEP = b"[" * 200_000 + b"]" * 200_000
Patch = Callable[[pytest.MonkeyPatch], None]


def _no(code: int, error: str) -> tuple[int, dict[str, Any]]:
    return code, {"ok": False, "error": error}


BAD_JSON = _no(400, "bad json")
TOO_BIG = _no(413, "trop volumineux : 0 Mio au plus")
READ_ONLY = _no(403, "hôte en lecture seule")
NOT_ENROLLED = _no(404, "projet inconnu ou non enrôlé")
UNKNOWN_PROJECT = _no(404, "projet inconnu")
MISMATCH = "le projet du corps ne correspond pas à l'URL"
NOT_FOUND = _no(404, "not found")
NO_BLUEPRINT = _no(404, "blueprint introuvable")


def _raiser(exc: BaseException) -> Callable[..., Any]:
    def _raise(*_a: Any, **_k: Any) -> Any:
        raise exc

    return _raise


def _api_raising(exc: BaseException) -> Patch:
    fake = type("Api", (), {"setup_plan": _raiser(exc), "blueprint_compile": _raiser(exc), "blueprint_get": _raiser(exc)})
    return lambda mp: mp.setattr(cmd_cockpit, "_project_api", lambda _root: fake())


def _workspace_raising(exc: BaseException) -> Patch:
    return lambda mp: mp.setattr(workspace_routes, "workspace_post", _raiser(exc))


def _memory_timeout(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(cmd_cockpit, "_run_memory_in_process", _raiser(TimeoutError()))


def _tiny_limit(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(cmd_cockpit, "MAX_BODY_BYTES", 10)


#: ``(id, chemin, corps, attendu, en-têtes, montage)`` — corps : octets bruts ou objet JSON.
CASES: list[tuple[str, str, Any, Any, dict[str, str], Patch | None]] = []


def case(
    name: str, path: str, body: Any, expected: Any, headers: dict[str, str] | None = None, patch: Patch | None = None
) -> None:
    CASES.append((name, path, body, expected, headers or {}, patch))


# ── Garde commune (clé d'écriture) : avant la route, le projet et le corps ──
for _route in (
    "/api/projects/select",
    "/api/projects/update",
    "/api/projects/add",
    "/api/setup",
    "/api/projects/create",
    "/api/workspace/command",
    "/api/blueprints/demo/compile",
    "/api/blueprints/demo/validate",
    "/api/memory",
    "/api/nulle-part",
):
    case(f"garde-type:{_route}", f"{_route}?project=ghost", b"{", _no(415, "Content-Type application/json requis"),
         {"Content-Type": "text/plain"})
    case(f"garde-origine:{_route}", f"{_route}?project=ghost", b"{", _no(403, "origine non autorisée"),
         {"Origin": "http://evil.example"})
    case(f"garde-site:{_route}", f"{_route}?project=ghost", b"{", _no(403, "origine non autorisée"),
         {"Sec-Fetch-Site": "cross-site"})
    case(f"garde-hote:{_route}", f"{_route}?project=ghost", b"{", _no(403, "hôte non autorisé"), {"Host": "evil.example"})

# ── JSON illisible, sur chaque route ────────────────────────────────────────
for _route in (
    "/api/projects/select",
    "/api/projects/update",
    "/api/projects/add",
    "/api/projects/create",
    "/api/memory",
    "/api/setup?project=home",
    "/api/setup/plan?project=home",
    "/api/workspace/command?project=home",
    "/api/blueprints/demo/compile?project=home",
    "/api/blueprints/demo/validate?project=home",
):
    case(f"json:{_route}", _route, b"{", BAD_JSON)
    case(f"longueur:{_route}", _route, b"{}", BAD_JSON, {"Content-Length": "abc"})

# ── select / update / registre ──────────────────────────────────────────────
case("select-inconnu", "/api/projects/select", {"slug": "ghost"}, UNKNOWN_PROJECT)
case("select-vide", "/api/projects/select", b"", UNKNOWN_PROJECT)
case("select-chemin-inconnu", "/api/projects/select", {"path": "/nulle/part"}, UNKNOWN_PROJECT)
case("select-ok", "/api/projects/select?project=home", {"slug": "foreign"}, (200, {"ok": True, "selected": "foreign"}))
case("select-liste", "/api/projects/select", b"[]", BAD_JSON)
case("select-imbrique", "/api/projects/select", TOO_DEEP, BAD_JSON)
case("select-nul", "/api/projects/select", b"null", BAD_JSON)
case("update-inconnu", "/api/projects/update", {"project": "ghost"}, UNKNOWN_PROJECT)
case("update-dossier-disparu", "/api/projects/update", {"project": "gone"}, UNKNOWN_PROJECT)
case("update-liste", "/api/projects/update", b"[]", BAD_JSON)

# ── setup : projet enrôlé, puis JSON, puis confirmation, puis la route ──────
for _route in ("/api/setup", "/api/setup/plan"):
    case(f"setup-sans-projet:{_route}", _route, b"{", READ_ONLY)
    case(f"setup-hors-registre:{_route}", f"{_route}?project=ghost", b"{", READ_ONLY)
    case(f"setup-autre-projet:{_route}", f"{_route}?project=home", {"project": "foreign"}, _no(403, MISMATCH))
case("setup-refus-metier", "/api/setup?project=home", {}, _no(400, "non"), patch=_api_raising(ValueError("non")))
case("setup-contradiction-avant-route", "/api/setup?project=home", {"project": "foreign"}, _no(403, MISMATCH),
     patch=_api_raising(ValueError("non")))

# ── create ──────────────────────────────────────────────────────────────────
case("create-hors-racines", "/api/projects/create", {"path": "/proc/1"}, (403, None))
case("create-existe", "/api/projects/create", {"path": "<T>/home"},
     _no(409, "un projet existe déjà à <T>/home — ouvrez-le plutôt"))
case("create-refus-metier", "/api/projects/create", {"path": "<T>/neuf"}, _no(400, "non"),
     patch=_api_raising(ValueError("non")))
case("create-disque", "/api/projects/create", {"path": "<T>/neuf"}, _no(403, "disque"),
     patch=_api_raising(OSError("disque")))
case("create-liste", "/api/projects/create", b"[1]", BAD_JSON)

# ── vue de travail : cible, taille audio, JSON, confirmation, domaine ───────
case("vue-sans-projet", "/api/workspace/command", b"{", READ_ONLY)
case("vue-hors-registre", "/api/workspace/command?project=ghost", b"{", NOT_ENROLLED)
case("vue-dossier-disparu", "/api/workspace/command?project=gone", b"{", NOT_ENROLLED)
case("audio-trop-gros", "/api/workspace/voice/transcribe?project=home", b"{" * 20,
     TOO_BIG, patch=_tiny_limit)
case("audio-cible-avant-taille", "/api/workspace/voice/transcribe?project=ghost", b"{" * 20, NOT_ENROLLED,
     patch=_tiny_limit)
case("audio-taille-avant-contradiction", "/api/workspace/voice/transcribe?project=home", {"project": "foreign"},
     TOO_BIG, patch=_tiny_limit)
case("vue-autre-projet", "/api/workspace/nulle-part?project=home", {"project": "foreign"}, _no(400, MISMATCH))
case("vue-route-inconnue", "/api/workspace/nulle-part?project=home", {}, _no(404, "route inconnue"))
case("vue-introuvable", "/api/workspace/command?project=home", {}, _no(404, "introuvable : x"),
     patch=_workspace_raising(FileNotFoundError("x")))
case("vue-interdit", "/api/workspace/command?project=home", {}, _no(403, "x"),
     patch=_workspace_raising(PermissionError("x")))
case("vue-invalide", "/api/workspace/command?project=home", {}, _no(400, "x"),
     patch=_workspace_raising(ValueError("x")))
case("atelier-autre-projet", "/api/workspace/atelier/rien?project=home", {"project": "foreign"}, _no(400, MISMATCH))

# ── blueprints ──────────────────────────────────────────────────────────────
case("compile-sans-projet", "/api/blueprints/demo/compile", b"{", READ_ONLY)
case("compile-hors-registre", "/api/blueprints/demo/compile?project=ghost", b"{", READ_ONLY)
case("compile-inconnu", "/api/blueprints/absent/compile?project=home", {}, NO_BLUEPRINT)
case("compile-refus-metier", "/api/blueprints/demo/compile?project=home", {"id": "demo"}, _no(400, "non"),
     patch=_api_raising(ValueError("non")))
for _verb in ("validate", "simulate"):
    case(f"{_verb}-hors-registre", f"/api/blueprints/demo/{_verb}?project=ghost", b"{", UNKNOWN_PROJECT)
    case(f"{_verb}-inconnu", f"/api/blueprints/absent/{_verb}?project=home", {}, NO_BLUEPRINT)

# ── mémoire ─────────────────────────────────────────────────────────────────
case("memoire-action", "/api/memory", {"action": "rm"}, _no(400, "action non autorisée: rm"))
case("memoire-sans-confirmation", "/api/memory", {"action": "delete", "project": "ghost"},
     _no(403, "confirmation explicite requise"))
case("memoire-projet", "/api/memory", {"action": "search", "project": "ghost"}, _no(400, "projet inconnu"))
case("memoire-requete", "/api/memory", {"action": "search", "project": "home"}, _no(400, "query requise"))
case("memoire-id", "/api/memory", {"action": "delete", "project": "home", "confirm": True},
     _no(400, "id d'entrée requis"))
case("memoire-option", "/api/memory", {"action": "search", "project": "home", "query": "--x"},
     _no(400, "valeur d'argument refusée"))
case("memoire-delai", "/api/memory", {"action": "search", "project": "home", "query": "x"}, _no(504, "timeout"),
     patch=_memory_timeout)
case("memoire-liste", "/api/memory", b"[]", BAD_JSON)
case("route-inconnue", "/api/nulle-part", b"{", NOT_FOUND)
case("route-inconnue-blueprint", "/api/blueprints/demo/autre", b"{", NOT_FOUND)

# ── Ajouté avec le lecteur de corps unique (les cas ci-dessus précèdent le découpage) ──
case("taille-bornee", "/api/memory", b'{"action":"rm"}', TOO_BIG, patch=_tiny_limit)
case("taille-negative", "/api/memory", b"{}", BAD_JSON, {"Content-Length": "-1"})


@pytest.fixture(scope="module")
def cockpit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[int, Path]]:
    root = tmp_path_factory.mktemp("refus")
    for name in ("home", "foreign"):
        (root / name / ".git").mkdir(parents=True)
        (root / name / "_grimoire" / "blueprints").mkdir(parents=True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GRIMOIRE_COCKPIT_HOME", str(root / "ck"))
        mp.setattr(cmd_cockpit, "_OPENING_SLUG", "home")
        project_registry.save_registry(
            [{"name": n, "path": str(root / n), "slug": n} for n in ("home", "foreign", "gone")]
        )
        cmd_cockpit._API_CACHE.clear()
        httpd = cmd_cockpit.ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(cmd_cockpit._CockpitHandler, directory=str(root))
        )
        httpd.handle_error = lambda *_a: None  # type: ignore[method-assign]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd.server_address[1], root
        finally:
            httpd.shutdown()
            httpd.server_close()
            cmd_cockpit._API_CACHE.clear()


@pytest.mark.parametrize(
    ("path", "body", "expected", "headers", "patch"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_refusal_is_frozen(
    cockpit: tuple[int, Path],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    body: Any,
    expected: tuple[Any, Any],
    headers: dict[str, str],
    patch: Patch | None,
) -> None:
    port, root = cockpit
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(root / "ck"))
    if patch:
        patch(monkeypatch)
    raw = body if isinstance(body, bytes) else json.dumps(body).replace("<T>", root.as_posix()).encode()
    status, payload = _cockpit_http.request(port, "POST", path, data=raw, headers=headers, timeout=10)
    if expected[1] is None:  # le message nomme des chemins de la machine
        payload = None
    elif payload is not None:
        payload = {k: v.replace(str(root), "<T>").replace("\\", "/") if isinstance(v, str) else v for k, v in payload.items()}
    assert (status, payload) == expected


def test_put_of_an_unreadable_blueprint_body_is_refused(cockpit: tuple[int, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    port, root = cockpit
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(root / "ck"))
    assert _cockpit_http.request(port, "PUT", "/api/blueprints/demo?project=home", data=b"{") == BAD_JSON
