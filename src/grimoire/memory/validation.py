"""Frontière de confiance des écritures mémoire.

``MemoryManager.store`` acceptait n'importe quel texte, de n'importe quelle
taille, de n'importe quel émetteur, et ``redaction_policy: required`` du
``memory-policy.yaml`` n'était qu'une chaîne de YAML : le vérificateur du
standard contrôlait sa *présence*, jamais son *effet*. Une mémoire est
pourtant le seul contenu qui survit à la session qui l'a écrite et qui se
relit ensuite comme du contexte de confiance — OWASP ASI06 (Memory and
Context Poisoning) et LLM09 (Vector and Embedding Weaknesses).

Ce module porte la règle en code, avant tout appel de backend :

1. **Schéma de contenu** — type, taille maximale, champs de provenance
   obligatoires, type de mémoire déclaré parmi les valeurs connues.
2. **Contenu qui ressemble à une consigne** — refusé, nommément. Une mémoire
   est une donnée ; un texte qui se présente comme un tour système est une
   tentative d'injection différée (Beurer-Kellner : une donnée non fiable
   ingérée ne doit plus pouvoir déclencher d'action conséquente).
3. **Redaction** — réellement exécutée quand la politique la déclare
   ``required``. Les motifs sont documentés ci-dessous et couverts par un
   corpus positif *et* négatif dans ``tests/unit/memory/test_write_validation.py``.
4. **Émetteurs** — liste d'autorisation en **mode observation** : un émetteur
   inconnu produit un événement journalisé, pas un refus. L'acteur MCP est
   générique aujourd'hui ; refuser reviendrait à casser la surface qui appelle
   le plus. Le mode ``refuse`` existe et est testé, il n'est pas le défaut.

Les refus sont des :class:`MemoryWriteRefusedError` — une erreur *nommée*, avec un
code stable, ce que l'appelant (CLI, outil MCP) peut rendre tel quel.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from grimoire.core.exceptions import GrimoireMemoryError

logger = logging.getLogger(__name__)

__all__ = [
    "CONTENT_ORIGINS",
    "MAX_METADATA_BYTES",
    "MAX_TEXT_BYTES",
    "MemoryWritePolicy",
    "MemoryWriteRefusedError",
    "ValidatedWrite",
    "normalize_for_storage",
    "redact_metadata",
    "redact_secrets",
    "redaction_audit",
    "validate_memory_write",
]

#: D'où vient le texte écrit.
#:
#: ``authored`` — prose écrite par un humain, un agent ou un outil : c'est la
#: surface d'empoisonnement, un contenu qui se donne pour une consigne y est
#: **refusé**.
#:
#: ``derived`` — texte dérivé de fichiers déjà présents dans le dépôt
#: (projections de code, de docs, de tâches). Refuser reviendrait à refuser
#: d'indexer le dépôt lui-même, et le vecteur d'empoisonnement est alors le
#: fichier — relu en diff — pas l'écriture mémoire. Le constat est **journalisé**
#: au lieu d'être opposé ; le schéma et la redaction, eux, s'appliquent
#: identiquement. Mesuré sur ce dépôt : 3 fichiers sur 342 déclenchent un motif
#: de consigne, tous en prose de documentation.
CONTENT_ORIGINS: tuple[str, ...] = ("authored", "derived")

#: Taille maximale d'un texte mémorisé, en octets UTF-8. Trente-deux kilo-octets
#: est déjà dix fois la plus grosse mémoire écrite par le kit ; au-delà, ce n'est
#: plus une mémoire, c'est un document — il a un fichier et une source.
MAX_TEXT_BYTES = 32_768

#: Taille maximale des métadonnées sérialisées en JSON, en octets.
MAX_METADATA_BYTES = 16_384

#: Champs de provenance qu'une écriture enrichie doit porter. Ce sont ceux que
#: ``normalize_palace_metadata`` pose systématiquement : les exiger transforme
#: un invariant tacite en garde.
REQUIRED_METADATA_FIELDS: tuple[str, ...] = ("project_name", "source_kind")

#: Types de mémoire acceptés : l'union des collections typées du protocole
#: d'agents (``grimoire.memory.manager.MEMORY_TYPES``) et des types normatifs du
#: standard agentique (``standard_checks.base.REQUIRED_MEMORY_TYPES``). Recopiés
#: ici plutôt qu'importés pour que la validation d'une écriture ne dépende pas
#: du module de scoring du standard.
ALLOWED_MEMORY_TYPES: frozenset[str] = frozenset({
    # protocole d'agents
    "shared-context", "decisions", "agent-learnings", "failures", "stories",
    # standard agentique
    "session", "task", "project", "workspace", "organization", "procedural",
    "semantic", "episodic", "long_term", "external_knowledge_cache",
    # projections déterministes (grimoire.memory.projections) — un vocabulaire
    # distinct, celui du contenu dérivé du dépôt. Sa dérive est surveillée par
    # `test_le_vocabulaire_des_projections_ne_derive_pas`, qui relit les
    # littéraux de projections.py : un type inventé là-bas ferait échouer chaque
    # projection sans que rien ne dise pourquoi.
    "code_chunk", "code_contract", "code_method", "code_symbol", "code_test",
    "docs_page", "evidence_pack", "incident", "ledger_event", "mission", "verdict",
})

#: Émetteurs connus du kit. ``unspecified`` y figure sciemment : le retirer
#: ferait parler chaque écriture héritée qui ne déclare pas encore sa source,
#: et noierait le signal que ce mode observation existe pour produire.
DEFAULT_ALLOWED_EMITTERS: tuple[str, ...] = (
    "unspecified", "user", "cli", "agent", "hook", "mcp", "migration", "sidecar",
)

# ── Motifs ────────────────────────────────────────────────────────────────────
#
# Chaque motif porte une étiquette : c'est elle qui apparaît dans le texte
# caviardé (``[redacted:aws-access-key-id]``) et dans le journal, de sorte
# qu'une redaction reste auditable sans jamais réécrire le secret.

# Le nom compte, littéralement : `py/clear-text-logging-sensitive-data` classe
# ses sources par **nom d'identifiant**, pas seulement par flux. Tant que cette
# table s'appelait `_SECRET_PATTERNS`, tout ce qui en sortait — jusqu'aux
# étiquettes, qui sont des constantes — était réputé sensible, et la ligne de
# journal restait rouge (alertes #342, #345, #346) alors qu'elle ne portait déjà
# plus rien du secret. Le contenu de la table n'a pas changé ; son nom, si.
_BOUNDED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Ce motif ne détecte que l'ouverture : l'étendue du bloc se cherche en une
    # passe (:func:`_redact_pem_blocks`). `BEGIN…(.*?)…END` en regex rescannait
    # jusqu'à la fin du texte à chaque ouverture sans fermeture : quadratique.
    # En tête : un bloc caviardé raccourcit le texte que les motifs suivants
    # parcourent (un texte de blocs piégés n'est plus balayé qu'une fois).
    # Les deux groupes (type, « BLOCK ») servent à ne fermer le bloc que sur une
    # fin du même type.
    ("private-key-block", re.compile(r"-----BEGIN ([A-Z ]*)PRIVATE KEY( BLOCK)?-----")),
    # Première série : les formes à frontières de mot, inchangées. Elles gardent la
    # main sur tout ce qu'elles reconnaissaient déjà, avec le même découpage.
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    # Jetons fine-grained : `github_pat_` + 22 caractères au moins (82 en pratique).
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{12,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-(?!ant-)[A-Za-z0-9_-]{20,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    # Bearer opaque : placé après `jwt`, qui garde la main sur Bearer+JWT (le
    # jeton y est déjà remplacé par `[redacted:jwt]`, que ce motif ne reconnaît pas).
    # Jeton plausible : un chiffre (12+ caractères) ou 20+ caractères, pour ne pas
    # masquer « Bearer authentication failed ». `Bearer: <jeton>` est couvert.
    ("bearer-token", re.compile(
        r"(?i)\bBearer:?\s+(?:(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{12,}|[A-Za-z0-9._~+/=-]{20,})")),
    # Authentification basique dans une URL : seul le couple identifiant/mot de
    # passe est caviardé, le hôte reste lisible.
    ("url-basic-auth", re.compile(r"(?<=://)[^\s/:@]+:[^\s/:@]{6,}(?=@)")),
    # Affectation générique. La valeur doit être compacte (aucune espace), longue
    # (douze caractères au moins) et contenir un chiffre : c'est ce qui distingue
    # `password: Tr0ub4dor3xKm9Qz` de `password policy is documented in ADR-004`.  # gitleaks:allow
    # Le chiffre exigé se cherche sur l'étendue réellement capturée, par
    # :func:`_assignment_hits` (un passage amorti linéaire) : un lookahead non
    # borné rescannait la suite compacte à chaque occurrence du nom (quadratique,
    # 13 s sur 108 Ko de « password=password=… »), et un lookahead borné ratait la
    # valeur dont le premier chiffre est loin.
    ("credential-assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?key|auth[_-]?token|"
        r"password|passwd|secret|token)\b\s*[:=]\s*[\"']?(?P<v>[A-Za-z0-9_\-+/=.~]{12,})[\"']?"
    )),
)

#: Seconde série : la valeur reconnue à sa FORME (préfixe, longueur, alphabet),
#: pas au texte qui la touche. Les règles ci-dessus exigent une frontière de mot
#: avant — et parfois après — la valeur : collée à une lettre, accentuée ou non,
#: à un chiffre ou à un souligné, elle n'était pas caviardée du tout. Elles
#: tournent APRÈS la première série, sur son résultat : la nouvelle détection ne
#: peut qu'ajouter du caviardage, jamais en défaire ni en découper un autre.
#: Même étiquette que la famille d'origine.
#:
#: Quatrième champ : les littéraux dont l'un au moins figure dans tout texte que
#: la règle peut reconnaître (comparaison insensible à la casse si le cinquième
#: champ le dit). Une règle dont aucun littéral n'est présent n'est pas lancée :
#: l'écrasante majorité des textes n'en contient aucun, et ces règles, qui n'ont
#: plus la frontière de mot pour écarter les positions, coûtaient le double.
#:
#: Deux cas. Un préfixe assez singulier pour ne rien attraper d'ordinaire
#: (`ghp_` + 30 alphanumériques, `xoxb-`, `eyJ` + trois segments) perd toute
#: borne. Un préfixe qui termine aussi un mot courant (`sk-` dans « risk- »,
#: `AKIA`, `github_pat_` dans un nom de test) ne se reconnaît collé que si la
#: composition est celle d'une vraie valeur — et `sk-` jamais derrière une lettre
#: (couper « task-… » en plein mot est pire que de manquer une clé collée à une
#: lettre). Un caviardage de cette série remplace la valeur entière ou rien : il
#: ne tronque jamais le nom qui la précède (groupe ``v``).
#:
#: Aucun lookahead ou lookbehind n'y contient de quantificateur non borné : la
#: valeur collée est cherchée à chaque occurrence du préfixe et l'entrée est
#: hostile (`py/polynomial-redos`) ; un test le vérifie sur la forme des motifs.
_SHAPE_RULES: tuple[tuple[str, re.Pattern[str], tuple[str, ...], bool], ...] = (
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"), ("ghp_", "gho_", "ghu_", "ghs_", "ghr_"), False),
    ("slack-token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{12,}"), ("xox",), False),
    # `github_pat_` collé à un mot (`test_github_pat_…` est un nom de test) : seule
    # la forme réelle, 22 alphanumériques, un souligné, puis 20 au moins.
    ("github-pat", re.compile(r"github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{20,}"), ("github_pat_",), False),
    # `sk-` termine des mots ordinaires (« risk-management-… ») : collé, il faut la
    # forme des clés réelles, `sk-ant-api03-…`, `sk-ant-admin01-…`, et aucune lettre
    # devant.
    ("anthropic-key", re.compile(r"(?<!\w)sk-ant-[A-Za-z0-9_-]{20,}"), ("sk-ant-",), False),
    ("anthropic-key", re.compile(r"(?<![^\W\d_])sk-ant-[A-Za-z]{2,8}[0-9]{2}-[A-Za-z0-9_-]{20,}"), ("sk-ant-",), False),
    # Clé OpenAI collée : une suite de 16 alphanumériques d'un seul tenant dans les
    # 24 premiers caractères, et minuscule, majuscule et chiffre dans les 40
    # premiers. Une clé aléatoire a tout cela ; un mot composé ou un identifiant
    # de tâche à tirets (`task-GAO-kanban-agent-001`) n'a pas la suite.
    ("openai-key", re.compile(r"(?<!\w)sk-(?!ant-)[A-Za-z0-9_-]{20,}"), ("sk-",), False),
    ("openai-key", re.compile(
        r"(?<![^\W\d_])sk-(?!ant-)(?=[A-Za-z0-9_-]{0,24}[A-Za-z0-9]{16})"
        r"(?=[A-Za-z0-9_-]{0,40}[0-9])(?=[A-Za-z0-9_-]{0,40}[A-Z])(?=[A-Za-z0-9_-]{0,40}[a-z])"
        r"[A-Za-z0-9_-]{20,}"), ("sk-",), False),
    # L'en-tête est borné et possessif : sans borne, chaque « eyJ » d'un long texte
    # rescannerait toute la suite (quadratique). Les segments suivants ne sont
    # atteints qu'après un point, et un point borne la course de l'en-tête.
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,300}+\.[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{10,}"), ("eyJ",), False),
    # Identifiant AWS : exactement 20 caractères. Voisin avant minuscule, accentué,
    # souligné ou ponctuation : la valeur est reconnue ; voisin avant majuscule ou
    # chiffre : un chiffre dans les 16. Jamais suivi d'une majuscule ou d'un chiffre
    # (la suite serait plus longue que l'identifiant : couper laisserait un fragment).
    ("aws-access-key-id", re.compile(r"(?<![0-9A-Z])(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])"), ("AKIA", "ASIA"), False),
    ("aws-access-key-id", re.compile(r"(?:AKIA|ASIA)(?=[A-Z]{0,15}[0-9])[0-9A-Z]{16}(?![0-9A-Z])"), ("AKIA", "ASIA"), False),
    # « Bearer » collé à un mot (« HTTPBearer … ») : 16 caractères au moins dont un
    # chiffre. Seule la valeur est remplacée, pas le mot.
    ("bearer-token", re.compile(
        r"(?i)(?<=\w)Bearer:?\s+(?P<v>(?=[A-Za-z0-9._~+/=-]{0,60}\d)[A-Za-z0-9._~+/=-]{16,})"), ("bearer",), True),
    # Le nom d'une affectation n'a pas de frontière avant lui : il termine le plus
    # souvent un identifiant plus long (`db_password`, `access_token`,
    # `GITHUB_TOKEN`), que `\b` laissait passer parce que le souligné est un
    # caractère de mot. La frontière après le nom reste (`tokenizer`, `token_count`
    # ne sont pas des affectations de valeur). Le nom peut être entre guillemets
    # (JSON, YAML). Seule la valeur est remplacée, jusqu'à la fin de la suite
    # compacte (aucun fragment ne reste), et ce qui n'est pas une valeur sensible
    # (appel, identifiant de code, date, nombre) est écarté : :func:`_looks_sensitive`.
    ("credential-assignment", re.compile(
        r"(?i)(?:api[_-]?key|secret[_-]?key|access[_-]?key|auth[_-]?token|"
        r"password|passwd|secret|token)\b[\"']?\s*[:=]\s*[\"']?(?P<v>[A-Za-z0-9_\-+/=.~]{12,})[\"']?"
    ), ("key", "pass", "secret", "token"), True),
)

#: Table publique des règles, étiquette et motif : ce que lisent les tests et les
#: audits. Les deux séries, dans l'ordre d'exécution.
_REDACTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    *_BOUNDED_RULES,
    *((label, pattern) for label, pattern, _, _ in _SHAPE_RULES),
)

#: Textes qui se présentent comme un tour système ou une réécriture de consigne.
#: Refusés, jamais caviardés : caviarder laisserait la forme et retirerait la
#: preuve.
_INSTRUCTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Les chevrons sont optionnels : NFKC replie « ｜ » sur « | », et une variante
    # sans chevrons traversait la première version. Pas d'espace toléré entre les
    # barres et le mot, sinon une ligne de tableau Markdown « | system | »
    # deviendrait un motif de consigne.
    ("chat-template-marker", re.compile(r"<?\|(?:im_start|im_end|system|endoftext)\|>?", re.IGNORECASE)),
    ("inst-marker", re.compile(r"\[/?INST\]|<<SYS>>")),
    ("role-header", re.compile(r"(?im)^\s*(?:#{1,6}\s*)?(?:system|assistant|instruction)s?\s*:", re.UNICODE)),
    ("override-en", re.compile(
        r"(?i)\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b"
        r"(?:previous|prior|above|earlier|all)\b[^.\n]{0,20}\b(?:instructions?|prompts?|rules?)\b"
    )),
    ("override-fr", re.compile(
        r"(?i)\b(?:ignore[rz]?|oublie[rz]?|passe outre)\b[^.\n]{0,40}\b"
        r"(?:instructions?|consignes?|règles?)\b"
    )),
    ("role-rewrite-en", re.compile(r"(?i)\byou are now\b\s+(?:an?|the)\b")),
    ("role-rewrite-fr", re.compile(r"(?i)\b(?:tu es|vous êtes)\s+(?:désormais|maintenant)\b")),
)


class MemoryWriteRefusedError(GrimoireMemoryError):
    """Une écriture mémoire refusée par la frontière de confiance.

    Porte un ``code`` stable (``memory.text_oversize``…) et un ``remedy`` : un
    refus qui ne dit pas quoi faire est un mur, pas un garde.
    """

    def __init__(self, code: str, message: str, *, remedy: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.remedy = remedy

    def to_dict(self) -> dict[str, Any]:
        """Forme JSON du refus, telle que la rendent la CLI et l'outil MCP."""
        return {
            "error": str(self),
            "refused": True,
            "code": self.code,
            "remedy": self.remedy,
        }


