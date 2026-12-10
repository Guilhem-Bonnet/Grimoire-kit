"""Credential paths, declared once for the two mechanisms that must agree.

An agent can reach a secret two ways, and each is caught by a different
mechanism:

- opening the file with a read tool — caught by the host's declarative
  permission table, at no runtime cost;
- naming it inside a shell command — caught by the ``pre_tool_use`` decision,
  which costs a process per call.

Both need the same list. When they were written separately they drifted
immediately: the regexes covered nine families, the deny globs six, and the
three missing ones (``.npmrc``, ``credentials.json``, ``service-account*.json``
among them) were silently unprotected on the declarative side. Declaring each
family once, with both of its forms, is what keeps that from happening again.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Accepted before a match: start of string, whitespace, ``=``, ``/``, a
#: quote, or a Windows separator *glued to a path* (``app\\.env``,
#: ``C:\\.env``). Patterns are tested against paths *and* command lines.
#: Issue #724: a backslash right after a quote or a space is a regex escape
#: (``grep -E '\\.env\\b'``), not a path segment, so it is not an anchor.
_BEFORE = r"(?:^|[\s=/'\"]|(?<=[A-Za-z0-9_.~)])\\)"
#: Accepted after a match: end of string, whitespace, quote, ``/``, ``:``, or a
#: Windows separator followed by a path character — ``\\b`` in a grep pattern
#: is an escape, not ``.env`` opening a directory (#724).
_AFTER = r"(?=$|[\s'\"/:]|\\(?=[A-Za-z0-9_.~]))"
#: A Windows separator that opens a real path segment (same rule as above).
_WIN_SEP = r"\\(?=[A-Za-z0-9_.~])"


@dataclass(frozen=True, slots=True)
class SecretRule:
    """One family of credential path, in both forms it must be expressed in."""

    name: str
    pattern: str
    """Regex for the runtime decision, matched against paths and command lines."""
    globs: tuple[str, ...]
    """Gitignore-style globs for a host's declarative permission table."""
    samples: tuple[str, ...] = ()
    """Concrete names the family catches, when ``globs`` cannot be turned into one by
    substituting ``*`` (negated character classes). Empty: derived from ``globs``."""


#: Versioned *templates* of an env file: they document the variable names and, by
#: convention, hold no value. A real env file never carries one of these suffixes
#: (``.env.local``, ``.env.production``). The list is closed on purpose, never a
#: heuristic: any other suffix, known or not, stays a secret. Ambiguous names stay
#: blocked too: ``.env.example.local`` is a local override of a template (it can hold
#: values) and ``.env.examples`` is not the template.
DOTENV_TEMPLATE_SUFFIXES: tuple[str, ...] = ("example", "sample", "template", "dist", "defaults")

_TEMPLATE_ALT = "|".join(DOTENV_TEMPLATE_SUFFIXES)

#: ``.env.<suffix>`` is a secret unless ``<suffix>`` is *exactly* a template word.
#: A template word followed by further dotted parts (``.env.example.local``) is a
#: secret again. Plain negative lookahead and alternation only: the source is also
#: compiled as a JavaScript ``RegExp`` by the opencode plugin.
_DOTENV_VARIANT_PATTERN = (
    rf"{_BEFORE}\.env\.(?:(?!(?:{_TEMPLATE_ALT}){_AFTER})[a-z0-9_-]+"
    rf"|(?:{_TEMPLATE_ALT})(?:\.[a-z0-9_-]+)+){_AFTER}"
)


def _dotenv_variant_globs() -> tuple[str, ...]:
    """Deny globs for the env variants *minus* the template names.

    A deny list has no negation (deny always wins over allow), so the exclusion is
    spelled with negated character classes, one trie node at a time: after the
    prefix ``.env.exa`` of ``example``, anything whose next character is not ``m`` is
    denied, and so is anything that runs past the whole word (``.env.example?*``,
    which covers ``.env.example.local``). A name that is a strict prefix of a
    template (``.env.default``, ``.env.exam``) is not a template either: it gets its
    own literal glob.
    """
    trie: dict[str, set[str]] = {"": set()}
    for word in DOTENV_TEMPLATE_SUFFIXES:
        for i, char in enumerate(word):
            trie.setdefault(word[:i], set()).add(char)
            trie.setdefault(word[: i + 1], set())
    globs: list[str] = []
    for prefix, children in trie.items():
        if prefix in DOTENV_TEMPLATE_SUFFIXES:
            globs.append(f"**/.env.{prefix}?*")
        else:
            globs.append(f"**/.env.{prefix}[!{''.join(sorted(children))}]*")
            if prefix:
                globs.append(f"**/.env.{prefix}")  # a strict prefix of a template is a real name
    return tuple(globs)


SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule("dotenv", rf"{_BEFORE}\.env{_AFTER}", ("**/.env",)),
    # Issue #724: the suffix of an env *file* is lower-case by convention
    # (``.env.local``, ``.env.production``). The runtime decision discards a
    # match whose suffix carries an upper-case letter (``.env.CLAUDE_CODE_TMPDIR``
    # is a jq field, not a file) — in ``classify_tool``, not here: these
    # sources are also compiled by the opencode plugin as JavaScript ``RegExp``
    # with the ``i`` flag, which has no inline ``(?-i:…)`` group.
    # The versioned templates (``.env.example``…) are not secrets, see
    # :data:`DOTENV_TEMPLATE_SUFFIXES`: an agent needs them to learn the variable names.
    SecretRule(
        "dotenv-variant",
        _DOTENV_VARIANT_PATTERN,
        _dotenv_variant_globs(),
        samples=(".env.local", ".env.production"),
    ),
    SecretRule("npmrc", rf"{_BEFORE}\.npmrc{_AFTER}", ("**/.npmrc",)),
    SecretRule("pypirc", rf"{_BEFORE}\.pypirc{_AFTER}", ("**/.pypirc",)),
    SecretRule(
        "ssh-key",
        rf"{_BEFORE}id_(?:rsa|ed25519|ecdsa){_AFTER}",
        ("**/id_rsa", "**/id_ed25519", "**/id_ecdsa"),
    ),
    # A *directory* named secret(s): the separator must open a path segment —
    # ``'secret\|recursive'`` in a grep pattern is a word, not a path (#724).
    SecretRule("secrets-dir", rf"{_BEFORE}secrets?(?:/|{_WIN_SEP})", ("**/secret/**", "**/secrets/**")),
    SecretRule(
        "key-material",
        r"\.(?:pem|p12|pfx|keystore|jks)" + _AFTER,
        ("**/*.pem", "**/*.p12", "**/*.pfx", "**/*.keystore", "**/*.jks"),
    ),
    SecretRule(
        "credentials-file",
        rf"{_BEFORE}credentials(?:\.json|\.yaml|\.yml)?{_AFTER}",
        ("**/credentials", "**/credentials.json", "**/credentials.yaml", "**/credentials.yml"),
    ),
    # #876 lot 1, verrou 15 : la clé qui, avec le jeton de session, autorise le cockpit à accorder un mandat à
    # l'orchestrateur. Elle vit sous ``~/.grimoire/control/`` ; un agent ne la lit pas (la lire, c'est pouvoir
    # se faire passer pour l'humain du cockpit).
    SecretRule("cockpit-key", rf"{_BEFORE}cockpit-key{_AFTER}", ("**/cockpit-key",)),
    # Le journal d'autorité du mandat porte les identifiants de session que l'orchestrateur doit prouver : le lire,
    # c'est pouvoir reprendre celui d'un orchestrateur ou d'un relecteur. Les autres journaux d'autorité restent lisibles.
    SecretRule(
        "mandate-journal", rf"{_BEFORE}mandates\.authority\.jsonl{_AFTER}", ("**/mandates.authority.jsonl",)
    ),
    SecretRule(
        "service-account",
        rf"{_BEFORE}service-account[a-z0-9_-]*\.json{_AFTER}",
        ("**/service-account*.json",),
    ),
)


def secret_patterns() -> tuple[str, ...]:
    """Regexes for the runtime decision."""
    return tuple(rule.pattern for rule in SECRET_RULES)


def secret_read_globs() -> tuple[str, ...]:
    """Globs for a declarative permission table, deduplicated, order kept."""
    seen: list[str] = []
    for rule in SECRET_RULES:
        for glob in rule.globs:
            if glob not in seen:
                seen.append(glob)
    return tuple(seen)
