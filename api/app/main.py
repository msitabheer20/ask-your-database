from functools import lru_cache

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from .ask import Answer, Asker
from .config import settings
from .db import read_only_cursor
from .generate import build_drafter
from .introspect import introspect
from .semantic import load as load_semantic

app = FastAPI(title="Ask Your Database")


@lru_cache(maxsize=1)
def get_asker() -> Asker:
    """Built once. Introspection and the semantic layer both cost a round trip
    and neither changes between questions."""
    catalog = introspect()
    layer = load_semantic()
    semantic_text = layer.to_prompt()
    return Asker(
        build_drafter(catalog.to_text(), semantic_text),
        catalog=catalog,
        layer=layer,
    )


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    candidates: int | None = Field(default=None, ge=1, le=9)


@app.get("/health")
def health():
    with read_only_cursor() as cur:
        cur.execute("select count(*) from sales.orders")
        orders = cur.fetchone()[0]
        cur.execute("select current_user, current_setting('transaction_read_only')")
        user, read_only = cur.fetchone()
    return {
        "status": "ok",
        "orders": orders,
        "connected_as": user,
        "read_only": read_only,
        "drafter": settings.drafter,
        "model": settings.openai_model if settings.drafter == "openai" else settings.gemini_model,
        "model_key_set": bool(
            settings.openai_api_key if settings.drafter == "openai" else settings.google_api_key
        ),
    }


@app.post("/ask")
def ask(body: Question, asker: Asker = Depends(get_asker)) -> Answer:
    """Answer a question, or explain why it will not.

    A refusal is a 200 with answered=false, not an error: being unsure is a
    normal outcome here rather than a fault.
    """
    return asker.ask(body.question, n=body.candidates)
