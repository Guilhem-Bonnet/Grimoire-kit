"""Tests for grimoire.core.validator — config schema validation."""

from __future__ import annotations

from typing import Any

import pytest

from grimoire.core.validator import ValidationError, validate_config


def _minimal() -> dict:
    return {"project": {"name": "test"}}


class TestRootValidation:
    def test_valid_minimal(self) -> None:
        assert validate_config(_minimal()) == []

    def test_not_a_dict(self) -> None:
        errs = validate_config("string")
        assert len(errs) == 1
        assert "mapping" in errs[0].message

    def test_none(self) -> None:
        errs = validate_config(None)
        assert len(errs) == 1

    def test_missing_project(self) -> None:
        errs = validate_config({"user": {"name": "x"}})
        assert any("project" in e.path for e in errs)


class TestProjectSection:
    def test_project_not_dict(self) -> None:
        errs = validate_config({"project": "bad"})
        assert any("project" in e.path and "mapping" in e.message for e in errs)

    def test_missing_name(self) -> None:
        errs = validate_config({"project": {"type": "webapp"}})
        assert any("project.name" in e.path for e in errs)

    def test_empty_name(self) -> None:
        errs = validate_config({"project": {"name": ""}})
        assert any("project.name" in e.path for e in errs)

    def test_invalid_type(self) -> None:
        data = {"project": {"name": "x", "type": "notatype"}}
        errs = validate_config(data)
        assert any("project.type" in e.path for e in errs)

    def test_valid_type(self) -> None:
        data = {"project": {"name": "x", "type": "api"}}
        assert validate_config(data) == []

    def test_tuple_type_is_rejected_as_non_string(self) -> None:
        data = {"project": {"name": "x", "type": ("webapp",)}}
        errs = validate_config(data)
        assert any(e.path == "project.type" and "must be a string" in e.message for e in errs)

    def test_set_type_does_not_crash(self) -> None:
        data = {"project": {"name": "x", "type": {"webapp"}}}
        errs = validate_config(data)
        assert any(e.path == "project.type" and "Unknown project type" in e.message for e in errs)

    def test_stack_not_list(self) -> None:
        data = {"project": {"name": "x", "stack": "python"}}
        errs = validate_config(data)
        assert any("project.stack" in e.path for e in errs)

    def test_stack_non_string_entries(self) -> None:
        data = {"project": {"name": "x", "stack": ["python", 42]}}
        errs = validate_config(data)
        assert any("project.stack" in e.path for e in errs)

    def test_valid_stack(self) -> None:
        data = {"project": {"name": "x", "stack": ["python", "docker"]}}
        assert validate_config(data) == []

    def test_repos_not_list(self) -> None:
        data = {"project": {"name": "x", "repos": "bad"}}
        errs = validate_config(data)
        assert any("project.repos" in e.path for e in errs)

    def test_repo_missing_name(self) -> None:
        data = {"project": {"name": "x", "repos": [{"path": "."}]}}
        errs = validate_config(data)
        assert any("repos[0].name" in e.path for e in errs)

    def test_repo_not_dict(self) -> None:
        data = {"project": {"name": "x", "repos": ["bad"]}}
        errs = validate_config(data)
        assert any("repos[0]" in e.path for e in errs)


class TestUserSection:
    def test_user_not_dict(self) -> None:
        data = {**_minimal(), "user": "bad"}
        errs = validate_config(data)
        assert any("user" in e.path for e in errs)

    def test_invalid_skill_level(self) -> None:
        data = {**_minimal(), "user": {"skill_level": "genius"}}
        errs = validate_config(data)
        assert any("user.skill_level" in e.path for e in errs)

    def test_valid_skill_level(self) -> None:
        data = {**_minimal(), "user": {"skill_level": "expert"}}
        assert validate_config(data) == []


