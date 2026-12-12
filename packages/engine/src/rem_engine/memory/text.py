"""Deterministic text analysis: tokens, entities, factual claims and duplicate detection.

These rules back the offline reflector and guard model output. They cover common English phrasings only.
"""

import re
from dataclasses import dataclass

STOPWORDS = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have how i if in into is it
    its me my now of on or our should so that the their then there these they this those to us was we were
    what when where which who why will with would you your
    """.split()
)
_PRONOUNS = frozenset(
    "it this that there he she they we i you these those what which who here everything something".split()
)
_HEDGES = re.compile(
    r"\b(maybe|might|perhaps|possibly|probably|i think|i guess|not sure|rumou?r|reportedly|apparently|"
    r"supposedly|allegedly|unconfirmed|heard that)\b",
    re.I,
)
_PREFERENCE = re.compile(
    r"\b(i (?:always |really |strongly )?(?:prefer|like|want|need|dislike|hate)|please (?:always|never)|"
    r"(?:always|never) (?:use|run|ask|write|deploy|commit|send|include|add|do)|my preference)\b",
    re.I,
)
_NEGATIONS = frozenset(
    [
        "not",
        "no",
        "never",
        "without",
        "cannot",
        "dont",
        "doesnt",
        "isnt",
        "arent",
        "wasnt",
        "wont",
        "cant",
        "didnt",
    ]
)

_VERB = (
    r"(?P<verb>(?:has |have |was |were |is |are )?(?:been )?(?:now )?(?:changed|moved|switched|migrated|"
    r"updated|set) to|now uses|uses|is now|are now|is|are|=)"
)
_CLAIM = re.compile(
    rf"^(?:[\w -]{{0,24}}:\s+)?(?:the\s+)?(?P<subject>[\w][\w\s'./-]{{1,80}}?)\s+{_VERB}\s+(?P<value>\S.*)$",
    re.I,
)
_UPDATE = re.compile(r"\b(now|changed|moved|switched|migrated|updated|no longer|instead)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_POSSESSIVE = re.compile(r"(?<=\w)['\u2019]s\b")
_WORD = re.compile(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*")
_ENTITY = re.compile(
    r"`([^`\n]{2,60})`"  # quoted code
    r"|\b([A-Za-z][A-Za-z0-9]*(?:[_./-][A-Za-z0-9]+)+)\b"  # snake_case, kebab-case, paths
    r"|\b([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+)\b"  # CamelCase
    r"|\b([A-Z]{2,}[0-9]*)\b"  # acronyms
    r"|(?<=[a-z,] )([A-Z][a-z]{2,})\b"  # capitalised inside a sentence
)


@dataclass(frozen=True)
class Claim:
    key: str
    value: str
    sentence: str
    is_update: bool
    is_hypothesis: bool


def words(text: str) -> list[str]:
    return _WORD.findall(_POSSESSIVE.sub("", text.lower()).replace("'", ""))


def content_words(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOPWORDS]


def count_tokens(text: str) -> int:
    """Approximate model tokens (four characters each). Used for budgets, not for billing."""
    return max(1, (len(text) + 3) // 4)


def normalize_whitespace(text: str) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"\r\n?", "\n", text)).strip()


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text) if s.strip()]


def claim_key(phrase: str) -> str:
    """Order-independent key: 'region of staging' and "staging's region" are the same subject."""
    return " ".join(sorted(set(content_words(phrase))))


def claim_value(value: str) -> str:
    value = value.strip().rstrip(".!,;").strip("`'\" ")
    return re.sub(r"^(?:the|a|an)\s+", "", value, flags=re.I).lower()


def extract_claims(text: str) -> list[Claim]:
    claims = []
    for sentence in sentences(text):
        if sentence.endswith("?") or not (match := _CLAIM.match(sentence)):
            continue
        key, value = claim_key(match["subject"]), claim_value(match["value"])
        subject_words = words(match["subject"])
        if not key or not value or len(value.split()) > 6 or _PRONOUNS & set(subject_words):
            continue
        if _NEGATIONS & set(words(match["value"])[:1]) or len(subject_words) > 8:
            continue
        claims.append(
            Claim(
                key=key,
                value=value,
                sentence=sentence,
                is_update=bool(_UPDATE.search(sentence)),
                is_hypothesis=bool(_HEDGES.search(text)),
            )
        )
    return claims


def is_preference(text: str) -> bool:
    return bool(_PREFERENCE.search(text)) and not text.rstrip().endswith("?")


def extract_entities(text: str, limit: int = 10) -> list[str]:
    found: dict[str, None] = {}
    for match in _ENTITY.finditer(text):
        name = next(g for g in match.groups() if g).strip().lower()
        if name not in STOPWORDS:
            found.setdefault(name)
    return list(found)[:limit]


def _critical_tokens(text: str) -> set[str]:
    """Tokens whose difference changes meaning: numbers, identifiers and negations."""
    return {
        w for w in words(text) if w in _NEGATIONS or any(c.isdigit() for c in w) or re.search(r"[._/-]", w)
    }


def is_near_duplicate(a: str, b: str, similarity: float, threshold: float) -> bool:
    """Similar vectors are not enough: 'port is 5432' and 'port is 5433' are different facts."""
    if content_words(a) == content_words(b):
        return _critical_tokens(a) == _critical_tokens(b)
    if similarity < threshold or _critical_tokens(a) != _critical_tokens(b):
        return False
    values_a = {(c.key, c.value) for c in extract_claims(a)}
    values_b = {(c.key, c.value) for c in extract_claims(b)}
    return values_a == values_b