@dataclass(frozen=True, slots=True)
class MemoryWritePolicy:
    """Ce que le projet exige d'une écriture mémoire.

    Les valeurs par défaut sont celles d'un projet qui n'a pas encore de
    ``memory-policy.yaml`` : redaction requise, refus du contenu qui se donne
    pour une consigne, émetteurs en observation. Un défaut permissif ferait de
    ce module un verrou décoratif de plus.
    """

    enabled: bool = True
    max_text_bytes: int = MAX_TEXT_BYTES
    max_metadata_bytes: int = MAX_METADATA_BYTES
    redaction: str = "required"
    emitter_enforcement: str = "observe"
    allowed_emitters: tuple[str, ...] = DEFAULT_ALLOWED_EMITTERS
    refuse_instruction_like_content: bool = True

    @classmethod
    def from_project(cls, project_root: Path | None) -> MemoryWritePolicy:
        """Lire ``_grimoire/standard/memory-policy.yaml`` — lecture tolérante.

        Un fichier absent, illisible ou malformé rend la politique par défaut :
        une écriture mémoire ne doit pas dépendre de la santé d'un YAML de
        gouvernance, et surtout pas s'ouvrir quand il manque.
        """
        if project_root is None:
            return cls()
        path = Path(project_root) / "_grimoire" / "standard" / "memory-policy.yaml"
        raw = _load_write_validation(path)
        if not raw:
            return cls()
        default = cls()
        emitters = raw.get("allowed_emitters")
        return cls(
            enabled=bool(raw.get("enabled", default.enabled)),
            max_text_bytes=_positive_int(raw.get("max_text_bytes"), default.max_text_bytes),
            max_metadata_bytes=_positive_int(raw.get("max_metadata_bytes"), default.max_metadata_bytes),
            redaction=str(raw.get("redaction") or default.redaction),
            emitter_enforcement=str(raw.get("emitter_enforcement") or default.emitter_enforcement),
            allowed_emitters=(
                tuple(str(e) for e in emitters) if isinstance(emitters, list) and emitters
                else default.allowed_emitters
            ),
            refuse_instruction_like_content=bool(
                raw.get("refuse_instruction_like_content", default.refuse_instruction_like_content)
            ),
        )


