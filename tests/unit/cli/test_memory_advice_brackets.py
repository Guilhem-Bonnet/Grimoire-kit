"""Un conseil d'installation garde ses crochets à l'écran : sans eux, la commande n'installe pas ce qui manque."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.core.exceptions import GrimoireConfigError, GrimoireMemoryError
from grimoire.core.layered_rules import RuleRefusedError
from grimoire.core.stack_packs import StackPackError
from grimoire.memory.bundle import BundleError
from grimoire.memory.longmemeval import run_longmemeval
from grimoire.memory.neo4j_backfill import BackfillRefusalError
from grimoire.memory.shared import SharedMemoryError
from grimoire.memory.split import SplitError

ADVICE = "pip install grimoire-kit[qdrant]"
OPEN = "grimoire.memory.manager.MemoryManager.from_config"
MANAGER = "grimoire.memory.manager.MemoryManager"
MIGRATION = "grimoire.memory.migration"
WEAVIATE = ["--weaviate-url", "http://127.0.0.1:9"]
NEO4J = ["--neo4j-uri", "bolt://127.0.0.1:9", "--dry-run"]


@pytest.mark.parametrize(
    ("args", "broken", "error"),
    [
        ("search x", OPEN, GrimoireMemoryError(ADVICE)),
        ("status", OPEN, GrimoireMemoryError(ADVICE)),
        ("doctor", OPEN, GrimoireMemoryError(ADVICE)),
        ("split", OPEN, GrimoireMemoryError(ADVICE)),
        ("migrate run --source lexical --source-collection autre", OPEN, GrimoireMemoryError(ADVICE)),
        ("status", "grimoire.core.config.GrimoireConfig.from_yaml", GrimoireConfigError(ADVICE)),
        ("remember x -t decisions -a dev", f"{MANAGER}.remember", GrimoireMemoryError(ADVICE)),
        ("recall x", f"{MANAGER}.recall_typed", GrimoireMemoryError(ADVICE)),
        ("supersede a b", f"{MANAGER}.supersede", GrimoireMemoryError(ADVICE)),
        ("split", "grimoire.memory.split.plan_split", SplitError(ADVICE)),
        ("correct propose T --action retract", "grimoire.memory.correction.propose_correction", ValueError(ADVICE)),
        ("migrate import-weaviate -b .", f"{MIGRATION}.import_weaviate_bundle", RuntimeError(ADVICE)),
        ("migrate import-neo4j -b .", f"{MIGRATION}.import_neo4j_cypher", RuntimeError(ADVICE)),
        ("migrate verify -b .", f"{MIGRATION}.verify_migration_bundle", RuntimeError(ADVICE)),
        ("bench --longmemeval", f"{run_longmemeval.__module__}.run_longmemeval", ValueError(ADVICE)),
        ("bundle export", "grimoire.cli.cmd_memory_bundle.export_bundle", BundleError(ADVICE)),
        ("rules add project x", "grimoire.cli.cmd_memory_rules.add_rule", RuleRefusedError("rules.syntax", ADVICE)),
        ("rules explain x", "grimoire.cli.cmd_memory_rules.normalize_path", ValueError(ADVICE)),
        ("rules propose", "grimoire.core.learned_rules.propose_rules", ValueError(ADVICE)),
        ("graph backfill-project", "grimoire.memory.neo4j_backfill.resolve_code_prefixes", BackfillRefusalError(ADVICE)),
        ("rules pack list", "grimoire.cli.cmd_memory_packs.load_packs", StackPackError("stack_pack.x", ADVICE)),
        ("shared promote x -d y", "grimoire.memory.shared.promote", SharedMemoryError(ADVICE)),
    ],
    ids=lambda value: value.replace(" ", "-") if isinstance(value, str) and "." not in value else "",
)
def test_advice_keeps_its_brackets(
    args: str, broken: str, error: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    (tmp_path / "project-context.yaml").write_text("project:\n  name: x\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(f"{MIGRATION}.read_migration_manifest", lambda _bundle: {})
    monkeypatch.setattr("grimoire.memory.store_probe.store_exists", lambda *_args: True)
    monkeypatch.setattr("grimoire.cli.cmd_memory_shared._require_shared", lambda _cfg: None)
    monkeypatch.setattr(broken, fail)
    options = {"import-weaviate": WEAVIATE, "import-neo4j": NEO4J, "verify": [*WEAVIATE, "--skip-neo4j"]}

    argv = ["memory", *args.split()]
    result = CliRunner().invoke(app, [*argv, *options.get(argv[2] if len(argv) > 2 else "", [])])

    assert result.exit_code != 0 or argv[1] in {"status", "doctor"}
    assert ADVICE in " ".join(result.output.split()), result.output
