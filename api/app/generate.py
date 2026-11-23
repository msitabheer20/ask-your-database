"""Drafting candidate SQL with a model.

Deliberately thin. The interesting work happens either side of this file: the
prompt is assembled from the live schema and the declared semantic layer, and
whatever comes back is treated as a guess that has to survive the guard and
then out-vote its rivals in vote.py.

Candidates are drafted as separate requests rather than as several candidates
in one response. One request returning five answers tends to return five
rephrasings of the same thought, and agreement between those is worthless.
Independent requests at a non-zero temperature actually disagree sometimes,
which is the only reason the vote carries information.

No SDK: a POST to the REST endpoint with the key in a header, matching how the
rest of these projects talk to Gemini.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .config import settings

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

INSTRUCTIONS = """\
You write one PostgreSQL SELECT query answering the user's question.

Rules:
- Output only SQL. No prose, no explanation, no markdown fence.
- SELECT only. Never write, never modify, never call administrative functions.
- Every table lives in the sales schema. Write sales.orders, never
  public.orders and never a bare orders.
- Use the metric definitions below exactly as written when they apply. They are
  the agreed meaning of these words in this business; your own reading of
  "revenue" is not.
- Read the hazards. They describe ways to produce a confident wrong number.
- If the question cannot be answered from this schema, output exactly: CANNOT
"""


class ModelError(Exception):
    """The model could not be reached or refused the request."""


@dataclass
class Draft:
    """One attempt at a candidate, successful or not."""

    sql: str | None
    raw: str = ""
    error: str | None = None


class Generator(Protocol):
    """Anything that turns a question into candidate SQL."""

    def draft(self, question: str, n: int) -> list[Draft]: ...


# --- prompt -----------------------------------------------------------------


def build_prompt(question: str, *, catalog_text: str, semantic_text: str) -> str:
    return "\n\n".join(
        [
            INSTRUCTIONS,
            "# Schema\n\n" + catalog_text,
            "# Agreed definitions\n\n" + semantic_text,
            "# Question\n\n" + question,
            "SQL:",
        ]
    )


FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_sql(text: str) -> str | None:
    """Pull SQL out of a model response. Returns None for a refusal.

    Models fence their code even when told not to, and sometimes add a sentence
    before it. Neither is worth a failed candidate, so both are tolerated here
    rather than left for the guard to reject on a technicality.
    """
    text = (text or "").strip()
    if not text:
        return None

    fenced = FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()

    if text.upper().startswith("CANNOT") or text.upper() == "CANNOT":
        return None

    # Drop any leading commentary: start at the first line that opens a query.
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.match(r"^\s*(with|select|\()", line, re.IGNORECASE):
            text = "\n".join(lines[i:]).strip()
            break
    else:
        return None

    return text.rstrip().rstrip(";") or None


# --- transport --------------------------------------------------------------

# Takes a URL, a JSON body and headers, returns the parsed response.
# Injectable so the generators can be tested without reaching the network.
Transport = Callable[[str, dict | None, dict], dict]


def http_json(url: str, payload: dict | None = None, headers: dict | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=body,
        method="POST" if body else "GET",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.request_timeout_seconds) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:400]
        raise ModelError(f"HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise ModelError(f"could not reach the model: {e.reason}") from e


def available_models(transport: Transport = http_json) -> list[str]:
    """What the configured key can actually see.

    Worth calling before trusting any hardcoded model name, including the one
    in this repo's settings.
    """
    data = transport(f"{BASE_URL}/models", None, {"x-goog-api-key": settings.google_api_key})
    return [
        m.get("name", "").removeprefix("models/")
        for m in data.get("models", [])
        if "generateContent" in m.get("supportedGenerationMethods", [])
    ]


# --- the gemini generator ---------------------------------------------------


@dataclass
class GeminiGenerator:
    catalog_text: str
    semantic_text: str
    model: str = field(default_factory=lambda: settings.gemini_model)
    temperature: float = field(default_factory=lambda: settings.candidate_temperature)
    transport: Transport = http_json

    def draft(self, question: str, n: int | None = None) -> list[Draft]:
        n = settings.candidates if n is None else n
        prompt = build_prompt(
            question,
            catalog_text=self.catalog_text,
            semantic_text=self.semantic_text,
        )
        # Independent requests, run together so five candidates cost one wait.
        with ThreadPoolExecutor(max_workers=n) as pool:
            return list(pool.map(lambda _: self._one(prompt), range(n)))

    def _one(self, prompt: str) -> Draft:
        url = f"{BASE_URL}/models/{self.model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": 2048,
            },
        }
        try:
            data = self.transport(url, payload, {"x-goog-api-key": settings.google_api_key})
        except ModelError as e:
            return Draft(sql=None, error=str(e))

        text = _first_text(data)
        if text is None:
            return Draft(sql=None, error=f"no text in response: {json.dumps(data)[:200]}")

        sql = extract_sql(text)
        if sql is None:
            return Draft(sql=None, raw=text, error="model declined to answer")
        return Draft(sql=sql, raw=text)


def _first_text(data: dict) -> str | None:
    for candidate in data.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            if "text" in part:
                return part["text"]
    return None


# --- the openai generator ---------------------------------------------------

OPENAI_URL = "https://api.openai.com/v1/chat/completions"


@dataclass
class OpenAIGenerator:
    """Draws all candidates from one request using the `n` parameter.

    Each choice is an independent sample, so this is not the "list five queries
    for me" anti-pattern the Gemini path avoids -- it is five separate
    completions that happen to share one prompt. Sharing the prompt is the
    point: the schema and the definitions run to roughly 1,900 tokens, so five
    separate requests would pay for them five times over.

    The cost is resilience. One failed request loses every candidate for that
    question instead of one, which the vote then reports as "nothing ran"
    rather than silently answering from a thin majority.
    """

    catalog_text: str
    semantic_text: str
    model: str = field(default_factory=lambda: settings.openai_model)
    temperature: float = field(default_factory=lambda: settings.candidate_temperature)
    transport: Transport = http_json

    def draft(self, question: str, n: int | None = None) -> list[Draft]:
        n = settings.candidates if n is None else n
        prompt = build_prompt(
            question,
            catalog_text=self.catalog_text,
            semantic_text=self.semantic_text,
        )
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "n": n,
            "temperature": self.temperature,
            # Reasoning models reject max_tokens; this is the current name.
            "max_completion_tokens": 2048,
        }
        try:
            data = self.transport(
                OPENAI_URL,
                payload,
                {"Authorization": f"Bearer {settings.openai_api_key}"},
            )
        except ModelError as e:
            return [Draft(sql=None, error=str(e)) for _ in range(n)]

        choices = data.get("choices", [])
        if not choices:
            return [Draft(sql=None, error=f"no choices in response: {json.dumps(data)[:200]}")]

        drafts = []
        for choice in choices:
            text = (choice.get("message") or {}).get("content") or ""
            sql = extract_sql(text)
            if sql is None:
                reason = choice.get("finish_reason")
                detail = "model declined to answer"
                if reason and reason != "stop":
                    detail = f"no usable sql, finish_reason={reason}"
                drafts.append(Draft(sql=None, raw=text, error=detail))
            else:
                drafts.append(Draft(sql=sql, raw=text))
        return drafts


def build_drafter(catalog_text: str, semantic_text: str):
    """Pick the generator named in settings."""
    name = (settings.drafter or "openai").lower()
    if name == "gemini":
        return GeminiGenerator(catalog_text=catalog_text, semantic_text=semantic_text)
    if name == "openai":
        return OpenAIGenerator(catalog_text=catalog_text, semantic_text=semantic_text)
    raise ValueError(f"unknown drafter {name!r}, expected 'openai' or 'gemini'")


# --- a generator for tests and for running without a key --------------------


@dataclass
class ScriptedGenerator:
    """Returns prepared SQL. Lets the pipeline be tested end to end offline."""

    script: dict[str, list[str]]
    fallback: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)

    def draft(self, question: str, n: int | None = None) -> list[Draft]:
        self.asked.append(question)
        sqls = self.script.get(question, self.fallback)
        if n is not None:
            sqls = sqls[:n]
        return [Draft(sql=s) for s in sqls]


if __name__ == "__main__":
    # python -m app.generate
    #
    # Answers one question before anything else is debugged: does this key
    # work, and which model names does it actually accept?
    import sys

    if not settings.google_api_key:
        sys.exit("GOOGLE_API_KEY is not set in .env")

    print(f"key: set, {len(settings.google_api_key)} chars")
    try:
        models = available_models()
    except ModelError as e:
        sys.exit(f"the key was rejected: {e}")

    print(f"configured model: {settings.gemini_model}")
    if settings.gemini_model in models:
        print("  ...and the key can see it")
    else:
        print("  ...which this key CANNOT see; pick one of the below")
    print(f"\n{len(models)} models available for generateContent:")
    for name in models:
        print(f"  {name}")