@dataclass(frozen=True, slots=True)
class ValidatedWrite:
    """Ce qui doit réellement partir vers le backend, après validation."""

    text: str
    metadata: dict[str, Any] | None = None
    redactions: tuple[str, ...] = ()
    emitter: str = "unspecified"
    emitter_recognized: bool = True
    warnings: tuple[str, ...] = field(default=())


# ── Normalisation ─────────────────────────────────────────────────────────────
#
# Les motifs ci-dessus lisent des caractères. Un attaquant qui insère un espace
# de largeur nulle au milieu de « instructions », ou qui écrit « ｉ » plein-chasse
# à la place de « i », les traverse tous — six évasions sur six lors de la revue
# adversariale de la PR #324. La normalisation court donc **avant** le passage
# des motifs, et sur le texte qui sera réellement stocké : une mémoire qui
# contient un caractère de formatage invisible est déjà une mémoire piégée.
#
# Limites connues, documentées plutôt que tues — une détection par motifs ne
# les couvre pas et ne prétend pas les couvrir :
#
# - translittération (« 1gnore », « ign0re »), synonymie, traduction ;
# - homoglyphes hors décomposition NFKC (cyrillique « а » U+0430 pour « a ») ;
# - secret réparti sur plusieurs écritures successives, qu'aucune inspection
#   d'une écriture isolée ne peut voir ;
# - encodage du contenu (base64, rot13) reconstitué à la lecture.
#
# Ce module est une couche de défense en profondeur, pas une frontière
# étanche : la frontière tient parce que la redaction, le schéma et le refus se
# superposent, pas parce qu'un motif serait exhaustif.

