"""Bounded, extractive views of already authorized conversation text."""

import re
from collections import Counter
from dataclasses import dataclass
from math import fsum

from .lexical import terms

_GAP = "[...]"
_BETWEEN = "\n" + _GAP + "\n"
_TURN = re.compile(r"^(user|assistant): ", re.MULTILINE)


@dataclass(frozen=True)
class Excerpt:
    """A display string and its original half-open character ranges, without the omitted text."""

    text: str
    spans: tuple[tuple[int, int], ...]


def _edges(text, limit):
    remaining = limit - len(_BETWEEN)
    head = remaining // 2
    tail = len(text) - (remaining - head)
    return Excerpt(text[:head] + _BETWEEN + text[tail:], ((0, head), (tail, len(text))))


def _whole_turns(text, query, limit, turns, edges, count_tokens):
    # Each selected turn costs its length and a newline. Each run of omitted turns
    # costs one gap marker and a newline. The last element needs no final newline.
    chosen = set()
    used = len(_GAP)
    ends = [t.start() - 1 for t in turns[1:]] + [len(text)]

    def add(i):
        nonlocal used
        left = i > 0 and i - 1 not in chosen
        right = i + 1 < len(turns) and i + 1 not in chosen
        delta = ends[i] - turns[i].start() + 1 + (left + right - 1) * (len(_GAP) + 1)
        if used + delta > limit:
            return False
        chosen.add(i)
        used += delta
        return True

    # Protect complete messages already on screen. Include the speaker prefix
    # when the tail starts inside the prefix but the content is still complete.
    (_, head), (tail, _) = edges.spans
    for i, t in enumerate(turns):
        if ends[i] <= head or t.end() >= tail:
            if not add(i):
                return edges
    protected = chosen.copy()
    if 0 not in chosen and not add(0):
        return edges

    # Prefer the user's own words. Within a role, favor query terms that
    # distinguish this turn from the rest of the conversation.
    words = set(terms(query))
    matches = [
        words.intersection(terms(text[t.end() : end])) for t, end in zip(turns, ends, strict=True)
    ]
    counts = Counter(word for overlap in matches for word in overlap)

    def priority(i):
        score = fsum(1 / counts[w] for w in sorted(matches[i]))
        return turns[i].group(1) != "user", -score, i

    for i in sorted(set(range(len(turns))) - chosen, key=priority):
        add(i)

    # If nothing new fits, keep useful partial replies at the boundaries.
    if chosen == protected:
        return edges
    part = _render(text, turns, ends, chosen)
    if count_tokens is None:
        return part
    budget = count_tokens(edges.text)
    if count_tokens(part.text) <= budget:
        return part
    # Token density can vary sharply between turns. Try once without
    # supplemental assistant replies before falling back to the edge view.
    minimal = protected | {i for i in chosen if turns[i].group(1) == "user"}
    if 0 in minimal and protected < minimal < chosen:
        part = _render(text, turns, ends, minimal)
        if len(part.text) <= limit and count_tokens(part.text) <= budget:
            return part
    return edges


def _render(text, turns, ends, chosen):
    spans = []
    for i in sorted(chosen):
        start = spans.pop()[0] if i - 1 in chosen else turns[i].start()
        spans.append((start, ends[i]))
    value = _BETWEEN.join(text[a:b] for a, b in spans)
    if spans[-1][1] < len(text):
        value += "\n" + _GAP
    return Excerpt(value, tuple(spans))


def _validate(query, max_chars, count_tokens):
    if not isinstance(query, str) or not query.strip() or len(query) > 4096:
        raise ValueError("invalid query")
    if type(max_chars) is not int or max_chars < 16:
        raise ValueError("at least 16 characters required")
    if count_tokens is not None and not callable(count_tokens):
        raise TypeError("count_tokens must be a local text counter")


def conversation_excerpt(text, query, *, max_chars=6000, count_tokens=None):
    """Select verbatim turns from a user/assistant transcript, in source order.

    Role labels are layout hints only. Unstructured or oversized single turns
    use a marked head and tail. The character cap includes omission markers.
    A trusted local counter can veto a costlier replacement of the edge view.
    """
    _validate(query, max_chars, count_tokens)
    if not isinstance(text, str):
        raise TypeError("conversation must be text")
    if len(text) <= max_chars:
        return Excerpt(text, ((0, len(text)),) if text else ())
    edges = _edges(text, max_chars)
    if not _TURN.match(text):
        return edges
    turns = list(_TURN.finditer(text))
    return _whole_turns(text, query, max_chars, turns, edges, count_tokens)
