"""The model can take many seconds, so nothing may wait for it and nothing may go stale."""

import uuid

import pytest
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app import model
from app.pipeline import Pipeline
from evals import run

CONTENT = "Member ID,Tier\nA1,gold\nA2,silver\n"
CLIENT = "Client"


@pytest.fixture
def pipeline(app_client, database_url, monkeypatch):
    """A pipeline with one connection: if a step keeps it, the next one fails."""
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    with ConnectionPool(
        database_url, min_size=1, max_size=1, timeout=1, kwargs={"row_factory": dict_row}
    ) as pool:
        yield Pipeline(pool)


def test_no_connection_or_lock_is_held_while_the_model_answers(pipeline, monkeypatch):
    workspace = str(uuid.uuid4())
    file_id, _ = pipeline.submit(workspace, CLIENT, "a.csv", CONTENT)

    def ask(columns):
        with pipeline.pool.connection() as db:
            db.execute("SELECT 1 FROM files WHERE id = %s FOR UPDATE NOWAIT", (file_id,))
        return {1: "plan_code"}

    monkeypatch.setattr(model, "ask", ask)
    pipeline.handle(file_id, 1)
    tier = pipeline.detail(workspace, file_id)["columns"][1]
    assert (tier["target"], tier["origin"], tier["review"]) == ("plan_code", "model", True)


def test_an_approval_made_while_the_model_answers_wins(pipeline, monkeypatch):
    workspace = str(uuid.uuid4())
    file_id, _ = pipeline.submit(workspace, CLIENT, "a.csv", CONTENT)

    def ask(columns):
        with pipeline.pool.connection() as db:
            db.execute(
                "INSERT INTO client_columns VALUES (%s, %s, 'Tier', NULL, NULL)",
                (workspace, CLIENT),
            )
        return {1: "plan_code"}

    monkeypatch.setattr(model, "ask", ask)
    pipeline.handle(file_id, 1)
    tier = pipeline.detail(workspace, file_id)["columns"][1]
    assert (tier["target"], tier["origin"], tier["review"]) == (None, "memory", False)


def test_a_second_delivery_during_the_answer_proposes_once(pipeline, monkeypatch):
    workspace = str(uuid.uuid4())
    file_id, _ = pipeline.submit(workspace, CLIENT, "a.csv", CONTENT)
    asked = []

    def ask(columns):
        asked.append(1)
        if len(asked) == 1:
            pipeline.handle(file_id, 1)
        return {1: "plan_code"}

    monkeypatch.setattr(model, "ask", ask)
    pipeline.handle(file_id, 1)
    pipeline.handle(file_id, 1)
    kinds = [e["kind"] for e in pipeline.detail(workspace, file_id)["events"]]
    assert kinds.count("needs_review") == 1
    assert len(asked) == 2  # The third delivery found the work done and did not ask.


def test_the_eval_rejects_a_score_with_failed_model_calls(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr("sys.argv", ["run", "--model"])
    monkeypatch.setattr(model, "ask", lambda columns: None)
    assert run.main() == 1
    assert "Do not use this score" in capsys.readouterr().out