class TestMemorySection:
    def test_memory_not_dict(self) -> None:
        data = {**_minimal(), "memory": "bad"}
        errs = validate_config(data)
        assert any("memory" in e.path for e in errs)

    def test_invalid_backend(self) -> None:
        data = {**_minimal(), "memory": {"backend": "redis"}}
        errs = validate_config(data)
        assert any("memory.backend" in e.path for e in errs)

    def test_valid_backend(self) -> None:
        data = {**_minimal(), "memory": {"backend": "qdrant-local"}}
        assert validate_config(data) == []


class TestAgentsSection:
    def test_agents_not_dict(self) -> None:
        data = {**_minimal(), "agents": "bad"}
        errs = validate_config(data)
        assert any("agents" in e.path for e in errs)

    def test_unknown_archetype(self) -> None:
        data = {**_minimal(), "agents": {"archetype": "mega-stack"}}
        errs = validate_config(data)
        assert any("agents.archetype" in e.path for e in errs)

    def test_valid_archetype(self) -> None:
        data = {**_minimal(), "agents": {"archetype": "web-app"}}
        assert validate_config(data) == []

    def test_custom_agents_not_list(self) -> None:
        data = {**_minimal(), "agents": {"custom_agents": "bob"}}
        errs = validate_config(data)
        assert any("agents.custom_agents" in e.path for e in errs)

    def test_custom_agent_not_string(self) -> None:
        data = {**_minimal(), "agents": {"custom_agents": [42]}}
        errs = validate_config(data)
        assert any("custom_agents[0]" in e.path for e in errs)

    def test_duplicate_custom_agent(self) -> None:
        data = {**_minimal(), "agents": {"custom_agents": ["a", "a"]}}
        errs = validate_config(data)
        assert any("Duplicate" in e.message for e in errs)

    def test_valid_freshness_threshold_days(self) -> None:
        data = {**_minimal(), "agents": {"freshness_threshold_days": 200}}
        assert validate_config(data) == []

    def test_freshness_threshold_days_zero_is_rejected(self) -> None:
        data = {**_minimal(), "agents": {"freshness_threshold_days": 0}}
        errs = validate_config(data)
        assert any("agents.freshness_threshold_days" in e.path for e in errs)

    def test_freshness_threshold_days_negative_is_rejected(self) -> None:
        data = {**_minimal(), "agents": {"freshness_threshold_days": -1}}
        errs = validate_config(data)
        assert any("agents.freshness_threshold_days" in e.path for e in errs)

    def test_freshness_threshold_days_not_int_is_rejected(self) -> None:
        data = {**_minimal(), "agents": {"freshness_threshold_days": "90"}}
        errs = validate_config(data)
        assert any("agents.freshness_threshold_days" in e.path for e in errs)

    def test_freshness_threshold_days_bool_is_rejected(self) -> None:
        # `bool` est une sous-classe d'`int` en Python — vérifie que `True` n'est
        # pas accepté comme un entier valide (isinstance(True, int) est vrai).
        data = {**_minimal(), "agents": {"freshness_threshold_days": True}}
        errs = validate_config(data)
        assert any("agents.freshness_threshold_days" in e.path for e in errs)

    def test_proposals_threshold_of_three_is_accepted(self) -> None:
        data = {**_minimal(), "proposals": {"threshold": 3}}
        assert validate_config(data) == []

    def test_proposals_threshold_of_one_is_rejected(self) -> None:
        """Jamais 1 — l'issue #395 est explicite : un seul non-choix n'obtient jamais de proposition."""
        data = {**_minimal(), "proposals": {"threshold": 1}}
        errs = validate_config(data)
        assert any("proposals.threshold" in e.path for e in errs)


class TestInstalledArchetypes:
    def test_not_list(self) -> None:
        data = {**_minimal(), "installed_archetypes": "minimal"}
        errs = validate_config(data)
        assert any("installed_archetypes" in e.path for e in errs)

    def test_valid_list(self) -> None:
        data = {**_minimal(), "installed_archetypes": ["minimal", "web-app"]}
        assert validate_config(data) == []