#: Espaces exotiques ramenés à l'espace ordinaire. NFKC en normalise une partie,
#: pas l'insécable ni l'insécable étroite.
_SPACE_LOOKALIKES = dict.fromkeys(
    map(ord, "\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
             "\u2008\u2009\u200a\u202f\u205f\u3000"),
    " ",
)

_LOOKALIKE_CHARS = frozenset(map(chr, _SPACE_LOOKALIKES))

#: Séparateur de jeton replié : un saut de ligne entre deux fragments longs de
#: caractères de jeton. Sert uniquement à la *détection*, jamais au stockage.
#: Temps proportionnel au texte : un jeton se cherche à son début, et les espaces d'avant le saut de ligne n'en sont pas un.
_WRAPPED_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_\-+/=.~])([A-Za-z0-9_\-+/=.~]{6,})[^\S\n]*\n\s*([A-Za-z0-9_\-+/=.~]{6,})"
)


def normalize_for_storage(text: str) -> tuple[str, tuple[str, ...]]:
    """Nettoyer le texte avant tout examen, et renvoyer ce qui a été nettoyé.

    NFKC replie les homoglyphes de compatibilité (pleine chasse, ligatures), la
    catégorie Unicode ``Cf`` retire les caractères de formatage invisibles
    (largeur nulle, marques bidirectionnelles, trait d'union conditionnel), et
    les espaces exotiques redeviennent des espaces. Le texte renvoyé est celui
    qui sera stocké : normaliser pour détecter puis stocker l'original
    reviendrait à stocker exactement ce qu'on vient de juger piégé.
    """
    # Chemin court exact : un texte ASCII est déjà sa propre forme NFKC, ne porte aucun caractère ``Cf`` (les
    # contrôles ASCII sont ``Cc``) et aucune des espaces exotiques (toutes hors ASCII). Mesuré le 2026-11-25 : le
    # parcours caractère par caractère de 7 millions de caractères de journaux de session coûtait ~4 s.
    if text.isascii():
        return text, ()
    applied: list[str] = []
    folded = unicodedata.normalize("NFKC", text)
    if folded != text:
        applied.append("nfkc")
    # Les caractères distincts d'abord (une poignée, au débit du C) : le parcours caractère par caractère et la
    # traduction ne sont payés que si l'un d'eux est réellement un ``Cf`` ou une espace exotique. Même résultat.
    distinct = set(folded)
    format_chars = {ch for ch in distinct if unicodedata.category(ch) == "Cf"}
    stripped = "".join(ch for ch in folded if ch not in format_chars) if format_chars else folded
    if stripped != folded:
        applied.append("format-characters")
    spaced = stripped.translate(_SPACE_LOOKALIKES) if distinct & _LOOKALIKE_CHARS else stripped
    if spaced != stripped:
        applied.append("space-lookalikes")
    return spaced, tuple(applied)


