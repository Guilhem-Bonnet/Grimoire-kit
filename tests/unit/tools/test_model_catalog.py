"""Les gabarits ne proposent que des modèles de la table datée ; la table dit son âge."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_providers
from grimoire.cli.app import app
from grimoire.core.agentic_standard import PROVIDER_DEFAULT_MODELS
from grimoire.tools import cost_model
from grimoire.tools.atelier_model import DEFAULT_ALIASES
from grimoire.tools.model_catalog import AS_OF, MODELS, family_aliases, normalize_model_id

ROOT = Path(__file__).resolve().parents[3]

#: Sans entrée dans la table, et c'est voulu : modèles locaux, libellé générique de
#: Copilot, et Mistral dont les prix n'ont pas été relus (affichés « tarif inconnu »).
EXEMPT = {
    "copilot-integrated-models", "local-open-weight", "qwen3-coder",
    "llama-3.3", "qwen-coder", "mistral-small", "mistral-large",
}


def _listed(model: str) -> bool:
    return model in EXEMPT or model in family_aliases() or normalize_model_id(model) in MODELS


def _proposed() -> dict[str, list[str]]:
    registry = (ROOT / "framework/agentic-standard/templates/llm-provider-registry.yaml").read_text(encoding="utf-8")
    team = (ROOT / "web/bp2-team.js").read_text(encoding="utf-8")
    providers = team[team.index("const PROVIDERS = [") : team.index("function setModelRates")]
    help_text = Path(cmd_providers.__file__).read_text(encoding="utf-8")
    return {
        "standard init": [m for models in PROVIDER_DEFAULT_MODELS.values() for m in models],
        "registre": re.findall(r'#\s+- id: "([^"]+)"\s*\n\s*#\s+tier:', registry),
        "atelier": list(DEFAULT_ALIASES.values()),
        "aide de providers add": re.findall(r"ex: ([\w.-]+):cheap", help_text),
        # Les lignes de modèle portent ``label`` ; celles de fournisseur, ``name``.
        "cockpit": re.findall(r"id: '([^']+)',\s+label:", providers),
    }


@pytest.mark.parametrize("source", sorted(_proposed()))
def test_every_proposed_model_is_in_the_table(source: str) -> None:
    models = _proposed()[source]
    assert models, f"{source} : aucun modèle lu, le motif ne reconnaît plus le fichier"
    assert [m for m in models if not _listed(m)] == []


def test_providers_status_says_when_the_table_is_old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Later(date):
        @classmethod
        def today(cls) -> date:
            return AS_OF + timedelta(days=cost_model.RATE_CARD_MAX_AGE_DAYS + 1)

    monkeypatch.setattr(cmd_providers, "date", Later)
    result = CliRunner().invoke(app, ["providers", "status", "--project-root", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert AS_OF.isoformat() in result.output