class TestSourceSection:
    """`source.assist` — l'assistant Source par modèle local (issue #280,
    voie 2). Régression : la section `source` était entièrement inconnue de
    `validate_config`, si bien que `grimoire check .` refusait l'exemple
    documenté dans `docs/cli-reference.md` avec `Unknown key 'source'.`"""

    def test_doc_example_is_accepted(self) -> None:
        """L'exemple exact de `docs/cli-reference.md` (§ Source : suggestions
        par modèle local) doit passer `grimoire check .` sans erreur."""
        data = {
            **_minimal(),
            "source": {"assist": {"model": "qwen3-coder:30b", "allow_lan": False}},
        }
        assert validate_config(data) == []

    def test_source_not_dict(self) -> None:
        data = {**_minimal(), "source": "nope"}
        errs = validate_config(data)
        assert any("source" in e.path for e in errs)

    def test_assist_not_dict(self) -> None:
        data = {**_minimal(), "source": {"assist": "nope"}}
        errs = validate_config(data)
        assert any("source.assist" in e.path for e in errs)

    def test_model_non_string_is_rejected(self) -> None:
        data = {**_minimal(), "source": {"assist": {"model": 3}}}
        errs = validate_config(data)
        assert any("source.assist.model" in e.path for e in errs)

    def test_allow_lan_non_bool_is_rejected(self) -> None:
        data = {**_minimal(), "source": {"assist": {"allow_lan": "true"}}}
        errs = validate_config(data)
        assert any("source.assist.allow_lan" in e.path for e in errs)

    def test_unknown_assist_key_is_rejected(self) -> None:
        data = {**_minimal(), "source": {"assist": {"modle": "typo"}}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "modle" in e.message]
        assert len(unknown_errs) == 1
        assert "model" in unknown_errs[0].suggestion

    def test_unknown_source_key_is_rejected(self) -> None:
        data = {**_minimal(), "source": {"asist": {"model": "x"}}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "asist" in e.message]
        assert len(unknown_errs) == 1
        assert "assist" in unknown_errs[0].suggestion

    def test_empty_source_is_accepted(self) -> None:
        data = {**_minimal(), "source": {}}
        assert validate_config(data) == []


class TestHostsSection:
    """`hosts.enabled` — issue #177 (petite version)."""

    def test_valid_subset_is_accepted(self) -> None:
        data = {**_minimal(), "hosts": {"enabled": ["claude", "copilot"]}}
        assert validate_config(data) == []

    def test_absent_hosts_is_accepted(self) -> None:
        assert validate_config(_minimal()) == []

    def test_hosts_not_dict(self) -> None:
        data = {**_minimal(), "hosts": "nope"}
        errs = validate_config(data)
        assert any(e.path == "hosts" for e in errs)

    def test_enabled_not_list(self) -> None:
        data = {**_minimal(), "hosts": {"enabled": "claude"}}
        errs = validate_config(data)
        assert any(e.path == "hosts.enabled" for e in errs)

    def test_unknown_host_alias_is_rejected_with_suggestion(self) -> None:
        data = {**_minimal(), "hosts": {"enabled": ["notahost"]}}
        errs = validate_config(data)
        e = next(e for e in errs if e.path == "hosts.enabled[0]")
        assert "notahost" in e.message
        assert e.suggestion.startswith("Valid hosts:")

    def test_non_string_item_is_rejected(self) -> None:
        data = {**_minimal(), "hosts": {"enabled": [3]}}
        errs = validate_config(data)
        assert any(e.path == "hosts.enabled[0]" for e in errs)

    def test_duplicate_host_is_rejected(self) -> None:
        data = {**_minimal(), "hosts": {"enabled": ["claude", "claude"]}}
        errs = validate_config(data)
        assert any("Duplicate" in e.message for e in errs)

    def test_unknown_hosts_key_is_rejected(self) -> None:
        data = {**_minimal(), "hosts": {"enable": ["claude"]}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "enable" in e.message]
        assert len(unknown_errs) == 1
        assert "enabled" in unknown_errs[0].suggestion


