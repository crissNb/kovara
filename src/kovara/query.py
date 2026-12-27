"""Turns search text into FTS5 expressions, with support for code identifiers."""

from __future__ import annotations

import re
from dataclasses import dataclass

_MAX_QUERY_CHARS = 1000
_MAX_TERMS = 32
_MIN_PREFIX_LENGTH = 4

_STOPWORDS = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could", "did", "do", "does", "for", "from", "had", "has", "have", "how", "i", "if", "in", "is", "it", "its", "me", "my", "of", "on", "or", "our", "should", "that", "the", "their", "them", "there", "these", "this", "those", "to", "was", "we", "were", "what", "when", "where", "which", "who", "why", "will", "with", "would", "you", "your"]
)
# FTS5 drops punctuation, which would turn all of these into a bare letter or word
_SYMBOL_NAMES = {"c++": "cplusplus", "c#": "csharp", "f#": "fsharp", ".net": "dotnet"}
_SYMBOL_RE = re.compile(r"(?<![\w.])(?:c\+\+|c#|f#|\.net)(?![\w+#])", re.IGNORECASE)
_IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_CASE_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD_RE = re.compile(r"[^\W_]+")
_PART_RE = re.compile(r'(?P<minus>(?<!\S)-)?(?:"(?P<phrase>[^"]*)"|(?P<word>[^\s"]+))')
_EXCLUDED_WORD_RE = re.compile(r"[a-z]{4,}")


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    """FTS5 expressions: any of ``terms`` may match, all ``required`` must, no ``excluded`` may."""

    terms: list[str]
    required: list[str]
    excluded: list[str]

    @property
    def match(self) -> str:
        expression = " OR ".join(self.terms)
        for phrase in self.required:
            expression = f"({expression}) AND {phrase}"
        for term in self.excluded:
            expression = f"({expression}) NOT {term}"
        return expression


def _case_words(identifier: str) -> list[str]:
    return _CASE_BOUNDARY_RE.sub(" ", identifier).lower().split()


def identifier_words(text: str) -> str:
    """Words hidden inside camelCase identifiers and names such as C++, for the search index.

    ``snake_case`` and ``kebab-case`` need no help: FTS5 already splits at punctuation.
    """
    found: list[str] = []
    for m in _IDENTIFIER_RE.finditer(text):
        words = _case_words(m.group())
        if len(words) > 1:
            found.append(" ".join(words))
    found += [_SYMBOL_NAMES[m.group().lower()] for m in _SYMBOL_RE.finditer(text)]
    return " ".join(dict.fromkeys(found))


def _phrase(words: list[str]) -> str:
    return '"' + " ".join(words) + '"'


def _term(word: str) -> str | None:
    """Match an identifier as written or by its parts; plain words also match as a prefix."""
    if (symbol := _SYMBOL_RE.search(word)) and symbol.group() == word.strip(",;:?!()`'"):
        return _phrase([_SYMBOL_NAMES[symbol.group().lower()]])
    pieces = _WORD_RE.findall(word)
    if not pieces:
        return None
    lowered = [p.lower() for p in pieces]
    if len(pieces) == 1:
        exact = _phrase(lowered)
        # Short ASCII words are complete ("go" is not "google"); other scripts attach particles
        if len(pieces[0]) >= _MIN_PREFIX_LENGTH or not pieces[0].isascii():
            exact += "*"
    else:
        exact = _phrase(lowered)
    parts = [w for p in pieces for w in _case_words(p)]
    return exact if parts == lowered else f"({exact} OR {_phrase(parts)})"


def _is_stopword(word: str) -> bool:
    return word.lower().strip(".,;:?!()`'") in _STOPWORDS


def parse_query(raw: str) -> ParsedQuery:
    terms: list[str] = []
    fallback: list[str] = []
    required: list[str] = []
    excluded: list[tuple[str, str]] = []
    for m in _PART_RE.finditer(raw[:_MAX_QUERY_CHARS]):
        if m["phrase"] is not None:
            words = [w.lower() for w in _WORD_RE.findall(m["phrase"])]
            if words:
                (excluded.append((_phrase(words), "")) if m["minus"] else required.append(_phrase(words)))
            continue
        word = m["word"]
        term = _term(word)
        if term is None:
            continue
        # Lowercase words only, so flags such as -rf, -xzf or --force stay search terms
        if m["minus"] and _EXCLUDED_WORD_RE.fullmatch(word):
            excluded.append((term, term))
        else:
            (fallback if _is_stopword(word) else terms).append(term)

    terms = list(dict.fromkeys(terms + required)) or list(dict.fromkeys(fallback))
    if not terms:  # only exclusions: there is nothing to exclude them from
        terms = [term for _, term in excluded if term]
        excluded = []
    return ParsedQuery(terms[:_MAX_TERMS], required, [phrase for phrase, _ in excluded])