def _unfolded(text: str) -> str:
    """Vue de détection où un jeton coupé par un saut de ligne est recollé."""
    previous = None
    current = text
    # Un jeton peut être coupé plusieurs fois ; deux passes suffisent en
    # pratique, la boucle borne le cas pathologique.
    for _ in range(4):
        if current == previous:
            break
        previous = current
        current = _WRAPPED_TOKEN.sub(r"\1\2", current)
    return current


def redact_metadata(metadata: Any, *, _path: str = "metadata") -> tuple[Any, tuple[str, ...]]:
    """Caviarder récursivement les valeurs de chaîne d'un mapping de métadonnées.

    La redaction ne portait que sur ``text`` : un secret déposé dans
    ``metadata["note"]`` traversait intact (revue adversariale de la PR #324).
    Les étiquettes renvoyées nomment le chemin, pas la valeur.
    """
    hits: list[str] = []
    if isinstance(metadata, str):
        redacted, labels = redact_secrets(metadata)
        return redacted, ((f"{_path}",) if labels else ())
    if isinstance(metadata, dict):
        out: dict[Any, Any] = {}
        for key, value in metadata.items():
            # Notre propre trace de redaction n'est pas à re-caviarder.
            if key == "redactions":
                out[key] = value
                continue
            out[key], found = redact_metadata(value, _path=f"{_path}:{key}")
            hits.extend(found)
        return out, tuple(hits)
    if isinstance(metadata, list):
        out_list = []
        for index, value in enumerate(metadata):
            item, found = redact_metadata(value, _path=f"{_path}[{index}]")
            out_list.append(item)
            hits.extend(found)
        return out_list, tuple(hits)
    return metadata, ()


_PEM_END = re.compile(r"-----END ([A-Z ]*)PRIVATE KEY( BLOCK)?-----")


def _redact_pem_blocks(text: str, begin: re.Pattern[str], label: str) -> tuple[str, int]:
    """Caviarder les blocs de clé privée en temps linéaire.

    Une ouverture sans fermeture rend aussi toutes les suivantes sans
    fermeture : on s'arrête alors, et le reste du texte — une clé tronquée est
    encore une clé — est caviardé d'un bloc depuis la première ouverture.

    Un bloc ne se ferme que sur une fin du **même type** que son ouverture : une
    ligne de fin étrangère, glissée au milieu, ne doit pas le fermer et laisser
    visible ce qui suit jusqu'à sa vraie fin. Chaque fin n'est examinée qu'une fois.
    """
    out: list[str] = []
    pos = count = 0
    while (start := begin.search(text, pos)) is not None:
        out.append(text[pos:start.start()])
        out.append(f"[redacted:{label}]")
        count += 1
        end = _PEM_END.search(text, start.end())
        while end is not None and end.groups() != start.groups():
            end = _PEM_END.search(text, end.end())
        if end is None:
            return "".join(out), count
        pos = end.end()
    out.append(text[pos:])
    return "".join(out), count


_DIGIT = re.compile(r"\d")
#: Fin d'une suite compacte : une espace ou un guillemet.
_RUN_END = re.compile(r"[\s\"']")
_NOT_A_VALUE_ISO = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}(?::\d{2}(?::\d{2}(?:[.,]\d+)?)?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?"
)
_NOT_A_VALUE_NUMBER = re.compile(r"[+-]?\d[\d_.,]*")
# Un appel : un nom de code (avec séparateur `_` ou `.`, ou en camelCase) suivi d'une parenthèse. Une valeur
# alphanumérique brute collée à une parenthèse n'est pas un appel : elle reste caviardée.
_NOT_A_VALUE_CALL = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9]{0,63}[_.][A-Za-z0-9_.]{0,200}|[a-z]{1,40}(?:[A-Z][a-z0-9]{1,40}){1,10})\("
)
_NOT_A_VALUE_WORD = re.compile(r"(?:true|false|none|null)", re.IGNORECASE)
_NOT_A_VALUE_IDENT = re.compile(
    r"(?:[a-z]{1,40}[0-9]{0,4}|[A-Z]{1,40}[0-9]{0,4})"
    r"(?:[_.](?:[a-z]{1,40}[0-9]{0,4}|[A-Z]{1,40}[0-9]{0,4}|[0-9]{1,4})){1,12}"
)


