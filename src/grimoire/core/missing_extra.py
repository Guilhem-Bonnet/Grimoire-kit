"""Un complément facultatif manque : un seul texte, avec la commande qui marche pour cette installation."""

from __future__ import annotations


def missing_extra(package: str, extra: str) -> str:
    """« Il manque X. Pour l'ajouter : … », la commande suivant l'installation (``uv tool``, ``pipx`` ou ``pip``)."""
    from grimoire.cli.updater import extras_install_hint

    return f"Il manque {package}. Pour l'ajouter : {extras_install_hint([extra])}"