class TestNeedsSection:
    """`needs.commands` — issue #205, lot 2 (moteur de flows)."""

    def test_valid_commands_is_accepted(self) -> None:
        data = {**_minimal(), "needs": {"commands": {"test-runner": "pytest -q"}}}
        assert validate_config(data) == []

    def test_absent_needs_is_accepted(self) -> None:
        assert validate_config(_minimal()) == []

    def test_needs_not_dict(self) -> None:
        data = {**_minimal(), "needs": "nope"}
        errs = validate_config(data)
        assert any(e.path == "needs" for e in errs)

    def test_commands_not_dict(self) -> None:
        data = {**_minimal(), "needs": {"commands": "pytest -q"}}
        errs = validate_config(data)
        assert any(e.path == "needs.commands" for e in errs)

    def test_unknown_need_id_is_rejected_with_suggestion(self) -> None:
        data = {**_minimal(), "needs": {"commands": {"not-a-need": "echo hi"}}}
        errs = validate_config(data)
        e = next(e for e in errs if e.path == "needs.commands.not-a-need")
        assert "not-a-need" in e.message
        assert e.suggestion.startswith("Valid needs:")

    def test_empty_command_is_rejected(self) -> None:
        data = {**_minimal(), "needs": {"commands": {"lint": "   "}}}
        errs = validate_config(data)
        assert any(e.path == "needs.commands.lint" for e in errs)

    def test_unknown_needs_key_is_rejected(self) -> None:
        data = {**_minimal(), "needs": {"command": {"test-runner": "pytest -q"}}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "command" in e.message]
        assert len(unknown_errs) == 1
        assert "commands" in unknown_errs[0].suggestion


class TestValidationErrorStr:
    def test_without_suggestion(self) -> None:
        e = ValidationError(path="p", message="msg")
        assert str(e) == "[p] msg"

    def test_with_suggestion(self) -> None:
        e = ValidationError(path="p", message="msg", suggestion="fix it")
        assert "→ fix it" in str(e)


class TestFullConfig:
    def test_full_valid_config(self) -> None:
        data = {
            "project": {
                "name": "my-app",
                "type": "webapp",
                "stack": ["python", "docker"],
                "repos": [{"name": "my-app", "path": "."}],
            },
            "user": {
                "name": "Guilhem",
                "language": "Français",
                "skill_level": "expert",
            },
            "memory": {"backend": "local"},
            "agents": {
                "archetype": "minimal",
                "custom_agents": ["my-agent"],
            },
            "installed_archetypes": ["minimal"],
        }
        assert validate_config(data) == []

    def test_multiple_errors(self) -> None:
        data = {
            "project": {"type": "badtype"},  # missing name + bad type
            "user": {"skill_level": "god"},
            "memory": {"backend": "redis"},
        }
        errs = validate_config(data)
        assert len(errs) >= 4  # name + type + skill + backend