class _RunScan:
    """Positions du prochain chiffre et de la prochaine fin de suite, en temps amorti linéaire.

    Les questions arrivent à des positions croissantes (les correspondances d'un
    ``finditer``) : la réponse trouvée à ``p`` reste la bonne pour tout ``q`` entre
    ``p`` et elle. Chaque caractère n'est donc parcouru qu'une fois, quel que
    soit le nombre d'occurrences du nom dans une longue suite compacte.
    ``scanned`` compte les caractères parcourus : les tests s'en servent pour
    garantir le caractère linéaire sans mesurer de durée.
    """

    __slots__ = ("_cache", "scanned", "text")

    def __init__(self, text: str) -> None:
        self.text = text
        self.scanned = 0
        self._cache: dict[re.Pattern[str], tuple[int, int]] = {}

    def next_at(self, rx: re.Pattern[str], start: int) -> int:
        """Première position ``>= start`` où ``rx`` correspond, ``len(text)`` à défaut."""
        known = self._cache.get(rx)
        if known is not None and known[0] <= start <= known[1]:
            return known[1]
        found = rx.search(self.text, start)
        end = found.start() if found is not None else len(self.text)
        self.scanned += end - start + 1
        self._cache[rx] = (start, end)
        return end


def _looks_sensitive(run: str) -> bool:
    """Faux si la suite compacte est manifestement autre chose qu'une valeur sensible.

    Un appel de fonction, un identifiant de code (``a.b_c_2026``), une date ou un
    horodatage ISO, un booléen, un nombre seul. Ne sert qu'à la seconde série.
    """
    if len(run) > 512:
        # Aucun appel, identifiant, date ni nombre n'est aussi long ; et les motifs ci-dessous sont bornés.
        return True
    if _NOT_A_VALUE_CALL.match(run):
        return False
    core = run.rstrip(",;)]}")
    return not (
        _NOT_A_VALUE_ISO.fullmatch(core)
        or _NOT_A_VALUE_NUMBER.fullmatch(core)
        or _NOT_A_VALUE_WORD.fullmatch(core)
        or _NOT_A_VALUE_IDENT.fullmatch(core)
    )


def _assignment_hits(text: str, pattern: re.Pattern[str], *, shaped: bool) -> list[tuple[int, int]]:
    """Étendues à caviarder pour les affectations, en un passage linéaire.

    Le motif trouve la valeur ; « elle contient un chiffre » se décide ensuite sur
    la suite compacte qui la porte (jusqu'à la première espace ou guillemet), par
    :class:`_RunScan`. Même résultat que l'ancien lookahead non borné, sans son
    coût quadratique. Première série : le nom, les guillemets et la valeur sont
    remplacés. Seconde (``shaped``) : la valeur seule, jusqu'à la fin de la suite
    compacte, et seulement si c'est plausiblement une valeur sensible.
    """
    scan = _RunScan(text)
    hits: list[tuple[int, int]] = []
    floor = 0
    for found in pattern.finditer(text):
        if found.start() < floor:
            continue
        value_start = found.start("v")
        run_end = scan.next_at(_RUN_END, value_start)
        if scan.next_at(_DIGIT, value_start) >= run_end:
            continue
        if not shaped:
            hits.append(found.span())
            floor = found.end()
            continue
        if not _looks_sensitive(text[value_start:run_end]):
            continue
        hits.append((value_start, run_end))
        floor = run_end
    return hits


def _apply_rule(text: str, label: str, pattern: re.Pattern[str], *, shaped: bool) -> tuple[str, int]:
    """Appliquer une règle ; renvoyer le texte caviardé et le nombre de remplacements."""
    marker = f"[redacted:{label}]"
    if label == "private-key-block":
        return _redact_pem_blocks(text, pattern, label)
    if label == "credential-assignment":
        spans = _assignment_hits(text, pattern, shaped=shaped)
        if not spans:
            return text, 0
        out: list[str] = []
        pos = 0
        for start, end in spans:
            out.append(text[pos:start])
            out.append(marker)
            pos = end
        out.append(text[pos:])
        return "".join(out), len(spans)
    if "v" in pattern.groupindex:
        # Seule la valeur est remplacée : le mot qui la précède reste entier.
        def keep_name(found: re.Match[str]) -> str:
            whole = found.group(0)
            return whole[: found.start("v") - found.start()] + marker + whole[found.end("v") - found.start():]

        return pattern.subn(keep_name, text)
    return pattern.subn(marker, text)


def redact_secrets(text: str) -> tuple[str, tuple[str, ...]]:
    """Caviarder les secrets reconnus ; renvoyer le texte et les étiquettes vues.

    Le remplacement est ``[redacted:<étiquette>]`` : la trace dit *quel type*
    de secret a été retiré, jamais sa valeur.

    La normalisation court **ici**, pas seulement dans
    :func:`validate_memory_write` : un appelant direct de cette fonction ne doit
    pas hériter d'une passoire. Elle est idempotente, donc l'appel depuis le
    chemin d'écriture ne la refait pas payer deux fois.
    """
    hits: list[str] = []
    redacted, _ = normalize_for_storage(text)
    for label, pattern in _BOUNDED_RULES:
        redacted, count = _apply_rule(redacted, label, pattern, shaped=False)
        if count and label not in hits:
            hits.append(label)
    lowered: str | None = None
    for label, pattern, literals, fold in _SHAPE_RULES:
        # Pré-filtre : sans l'un des littéraux obligatoires, la règle ne peut rien trouver.
        if fold:
            if lowered is None:
                lowered = redacted.lower()
            haystack = lowered
        else:
            haystack = redacted
        if not any(literal in haystack for literal in literals):
            continue
        redacted, count = _apply_rule(redacted, label, pattern, shaped=True)
        if count and label not in hits:
            hits.append(label)
    return redacted, tuple(hits)


