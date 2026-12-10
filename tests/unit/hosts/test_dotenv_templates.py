"""Les gabarits d'un fichier d'environnement ne sont pas des secrets ; les vrais fichiers le restent.

Un ``.env.example`` versionné ne porte que des noms de variables : un agent doit pouvoir le lire pour savoir
quoi configurer. Le refus des secrets s'exprime deux fois (regex d'exécution, globs de la table déclarative
de Claude Code) ; les deux doivent faire la même exception, sinon la table refuse ce que le hook laisse passer.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import Any

import pytest

from grimoire.hosts.collect import default_permissions
from grimoire.hosts.decisions.tool_facts import classify_tool
from grimoire.hosts.secrets import (
    DOTENV_TEMPLATE_SUFFIXES,
    SECRET_RULES,
    secret_patterns,
    secret_read_globs,
)
from grimoire.policies.schemas import ActionKind

ENV = ".env"

#: Les gabarits versionnés : lisibles.
TEMPLATES = [f"{ENV}.{suffix}" for suffix in DOTENV_TEMPLATE_SUFFIXES]

#: Les vrais fichiers : toujours refusés.
REAL_FILES = [
    ENV,
    f"{ENV}.local",
    f"{ENV}.production",
    f"{ENV}.prod",
    f"{ENV}.development",
    f"{ENV}.dev",
    f"{ENV}.staging",
    f"{ENV}.test",
    f"{ENV}.ci",
    f"{ENV}.docker",
    f"{ENV}.secrets",
    f"{ENV}.e2e",
    f"{ENV}.s3",
    f"{ENV}.default",  # singulier : pas le gabarit « defaults »
    f"{ENV}.examples",  # pas le gabarit « example »
    f"{ENV}.templates",
    f"{ENV}.distro",
    f"{ENV}.sampler",
]

#: Ambigus (un gabarit suivi d'autre chose) : on garde la position la plus sûre, refusés.
AMBIGUOUS = [
    f"{ENV}.example.local",
    f"{ENV}.sample.local",
    f"{ENV}.template.production",
    f"{ENV}.dist.local",
    f"{ENV}.defaults.local",
]


def _facts(path: str, tool: str = "Read") -> Any:
    key = "file_path"
    return classify_tool(tool, {key: path})


def _is_secret(path: str, tool: str = "Read") -> bool:
    facts = _facts(path, tool)
    return facts.kind is ActionKind.SECRET_ACCESS and bool(facts.secret_target)


def _denied_by_globs(path: str) -> bool:
    """La table déclarative refuse-t-elle *path* ? (``**/`` : à la racine ou sous un dossier)."""
    for glob in secret_read_globs():
        rest = glob.removeprefix("**/")
        if fnmatchcase(path, rest) or fnmatchcase(f"/{path}", f"*/{rest}"):
            return True
    return False


class TestTemplatesAreReadable:
    @pytest.mark.parametrize("name", TEMPLATES)
    @pytest.mark.parametrize("prefix", ["", "app/", "a/b/c/", "./", "/abs/path/"])
    def test_read_of_a_template_is_not_a_secret_access(self, name: str, prefix: str) -> None:
        assert not _is_secret(f"{prefix}{name}"), (prefix, name)
        assert _facts(f"{prefix}{name}").kind is not ActionKind.SECRET_ACCESS

    @pytest.mark.parametrize("name", TEMPLATES)
    def test_declarative_table_does_not_deny_a_template(self, name: str) -> None:
        assert not _denied_by_globs(name)
        assert not _denied_by_globs(f"services/api/{name}")

    @pytest.mark.parametrize("name", TEMPLATES)
    @pytest.mark.parametrize("tool", ["Glob", "glob"])
    def test_a_glob_naming_a_template_is_a_legitimate_search(self, name: str, tool: str) -> None:
        assert classify_tool(tool, {"pattern": name}).kind is not ActionKind.SECRET_ACCESS

    @pytest.mark.parametrize("name", TEMPLATES)
    def test_grep_in_a_template_is_legitimate(self, name: str) -> None:
        facts = classify_tool("Grep", {"pattern": "KEY", "path": name})
        assert facts.kind is not ActionKind.SECRET_ACCESS

    @pytest.mark.parametrize("name", TEMPLATES)
    def test_a_shell_reading_a_template_is_not_a_secret_access(self, name: str) -> None:
        assert classify_tool("Bash", {"command": f"cat {name}"}).kind is not ActionKind.SECRET_ACCESS

    def test_template_list_is_closed_and_documented(self) -> None:
        assert DOTENV_TEMPLATE_SUFFIXES == ("example", "sample", "template", "dist", "defaults")
        # La construction des globs par arbre suppose qu'aucun mot n'en préfixe un autre.
        for a in DOTENV_TEMPLATE_SUFFIXES:
            for b in DOTENV_TEMPLATE_SUFFIXES:
                assert a == b or not b.startswith(a)


class TestRealFilesStayBlocked:
    @pytest.mark.parametrize("name", REAL_FILES)
    @pytest.mark.parametrize("prefix", ["", "app/", "a/b/c/", "./", "/abs/path/"])
    def test_read_is_a_secret_access(self, name: str, prefix: str) -> None:
        assert _is_secret(f"{prefix}{name}"), (prefix, name)

    @pytest.mark.parametrize("name", REAL_FILES)
    def test_declarative_table_denies_the_real_files(self, name: str) -> None:
        assert _denied_by_globs(name), name
        assert _denied_by_globs(f"services/api/{name}"), name

    @pytest.mark.parametrize("name", REAL_FILES)
    def test_a_shell_command_naming_it_is_refused(self, name: str) -> None:
        assert classify_tool("Bash", {"command": f"cat {name}"}).kind is ActionKind.SECRET_ACCESS

    @pytest.mark.parametrize("name", [".env.local", ".env.production", ".env.*", ".env*", ".env.[a-z]*"])
    @pytest.mark.parametrize("tool", ["Glob", "glob"])
    def test_a_glob_aimed_at_real_files_is_refused(self, name: str, tool: str) -> None:
        assert classify_tool(tool, {"pattern": name}).kind is ActionKind.SECRET_ACCESS, name

    def test_upper_case_base_name_stays_blocked(self) -> None:
        assert _is_secret(".ENV")
        assert _is_secret("app/.Env")

    def test_a_jq_field_is_still_not_a_file(self) -> None:
        """#724 : la règle des suffixes en majuscules n'a pas bougé."""
        assert (
            classify_tool("Bash", {"command": "jq -r .env.CLAUDE_CODE_TMPDIR x.json"}).kind
            is not ActionKind.SECRET_ACCESS
        )