class TestUnknownKeys:
    """Tests for the unknown key detection and 'did you mean?' feature."""

    def test_unknown_top_level_key(self) -> None:
        data = {"project": {"name": "x"}, "projct": {"name": "typo"}}
        errs = validate_config(data)
        assert any("Unknown key" in e.message and "projct" in e.message for e in errs)

    def test_unknown_top_level_key_did_you_mean(self) -> None:
        data = {"project": {"name": "x"}, "uesr": {"name": "typo"}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "Unknown key" in e.message and "uesr" in e.message]
        assert len(unknown_errs) == 1
        assert "user" in unknown_errs[0].suggestion

    def test_unknown_project_key(self) -> None:
        data = {"project": {"name": "x", "naem": "typo"}}
        errs = validate_config(data)
        assert any("Unknown key" in e.message and "naem" in e.message for e in errs)

    def test_unknown_project_key_did_you_mean(self) -> None:
        data = {"project": {"name": "x", "stck": ["python"]}}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "stck" in e.message]
        assert len(unknown_errs) == 1
        assert "stack" in unknown_errs[0].suggestion

    def test_unknown_user_key(self) -> None:
        data = {"project": {"name": "x"}, "user": {"name": "G", "langauge": "fr"}}
        errs = validate_config(data)
        assert any("langauge" in e.message for e in errs)
        typo_err = next(e for e in errs if "langauge" in e.message)
        assert "language" in typo_err.suggestion

    def test_unknown_memory_key(self) -> None:
        data = {"project": {"name": "x"}, "memory": {"bakend": "local"}}
        errs = validate_config(data)
        assert any("bakend" in e.message for e in errs)
        assert any("backend" in e.suggestion for e in errs if "bakend" in e.message)

    def test_unknown_agents_key(self) -> None:
        data = {"project": {"name": "x"}, "agents": {"archtype": "minimal"}}
        errs = validate_config(data)
        assert any("archtype" in e.message for e in errs)
        assert any("archetype" in e.suggestion for e in errs if "archtype" in e.message)

    def test_unknown_source_key(self) -> None:
        data = {"project": {"name": "x"}, "source": {"asist": {}}}
        errs = validate_config(data)
        assert any("asist" in e.message for e in errs)
        assert any("assist" in e.suggestion for e in errs if "asist" in e.message)

    def test_no_false_positive_on_known_keys(self) -> None:
        data = {
            "project": {"name": "x", "type": "api", "stack": []},
            "user": {"name": "G", "skill_level": "expert"},
            "memory": {"backend": "local"},
            "agents": {"archetype": "minimal"},
        }
        errs = validate_config(data)
        assert not any("Unknown key" in e.message for e in errs)

    def test_completely_unknown_no_suggestion(self) -> None:
        data = {"project": {"name": "x"}, "zzzzz_garbage": 42}
        errs = validate_config(data)
        unknown_errs = [e for e in errs if "zzzzz_garbage" in e.message]
        assert len(unknown_errs) == 1
        assert unknown_errs[0].suggestion == ""


def test_agents_entry_is_a_known_key() -> None:
    """La persona d'entrée se déclare dans project-context.yaml ; lint ne doit pas la signaler."""
    from grimoire.core.validator import _KNOWN_AGENTS_KEYS

    assert "entry" in _KNOWN_AGENTS_KEYS


def test_schema_declares_agents_entry() -> None:
    from grimoire.core.schema import generate_schema

    agents = generate_schema()["properties"]["agents"]["properties"]
    assert "entry" in agents


# ── Valeurs d'une forme inattendue ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("section", "path"),
    [
        ({"project": {"name": "x", "type": ["webapp"]}}, "project.type"),
        ({"project": {"name": "x", "type": ("webapp",)}}, "project.type"),
        ({"project": {"name": "x", "type": {"nested": True}}}, "project.type"),
        ({"project": {"name": "x", "type": {"webapp"}}}, "project.type"),
        ({"project": {"name": "x", "type": 3}}, "project.type"),
        ({"project": {"name": "x", "type": True}}, "project.type"),
        ({"user": {"skill_level": {"nested": True}}}, "user.skill_level"),
        ({"user": {"name": 123}}, "user.name"),
        ({"user": {"language": ["fr"]}}, "user.language"),
        ({"memory": {"backend": ["local"]}}, "memory.backend"),
        ({"memory": {"knowledge_graph": ["planned"]}}, "memory.knowledge_graph"),
        ({"agents": {"archetype": ["minimal"]}}, "agents.archetype"),
        ({"project": {"name": "x", "repos": [{"name": 123}]}}, "project.repos[0].name"),
        ({"project": {"name": "x", "repos": [{"name": "x", "path": 1}]}}, "project.repos[0].path"),
        ({"project": {"name": "x", "repos": [{"name": "x", "default_branch": []}]}}, "project.repos[0].default_branch"),
        ({"installed_archetypes": [1]}, "installed_archetypes[0]"),
        ({"source": {"assist": {"model": 3}}}, "source.assist.model"),
        ({"hosts": {"enabled": [3]}}, "hosts.enabled[0]"),
        ({"hosts": {"preserve": ["C:/x.md"]}}, "hosts.preserve[0]"),
    ],
)
def test_a_value_of_the_wrong_shape_is_reported_never_raised(section: dict[str, Any], path: str) -> None:
    """Une liste ou un dictionnaire là où un mot est attendu se dit ; ça ne fait pas planter `validate`."""
    assert [e.path for e in validate_config({**_minimal(), **section})] == [path]