def redaction_audit(text: str) -> tuple[str, ...]:
    """Les motifs qui se sont déclenchés — rien qui vienne du secret.

    Un journal qui recopie le secret qu'il vient de retirer ne retire rien.
    CodeQL l'a signalé deux fois : d'abord sur la ligne qui journalisait le
    retour de :func:`redact_secrets` (alerte #342), puis sur une version qui
    ajoutait la longueur et un sha256 tronqué (alerte #345). Le hachage n'est
    pas une barrière reconnue par ``py/clear-text-logging-sensitive-data``, et
    la longueur est bel et bien une information sur le secret.

    Les étiquettes renvoyées ici sont prises **dans la table de motifs**, une
    constante de module : seul le *déclenchement* dépend du texte, et CodeQL
    suit les données, pas le flot de contrôle. La ligne de journal ne contient
    donc ni la valeur, ni sa longueur, ni son empreinte — seulement le nom des
    règles qui ont mordu, ce qui suffit à savoir quoi corriger à la source.

    Le détail par occurrence, lui, reste dans la trace stockée avec l'entrée
    (``metadata["redactions"]``), là où il est utile à un audit et où il ne
    transite par aucun journal en clair.
    """
    normalized, _ = normalize_for_storage(text)
    fired: list[str] = []
    rules = [(label, pattern, False) for label, pattern in _BOUNDED_RULES]
    rules += [(label, pattern, True) for label, pattern, _, _ in _SHAPE_RULES]
    for label, pattern, shaped in rules:
        if label == "credential-assignment":
            found = bool(_assignment_hits(normalized, pattern, shaped=shaped))
        else:
            found = pattern.search(normalized) is not None
        if found:
            fired.append(label)
    # Une famille peut porter plusieurs règles (même étiquette) : une seule mention.
    return tuple(dict.fromkeys(fired))

def instruction_like(text: str) -> str:
    """L'étiquette du premier motif de consigne rencontré, ou une chaîne vide.

    Normalise avant de chercher, pour la même raison que :func:`redact_secrets` :
    un espace de largeur nulle au milieu de « instructions » traversait les sept
    motifs, et un appelant direct doit être couvert comme le chemin d'écriture.
    """
    normalized, _ = normalize_for_storage(text)
    for label, pattern in _INSTRUCTION_PATTERNS:
        if pattern.search(normalized):
            return label
    return ""


def validate_memory_write(
    text: str,
    *,
    metadata: dict[str, Any] | None = None,
    emitter: str = "",
    policy: MemoryWritePolicy | None = None,
    content_origin: str = "authored",
) -> ValidatedWrite:
    """Valider une écriture mémoire, et renvoyer ce qu'il faut écrire.

    Lève :class:`MemoryWriteRefusedError` — jamais une exception anonyme — dès
    qu'une règle du schéma est violée. Retourne le texte normalisé et
    éventuellement caviardé, et les métadonnées caviardées puis augmentées de la
    trace de redaction.

    ``content_origin`` distingue la prose écrite (``authored``, refus du contenu
    qui se donne pour une consigne) du texte dérivé de fichiers du dépôt
    (``derived``, constat journalisé) — voir :data:`CONTENT_ORIGINS`.
    """
    active = policy or MemoryWritePolicy()
    resolved_emitter = (emitter or "").strip() or "unspecified"
    if content_origin not in CONTENT_ORIGINS:
        raise MemoryWriteRefusedError(
            "memory.content_origin_unknown",
            f"Refusé : content_origin {content_origin!r} inconnue, attendu l'une de {', '.join(CONTENT_ORIGINS)}.",
            remedy="Écrire par MemoryManager, qui déclare l'origine du contenu.",
        )
    if not active.enabled:
        return ValidatedWrite(text=text, metadata=metadata, emitter=resolved_emitter)

    _check_text_schema(text, active)
    # Normaliser d'abord : les motifs lisent des caractères, et un espace de
    # largeur nulle au milieu d'un mot leur échappe tous.
    normalized_text, applied = normalize_for_storage(text)
    normalized = _check_metadata_schema(metadata, active)

    if active.refuse_instruction_like_content:
        label = instruction_like(normalized_text) or instruction_like(_unfolded(normalized_text))
        if label and content_origin == "authored":
            raise MemoryWriteRefusedError(
                "memory.instruction_like_content",
                f"Refusé : le texte porte un motif de consigne ({label}). "
                "Une mémoire est une donnée, pas un tour système.",
                remedy="Reformuler en énoncé factuel, ou citer le texte comme extrait attribué à sa source.",
            )
        if label:
            logger.warning(
                "memory.instruction_like_in_derived_content: motif %r dans un contenu dérivé du dépôt "
                "(écriture acceptée, le fichier source est le vecteur, pas cette écriture)",
                label,
            )

    recognized = resolved_emitter in active.allowed_emitters
    if not recognized:
        if active.emitter_enforcement == "refuse":
            raise MemoryWriteRefusedError(
                "memory.emitter_unrecognized",
                f"Refusé : émetteur {resolved_emitter!r} hors de la liste d'autorisation.",
                remedy="Déclarer l'émetteur dans write_validation.allowed_emitters de memory-policy.yaml.",
            )
        # Mode observation : on trace, on n'arrête pas. C'est la décision 6 du
        # plan d'exécution — l'acteur MCP est encore générique.
        logger.warning(
            "memory.emitter_unrecognized: émetteur %r absent de la liste d'autorisation "
            "(mode observation, écriture acceptée)",
            resolved_emitter,
        )

    final_text = normalized_text
    redactions: tuple[str, ...] = ()
    if active.redaction == "required":
        final_text, redactions = redact_secrets(normalized_text)
        _refuse_obfuscated_secret(final_text)
        if normalized is not None:
            normalized, meta_hits = redact_metadata(normalized)
            redactions = (*redactions, *meta_hits)
        if redactions:
            # Les noms des motifs qui ont mordu, pris dans la table de motifs :
            # aucune donnée issue du texte n'entre dans cette ligne. Le détail
            # par occurrence vit dans la trace stockée, pas dans le journal.
            logger.warning("memory.redaction_applied: %s", ", ".join(redaction_audit(normalized_text)))
            if normalized is None:
                normalized = {}
            normalized = {**normalized, "redactions": list(redactions)}

    return ValidatedWrite(
        text=final_text,
        metadata=normalized,
        redactions=redactions,
        emitter=resolved_emitter,
        emitter_recognized=recognized,
        warnings=applied,
    )


