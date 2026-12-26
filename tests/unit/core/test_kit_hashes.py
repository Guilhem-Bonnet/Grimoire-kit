"""Un fichier livré par Grimoire se reconnaît aussi quand git, sous Windows, en a réécrit les fins de ligne."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from grimoire.core.kit_hashes import digest_of, load_catalog, shipped_by_kit

SHIPPED = Path(__file__).parents[3] / "archetypes" / "web-app" / "skills"


def _windows(text: bytes) -> bytes:
    return b"\r\n".join(text.splitlines()) + b"\r\n"


def test_un_fichier_livre_reste_livre_avec_des_fins_de_ligne_windows(tmp_path: Path) -> None:
    source = sorted(SHIPPED.glob("*.md"))[0]
    copy = tmp_path / source.name
    copy.write_bytes(_windows(source.read_bytes()))
    entry = shipped_by_kit(copy)
    assert entry is not None and Path(entry["path"]).name == source.name
    assert digest_of(copy) in load_catalog()


@pytest.mark.parametrize("content", [b"# Ma note\r\n", b"\x89PNG\r\n\x1a\n\x00"], ids=["texte", "image"])
def test_un_fichier_de_la_personne_garde_sa_propre_empreinte(tmp_path: Path, content: bytes) -> None:
    mine = tmp_path / "a-moi"
    mine.write_bytes(content)
    assert shipped_by_kit(mine) is None
    assert digest_of(mine) == hashlib.sha256(content).hexdigest()


def test_un_changement_de_la_personne_se_voit_quelles_que_soient_les_fins_de_ligne(tmp_path: Path) -> None:
    source = sorted(SHIPPED.glob("*.md"))[0]
    copy = tmp_path / source.name
    copy.write_bytes(_windows(source.read_bytes() + b"Une consigne de plus.\n"))
    assert shipped_by_kit(copy) is None
