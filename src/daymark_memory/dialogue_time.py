"""Prefer a matching speaker's time evidence when the best hits lack it."""

import re

from .lexical import _CONTEXT, _FUNCTION, _SPEAKER, terms

_DURATION_QUESTION = re.compile(
    r"how (?:long|old|many (?:years?|months?|weeks?|days?|hours?|minutes?)|much time)\b"
    r"|for how much time\b",
    re.I,
)
_DATE_QUESTION = re.compile(r"(?:when|(?:what|which) (?:date|year|month|day))\b", re.I)
_DURATION = re.compile(
    r"\b(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|few|several|couple of)"
    r"[ -]+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?|decades?)\b",
    re.I,
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
_DATE = re.compile(
    r"\b(?:yesterday|tomorrow|today|tonight|ago|(?:last|this|next) "
    r"(?:night|morning|afternoon|week|weekend|month|year)|(?:19|20)\d\d|"
    rf"{_MONTH}\.?\s+{_DAY}|{_DAY}\s+(?:of\s+)?{_MONTH}|\d{{1,2}}[/-]\d{{1,2}}|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)
_IGNORE = (
    _FUNCTION
    | _CONTEXT
    | frozenset(
        "long old before after ago been being doing during until since there here "
        "seconds second minutes minute hours hour decades decade spend spent take took "
        "get got getting give gave date dates".split()
    )
)


def prefer_time_evidence(names, visible, query, max_chars, count_tokens):
    """Promote at most one of the next two short utterances into slot three."""
    query = query.strip()
    duration = _DURATION_QUESTION.match(query)
    if len(names) < 4 or not (duration or _DATE_QUESTION.match(query)):
        return names
    parsed = []
    for name in names[:5]:
        value = visible[name].value
        if len(value) > max_chars or "\n" in value:
            return names
        match = _SPEAKER.match(value)
        if not match or "|" not in match[0]:
            return names
        # The timestamp describes the conversation, not necessarily the event.
        parsed.append((set(terms(match[1])), value[match.end() :].strip()))

    def has_time(text):
        return _DURATION.search(text) or (not duration and _DATE.search(text))

    if any(has_time(text) for _, text in parsed[:3]):
        return names
    words = set(terms(query))
    speakers = set().union(*(speaker for speaker, _ in parsed))
    anchors = set().union(*(terms(text) for _, text in parsed[:2]))
    topic = (words - _IGNORE - speakers) & anchors
    previous = visible[names[2]].value
    for pos, (speaker, text) in enumerate(parsed[3:], 3):
        candidate = visible[names[pos]].value
        if (
            len(candidate) > len(previous)
            or text.endswith("?")
            or not speaker <= words
            or not has_time(text)
        ):
            continue
        # A calendar reference alone is less specific than an explicit duration.
        if len(topic.intersection(terms(text))) < (1 if duration else 2):
            continue
        if count_tokens is not None and count_tokens(candidate) > count_tokens(previous):
            continue
        return names[:2] + [names[pos]] + names[2:pos] + names[pos + 1 :]
    return names
