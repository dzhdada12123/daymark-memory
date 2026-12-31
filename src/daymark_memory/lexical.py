"""Local BM25 ranking over a snapshot of visible catalog names and descriptions."""

import math
import re
from collections import Counter, defaultdict

_HAN = re.compile(r"[\u3400-\u9fff]")
_WORD = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+")
_SPEAKER = re.compile(r"^(?:[^|\n]{1,100}\|\s*)?([a-z]+(?:[ '\-][a-z]+){0,2}):\s+", re.I)
_FUNCTION = frozenset(
    """
    a an the of for by in and on at to from while with about if or should have had does
    has be are were is did do was would might how what when which where why who whom whose
    their they she he her his s me my i am we can could will shall your you that this these
    those it
""".split()
)
_CONTEXT = frozenset(
    """
    many much number total different time times days day weeks week month months year years
    recently recent last past currently ago
""".split()
)


def terms(label):
    """Split case-folded text into words and overlapping pairs of Han characters."""
    for word in _WORD.findall(label.casefold()):
        if _HAN.match(word) and len(word) > 1:
            yield from (word[i : i + 2] for i in range(len(word) - 1))
        else:
            yield word


def _forms(word):
    """Possible English bases for soft matches. Exact spellings are scored separately."""
    if len(word) < 4 or word in _FUNCTION or not word.isascii() or not word.isalpha():
        return (word,)
    if word.endswith("ies") and len(word) > 4:
        return (word[:-3] + "y", word[:-1])
    if word.endswith(("sses", "ches", "shes", "xes")):
        return (word[:-2],)
    if word.endswith("s") and not word.endswith(("ss", "us", "is", "news")):
        return (word[:-1],)
    if word.endswith("ing") and len(word) > 5:
        stem = word[:-3]
    elif word.endswith("ed") and len(word) > 4:
        stem = word[:-2]
    else:
        return (word,)
    if len(stem) > 3 and stem[-1] == stem[-2] and stem[-1] in "bdgmnprt":
        return (stem[:-1],)
    if stem.endswith("i"):
        return (stem[:-1] + "y",)
    return (stem, stem + "e")


class LexicalIndex:
    """One gateway's transient postings. Never index memory values or model queries."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.postings = defaultdict(dict)
        self.variants = defaultdict(set)
        self.speakers = defaultdict(set)
        self.questions = set()
        lengths = []
        for i, (name, label) in enumerate(catalog):
            counts = Counter(terms(name + " " + label))
            lengths.append(sum(counts.values()))
            for word, count in counts.items():
                self.postings[word][i] = count
            speaker = _SPEAKER.match(label)
            if speaker:
                self.speakers[speaker[1].casefold()].add(i)
                if label.rstrip().endswith("?"):
                    self.questions.add(i)
        # An isolated field heading such as "Project: invoice" is not a dialogue.
        turns = sum(map(len, self.speakers.values()))
        if turns < 2 or 2 * turns < len(catalog):
            self.speakers.clear()
            self.questions.clear()
        for word in self.postings:
            if word.isascii() and word.isalpha():
                for base in _forms(word):
                    self.variants[base].add(word)
        average = max(1, sum(lengths) / max(1, len(lengths)))
        self.norm = [1.2 * (0.25 + 0.75 * n / average) for n in lengths]

    def _add(self, scores, counts, weight):
        if not counts:
            return
        n = len(counts)
        idf = math.log(1 + (len(self.catalog) - n + 0.5) / (n + 0.5))
        for i, freq in counts.items():
            scores[i].append(weight * idf * freq * 2.2 / (freq + self.norm[i]))

    def rank(self, query):
        words = set(terms(query))
        if not self.catalog or not words:
            return []
        english = not _HAN.search(query) and any(w.isascii() and w.isalpha() for w in words)
        scores = defaultdict(list)
        for word in sorted(words):
            direct = self.postings.get(word, {})
            if not english or not word.isascii() or not word.isalpha():
                self._add(scores, direct, 1)
                continue
            weight = 0.15 if word in _FUNCTION else 0.4 if word in _CONTEXT else 1
            related = {v for base in _forms(word) for v in self.variants.get(base, ())}
            if not related.difference((word,)):
                self._add(scores, direct, weight)
                continue
            # Count each document once for IDF, even if multiple inflections occur.
            merged = Counter()
            for variant in related:
                merged.update(self.postings[variant])
            self._add(scores, direct, weight * 0.25)
            self._add(scores, merged, weight * 0.75)

        # Equal term weights may arrive in a different order. Preserve ties so
        # the catalog order, not a rounding error, decides which result comes first.
        scores = {i: math.fsum(parts) for i, parts in scores.items()}
        if english and self.speakers:
            # Boost the named author's own statement over a mention in another turn.
            named = [ids for author, ids in self.speakers.items() if set(terms(author)) <= words]
            if len(named) == 1:
                for i in named[0].intersection(scores):
                    scores[i] *= 2
            for i in self.questions.intersection(scores):
                scores[i] *= 0.8
        return [self.catalog[i][0] for i in sorted(scores, key=lambda i: (-scores[i], i))]