class TestAmbiguousNamesStayBlocked:
    """Un gabarit suivi d'un autre suffixe est un fichier local (il peut porter des valeurs) : refusé."""

    @pytest.mark.parametrize("name", AMBIGUOUS)
    def test_read_is_a_secret_access(self, name: str) -> None:
        assert _is_secret(name), name
        assert _is_secret(f"app/{name}"), name

    @pytest.mark.parametrize("name", AMBIGUOUS)
    def test_declarative_table_denies_it(self, name: str) -> None:
        assert _denied_by_globs(name), name
        assert _denied_by_globs(f"app/{name}"), name

    @pytest.mark.parametrize("name", AMBIGUOUS)
    def test_a_shell_command_naming_it_is_refused(self, name: str) -> None:
        assert classify_tool("Bash", {"command": f"cat {name}"}).kind is ActionKind.SECRET_ACCESS


class TestRegexAndGlobsAgree:
    """Les deux expressions de la famille rendent le même verdict, nom par nom."""

    @pytest.mark.parametrize("name", [*TEMPLATES, *REAL_FILES, *AMBIGUOUS])
    def test_same_verdict(self, name: str) -> None:
        assert _is_secret(name) == _denied_by_globs(name), name

    def test_the_declarative_table_carries_the_globs(self) -> None:
        deny = default_permissions("governed").deny
        for glob in secret_read_globs():
            assert f"read:{glob}" in deny
        assert "read:**/.env.*" not in deny  # le joker nu refuserait les gabarits

    def test_no_glob_is_listed_twice(self) -> None:
        globs = secret_read_globs()
        assert len(globs) == len(set(globs))


class TestPatternIsPortableToJavaScript:
    """La source de la regex est aussi compilée en ``RegExp`` par le plugin opencode (drapeau ``i``)."""

    def test_no_construct_javascript_lacks(self) -> None:
        for pattern in secret_patterns():
            for unsupported in ("(?i", "(?-i", "(?P<", "(?s", "(?x", "\\Z", "\\A"):
                assert unsupported not in pattern, (unsupported, pattern)

    def test_the_family_pattern_is_case_insensitive_compatible(self) -> None:
        rule = next(r for r in SECRET_RULES if r.name == "dotenv-variant")
        assert re.search(rule.pattern, f"cat {ENV}.EXAMPLE.LOCAL", flags=re.IGNORECASE)
        assert not re.search(rule.pattern, f"cat {ENV}.EXAMPLE", flags=re.IGNORECASE)
