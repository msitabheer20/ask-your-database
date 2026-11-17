"""Rule based question parsing. No model.

This exists to be beaten. It matches metric and dimension names against the
synonyms already declared in the semantic layer and understands a handful of
date phrases. When it cannot find a metric it returns nothing, which the eval
scores as a refusal rather than a wrong answer.

A baseline that costs no tokens is the honest thing to compare a language model
against: if the model cannot beat this, the model is not earning its cost.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date

from .semantic import Dimension, Metric, SemanticLayer

MONTHS = {
    name.lower(): number
    for number, name in enumerate(calendar.month_name)
    if name
} | {
    name.lower(): number
    for number, name in enumerate(calendar.month_abbr)
    if name
}

BREAKDOWN_MARKERS = (" by ", " per ", " for each ", " split by ", " grouped by ")

QUARTER_PATTERN = re.compile(r"\bq([1-4])\s*(20\d{2})\b")
MONTH_PATTERN = re.compile(r"\b([a-z]{3,9})\s+(20\d{2})\b")
YEAR_PATTERN = re.compile(r"\b(20\d{2})\b")


@dataclass
class ParsedQuestion:
    metric: str
    dimension: str | None = None
    start: date | None = None
    end: date | None = None
    matched: list[str] = field(default_factory=list)


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split())


def _phrases(item, name: str) -> list[str]:
    return sorted(
        {normalise(name), normalise(name.replace("_", " ")), *(normalise(s) for s in item.synonyms)},
        key=len,
        reverse=True,
    )


def _find_longest(text: str, layer: SemanticLayer, want) -> tuple[str, str] | None:
    """Longest declared phrase of the wanted kind that appears in the text."""
    padded = f" {text} "
    best: tuple[str, str] | None = None
    for name, item in {**layer.metrics, **layer.dimensions}.items():
        if not isinstance(item, want):
            continue
        for phrase in _phrases(item, name):
            if phrase and f" {phrase} " in padded:
                if best is None or len(phrase) > len(best[1]):
                    best = (name, phrase)
    return best


def _find_dimension(text: str, layer: SemanticLayer) -> tuple[str, str] | None:
    """Look only after a breakdown marker, so 'revenue by region' finds region
    and 'revenue for the enterprise segment' does not pretend to be a breakdown."""
    padded = f" {text} "
    for marker in BREAKDOWN_MARKERS:
        position = padded.find(marker)
        if position == -1:
            continue
        tail = padded[position + len(marker) :].strip()
        words = tail.split()
        # Longest contiguous run of words first, then shrink. Within one
        # length, scan from the right: in "customer segment" the head noun is
        # the last word, and that is the dimension meant.
        for length in range(len(words), 0, -1):
            for start in range(len(words) - length, -1, -1):
                phrase = " ".join(words[start : start + length])
                found = layer.resolve(phrase)
                if found and isinstance(found[1], Dimension):
                    return found[0], phrase
    return None


def _find_dates(text: str) -> tuple[date | None, date | None, str | None]:
    quarter = QUARTER_PATTERN.search(text)
    if quarter:
        q, year = int(quarter.group(1)), int(quarter.group(2))
        first = 3 * (q - 1) + 1
        start = date(year, first, 1)
        end = date(year + 1, 1, 1) if first + 3 > 12 else date(year, first + 3, 1)
        return start, end, f"Q{q} {year}"

    for match in MONTH_PATTERN.finditer(text):
        word, year = match.group(1), int(match.group(2))
        month = MONTHS.get(word)
        if month:
            start = date(year, month, 1)
            end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            return start, end, f"{calendar.month_name[month]} {year}"

    year_match = YEAR_PATTERN.search(text)
    if year_match:
        year = int(year_match.group(1))
        return date(year, 1, 1), date(year + 1, 1, 1), str(year)

    return None, None, None


def parse_question(question: str, layer: SemanticLayer) -> ParsedQuestion | None:
    text = normalise(question)
    if not text:
        return None

    metric = _find_longest(text, layer, Metric)
    if metric is None:
        return None
    metric_name, metric_phrase = metric
    matched = [f"metric from {metric_phrase!r}"]

    dimension_name = None
    dimension = _find_dimension(text, layer)
    if dimension:
        dimension_name, dimension_phrase = dimension
        matched.append(f"dimension from {dimension_phrase!r}")

    start, end, label = _find_dates(text)
    if label:
        matched.append(f"dates from {label!r}")

    return ParsedQuestion(
        metric=metric_name,
        dimension=dimension_name,
        start=start,
        end=end,
        matched=matched,
    )