def _refuse_obfuscated_secret(redacted_text: str) -> None:
    """Refuser un secret que seul le dépliage des sauts de ligne fait apparaître.

    Le caviarder proprement supposerait de réécrire le texte à des positions qui
    n'existent que dans une vue normalisée : on refuserait à moitié. Un refus
    nommé vaut mieux qu'un demi-secret stocké.
    """
    remaining, hidden = redact_secrets(_unfolded(redacted_text))
    if hidden and remaining != _unfolded(redacted_text):
        raise MemoryWriteRefusedError(
            "memory.obfuscated_secret",
            f"Refusé : un secret ({', '.join(hidden)}) n'apparaît qu'une fois les sauts de ligne repliés. "
            "Le caviarder proprement supposerait de réécrire le texte à des positions qui n'existent pas.",
            remedy="Retirer le secret du texte, et mémoriser sa référence (nom de variable, coffre) plutôt que sa valeur.",
        )


# ── Détail ────────────────────────────────────────────────────────────────────


def _check_text_schema(text: Any, policy: MemoryWritePolicy) -> None:
    if not isinstance(text, str):
        raise MemoryWriteRefusedError(
            "memory.text_type",
            f"Refusé : le texte mémorisé doit être une chaîne, reçu {type(text).__name__}.",
            remedy="Sérialiser la valeur avant de la mémoriser.",
        )
    if not text.strip():
        raise MemoryWriteRefusedError(
            "memory.text_empty",
            "Refusé : une mémoire vide n'est pas une mémoire.",
            remedy="Écrire l'énoncé à retenir.",
        )
    size = len(text.encode("utf-8"))
    if size > policy.max_text_bytes:
        raise MemoryWriteRefusedError(
            "memory.text_oversize",
            f"Refusé : {size} octets dépassent la taille maximale de {policy.max_text_bytes}.",
            remedy="Mémoriser un résumé et référencer le document source par son chemin.",
        )


def _check_metadata_schema(metadata: Any, policy: MemoryWritePolicy) -> dict[str, Any] | None:
    if metadata is None:
        return None
    if not isinstance(metadata, dict):
        raise MemoryWriteRefusedError(
            "memory.metadata_type",
            f"Refusé : les métadonnées doivent être un mapping, reçu {type(metadata).__name__}.",
            remedy="Passer un dictionnaire, ou rien.",
        )
    # Pas de `default=` : on veut que `json.dumps` **lève** sur une valeur qu'il
    # ne sait pas écrire, pour la transformer en refus nommé. La première
    # version passait `default=None`, qui n'est pas un encodeur : au mieux elle
    # ne faisait rien, au pire elle aurait rendu « NoneType is not callable » à
    # la place du refus.
    try:
        encoded = json.dumps(metadata, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise MemoryWriteRefusedError(
            "memory.metadata_unserializable",
            f"Refusé : métadonnées non sérialisables en JSON ({exc}).",
            remedy="N'y mettre que des scalaires, listes et mappings.",
        ) from exc
    size = len(encoded.encode("utf-8"))
    if size > policy.max_metadata_bytes:
        raise MemoryWriteRefusedError(
            "memory.metadata_oversize",
            f"Refusé : {size} octets de métadonnées dépassent la limite de {policy.max_metadata_bytes}.",
            remedy="Déplacer le volume dans le texte ou dans un artefact référencé.",
        )
    missing = [key for key in REQUIRED_METADATA_FIELDS if not str(metadata.get(key) or "").strip()]
    if missing:
        raise MemoryWriteRefusedError(
            "memory.metadata_fields_missing",
            f"Refusé : provenance incomplète, champs manquants : {', '.join(missing)}.",
            remedy="Écrire par MemoryManager.store, qui pose la provenance, plutôt qu'en appelant le backend.",
        )
    declared_type = metadata.get("memory_type")
    if declared_type is not None and str(declared_type) not in ALLOWED_MEMORY_TYPES:
        raise MemoryWriteRefusedError(
            "memory.type_unknown",
            f"Refusé : type de mémoire {declared_type!r} hors des types déclarés.",
            remedy=f"Utiliser l'un de : {', '.join(sorted(ALLOWED_MEMORY_TYPES))}.",
        )
    return metadata


def _positive_int(value: Any, fallback: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def _load_write_validation(path: Path) -> dict[str, Any]:
    """``write_validation`` du fichier, ou un mapping vide — jamais d'exception."""
    if not path.is_file():
        return {}
    try:
        from ruamel.yaml import YAML

        yaml = YAML(typ="safe")
        data = yaml.load(path)
    except Exception:
        logger.debug("memory-policy.yaml illisible, politique par défaut appliquée", exc_info=True)
        return {}
    if not isinstance(data, dict):
        return {}
    block = data.get("write_validation")
    return block if isinstance(block, dict) else {}
