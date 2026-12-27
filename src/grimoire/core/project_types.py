"""Shared project type and archetype constants."""

from __future__ import annotations

VALID_PROJECT_TYPES: tuple[str, ...] = (
    "webapp",
    "api",
    "service",
    "infrastructure",
    "library",
    "framework",
    "cli",
    "generic",
    "meta",
)

#: The archetypes shipped with the kit. A project may also carry its own.
KNOWN_ARCHETYPES: frozenset[str] = frozenset({
    "agentic-standard", "creative-studio", "features", "fix-loop", "infra-ops",
    "meta", "minimal", "platform-engineering", "stack", "web-app",
})
