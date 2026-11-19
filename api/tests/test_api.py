"""The HTTP surface. The model is replaced with scripted candidates."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.ask import Asker
from app.config import settings
from app.generate import ScriptedGenerator
from app.main import app, get_asker
from tests.test_ask import INFLATED, QUESTION, RIGHT


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")


@pytest.fixture
def client_for():
    def build(sqls):
        app.dependency_overrides[get_asker] = lambda: Asker(
            ScriptedGenerator(script={QUESTION: sqls})
        )
        return TestClient(app)

    yield build
    app.dependency_overrides.clear()


def test_health_reports_the_role_it_connects_as(client_for):
    body = TestClient(app).get("/health").json()
    assert body["connected_as"] == "ayd_ro"
    assert body["read_only"] == "on"


def test_a_verified_answer_comes_back_with_its_confidence(client_for):
    body = client_for(RIGHT).post("/ask", json={"question": QUESTION}).json()
    assert body["answered"] is True
    assert body["confidence"] == 1.0
    assert body["rows"] == [["91650755.41"]]
    assert body["distinct_queries"] == 3


def test_a_refusal_is_a_200_with_a_reason(client_for):
    response = client_for(RIGHT[:1] + [INFLATED]).post("/ask", json={"question": QUESTION})
    assert response.status_code == 200  # being unsure is not an error
    body = response.json()
    assert body["answered"] is False
    assert "split decision" in body["reason"]
    assert body["rows"] == []


def test_the_rival_answer_is_in_the_payload(client_for):
    body = client_for(RIGHT + [INFLATED]).post("/ask", json={"question": QUESTION}).json()
    assert body["rivals"][0]["first_row"] == ["276573284.38"]


def test_an_empty_question_is_rejected_by_validation(client_for):
    assert client_for(RIGHT).post("/ask", json={"question": ""}).status_code == 422


def test_an_absurd_candidate_count_is_rejected(client_for):
    r = client_for(RIGHT).post("/ask", json={"question": QUESTION, "candidates": 500})
    assert r.status_code == 422
