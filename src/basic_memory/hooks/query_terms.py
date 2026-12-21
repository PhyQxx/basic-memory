"""Keyword extraction for the per-prompt recall hook (ZCode UserPromptSubmit).

The hook runs on every user message, so it cannot afford a segmenter library or
a model call — and it does not need one. Its job is to pick reminder terms out
of the prompt: terms good enough for a structured search to surface this
project's Status, decision, and task notes when the message really is about
them. A miss is fine — no terms or no hits print nothing and the turn proceeds
untouched — so precision can stay modest.

The term shapes match what the search backend can actually see. SQLite's
unicode61 tokenizer reads a whole CJK run as one token, so the index carries
script-ngram bigrams and a zero-hit strict query relaxes into an OR of
whitespace-separated terms; short CJK terms separated by spaces are therefore
the useful unit, which is what the CJK path below produces.
"""

from __future__ import annotations

import re

# The injection budget is small (stage 4: at most 600 chars of reminder), so the
# term list stops long before the search would get noisy.
MAX_TERMS = 5
# "bm" is a word, "ui" is a word to a regex — both are noise as search terms.
MIN_WORD_CHARS = 3

# English words: letter-led, apostrophes kept so "don't" stays one word.
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_'-]*")
# CJK ideographs (Unified + Extension A); kana and hangul have no bigram column.
CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")

# Function words that are pure connectors in a request. They never search well
# and they hide the content words around them, so they are dropped outright.
ENGLISH_STOPWORDS = frozenset(
    "a an and are as at be been being but by can could did do does for from had "
    "has have how i if in into is it its may might must my of on or shall should "
    "so that the their them then there these they this those to was we were what "
    "when where which who why will with would you your".split()
)

# Grammatical characters that split a CJK run into content segments: particles,
# copulas, pronouns, and the scaffolding around a request ("帮我看一下",
# "怎么改"). Cutting at them turns "把窗口模式的滚动条改一下" into "窗口模式"
# plus "滚动条" — the subject and object of the request — with no segmenter.
# They are one character wide on purpose: two-char forms like 怎么 and 如何 all
# contain one of these, and single-char cuts keep the rule readable.
CJK_CUT_CHARS = frozenset(
    "的了是在和与就把都很也也不没吧呢吗啊呀哦嘛嗯"
    "或并但且而因所如果虽还再又只太更最才已将要被"
    "给从到对让使请帮我看看你他她它谁个些么怎怎样如办"
    "这那上下里外前后左右之中当每各某"
)

# A content segment of this many characters or fewer is taken whole — Chinese
# words this short are almost always real words (滚动条, 窗口模式), and any
# split inside one would manufacture non-words like 制台.
WHOLE_SEGMENT_MAX_CHARS = 4
# Past that, sliding bigrams carry the signal: ones the prompt repeats are the
# words the user is actually circling; without a repeat, head and tail bracket
# the segment's subject and object.
REPEATED_BIGRAM_MIN_COUNT = 2
BIGRAMS_PER_LONG_SEGMENT = 2


def query_terms(prompt: str) -> list[str]:
    """Content terms to search for, in prompt order, at most ``MAX_TERMS``.

    English contributes stopword-free words of ``MIN_WORD_CHARS``+; CJK runs are
    cut at function characters, then kept whole or (when long) reduced to
    bigrams the prompt repeats, or head and tail.
    """
    if not prompt:
        return []

    bigram_counts = _repeated_bigram_counts(prompt)
    found: list[tuple[int, str]] = []
    for match in WORD_RE.finditer(prompt):
        word = match.group()
        if len(word) >= MIN_WORD_CHARS and word.lower() not in ENGLISH_STOPWORDS:
            found.append((match.start(), word))
    for match in CJK_RUN_RE.finditer(prompt):
        for offset, term in _terms_from_cjk_run(match.group(), bigram_counts):
            found.append((match.start() + offset, term))

    found.sort(key=lambda pair: pair[0])
    terms: list[str] = []
    for _, term in found:
        if term not in terms:
            terms.append(term)
    return terms[:MAX_TERMS]


def _terms_from_cjk_run(run: str, bigram_counts: dict[str, int]) -> list[tuple[int, str]]:
    """(offset, term) pairs from one CJK run: whole segments, or long-segment bigrams."""
    terms: list[tuple[int, str]] = []
    for offset, segment in _content_segments(run):
        if len(segment) <= WHOLE_SEGMENT_MAX_CHARS:
            terms.append((offset, segment))
            continue
        repeated = [
            bigram
            for bigram in _bigrams(segment)
            if bigram_counts[bigram] >= REPEATED_BIGRAM_MIN_COUNT
        ]
        if repeated:
            for bigram in repeated[:BIGRAMS_PER_LONG_SEGMENT]:
                terms.append((offset, bigram))
        else:
            bigrams = _bigrams(segment)
            terms.append((offset, bigrams[0]))
            terms.append((offset + len(segment) - 2, bigrams[-1]))
    return terms


def _content_segments(run: str) -> list[tuple[int, str]]:
    """(offset, segment) pairs of content in a CJK run, function characters cut out.

    Segments shorter than two characters drop: a lone ideograph after a cut is
    scaffolding too ("改一下" leaves 改 behind), and a single character is too
    broad to remind anyone of anything.
    """
    segments: list[tuple[int, str]] = []
    start: int | None = None
    for index, char in enumerate(run):
        if char in CJK_CUT_CHARS:
            if start is not None and index - start >= 2:
                segments.append((start, run[start:index]))
            start = None
        elif start is None:
            start = index
    if start is not None and len(run) - start >= 2:
        segments.append((start, run[start:]))
    return segments


def _bigrams(segment: str) -> list[str]:
    return [segment[index : index + 2] for index in range(len(segment) - 1)]


def _repeated_bigram_counts(prompt: str) -> dict[str, int]:
    """How often each content bigram occurs across the whole prompt."""
    counts: dict[str, int] = {}
    for match in CJK_RUN_RE.finditer(prompt):
        for _, segment in _content_segments(match.group()):
            for bigram in _bigrams(segment):
                counts[bigram] = counts.get(bigram, 0) + 1
    return counts
