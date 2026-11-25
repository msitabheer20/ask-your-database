"""Refuses a question that ranks or judges without saying by what.

The fan-out hazard taught the lesson this applies. Voting can only see a
mistake the candidates make independently; a mistake they all make looks like
agreement. "who is our best customer?" is exactly that shape: every candidate
has to pick a meaning for "best", they frequently pick the same one, and the
answer comes back verified at full confidence -- a real number, ranked by a
measure nobody chose. The eval caught it only on the runs where the candidates
happened to disagree, which is not a safety property, it is luck.

So the check runs before drafting, on the words of the question, and it is
deliberately dumb: a declared ranking word, and no declared metric named
anywhere in the question. Naming the measure disarms it, which is why "which
region had the highest revenue?" goes straight through while "which region is
best?" does not.

Being dumb is the point. Every deterministic layer in this project has beaten
every layer that asked the model to judge its own work.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .semantic import SemanticLayer, names_phrase


@dataclass(frozen=True)
class Clarification:
    """A question put back to the user instead of an answer."""

    term: str
    asks: str
    options: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        head = f"{self.term!r} {self.asks}"
        if not self.options:
            return head
        return f"{head} name one of: {', '.join(self.options)}"


def clarification_for(question: str, layer: SemanticLayer) -> Clarification | None:
    """The clarifying question this question needs, or None to go ahead.

    A metric named anywhere in the question settles it, so this is checked
    first: "best month by revenue" is a ranking with a measure, and ranking is
    not the problem.
    """
    if layer.mentions_metrics(question):
        return None

    for entry in layer.ambiguous:
        # Longest first, so "most valuable" is reported rather than "most".
        for term in sorted(entry.terms, key=len, reverse=True):
            if names_phrase(question, term):
                return Clarification(
                    term=term,
                    asks=entry.asks,
                    options=[layer.metrics[m].label.lower() for m in entry.offer],
                )
    return None
