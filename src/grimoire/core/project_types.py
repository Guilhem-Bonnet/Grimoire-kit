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

#: Every archetype id ``project-context.yaml`` may name. The Rust port keeps its own copy (``KNOWN_ARCHETYPES``).
KNOWN_ARCHETYPES: frozenset[str] = frozenset({
    "agentic-standard", "creative-studio", "features", "fix-loop", "infra-ops",
    "meta", "minimal", "platform-engineering", "stack", "web-app",
})
