import json

import httpx
import pytest

from app import mapping, model
from app.pipeline import Rejected, parse


def column(values, header="Anything"):
    return mapping.propose([header], [[v] for v in values])[0]


def test_profile_holds_no_cell_values():
    shape = mapping.profile(["Rojas, Ana", "Vega, Luis"])
    assert "Rojas" not in json.dumps(shape) and "Ana" not in json.dumps(shape)


def test_known_header_with_wrong_values_goes_to_review():
    result = column(["Bogota", "Lima"], "Date of Birth")
    assert result["review"] and result["target"] is None


def test_two_columns_for_one_target_both_go_to_review():
    rows = [["A1", "B1"], ["A2", "B2"]]
    result = mapping.propose(["Member ID", "Subscriber ID"], rows)
    assert [c["review"] for c in result] == [True, True]


def test_memory_is_ignored_when_the_date_format_changes():
    memory = {"DOB": {"target": "birth_date", "date_format": "MM/DD/YYYY"}}
    rows = [["25/01/1980"], ["30/06/1975"]]
    result = mapping.propose(["DOB"], rows, memory)[0]
    assert result["review"] and result["date_format"] == "DD/MM/YYYY"


def test_compact_dates_need_eight_digits():
    assert mapping.parse_date("2026111", "YYYYMMDD") is None


@pytest.mark.parametrize("content", ["a,b\n", "a,a\n1,2\n", "a,b\n1\n"])
def test_malformed_files_are_rejected(content):
    with pytest.raises(Rejected):
        parse(content)


def ask_model(monkeypatch, columns, *replies):
    """Ask a fake server that gives one reply per request. An exception is a lost request."""
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(model, "RETRY_WAIT_SECONDS", 0)
    sent = []

    def respond(request):
        sent.append(request.content.decode())
        reply = replies[len(sent) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = httpx.Client(transport=httpx.MockTransport(respond))
    return model.ask(columns, client), sent


def answer(items):
    part = {"text": json.dumps(items)}
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})


PLAN = [{"number": 0, "target": "plan_code"}]


def test_model_only_prefills_the_review_and_never_sees_values(monkeypatch):
    columns = [column(["gold", "silver"], "Tier")]
    answers, sent = ask_model(monkeypatch, columns, answer(PLAN))
    result = model.apply(columns, answers)
    assert result[0]["target"] == "plan_code" and result[0]["origin"] == "model"
    assert result[0]["review"]
    assert "gold" not in sent[0]


def test_model_cannot_change_a_column_that_needs_no_review():
    columns = [column(["A1", "A2"], "Member ID")]
    assert not columns[0]["review"]
    assert model.apply(columns, {0: "none"}) == columns


def test_model_answer_that_does_not_fit_the_values_is_dropped(monkeypatch):
    columns = [column(["gold", "silver"], "Tier")]
    reply = answer([{"number": 0, "target": "birth_date"}])
    assert model.apply(columns, ask_model(monkeypatch, columns, reply)[0]) == columns


@pytest.mark.parametrize("first", [httpx.Response(429), httpx.ConnectTimeout("slow")])
def test_a_busy_model_is_asked_once_more(monkeypatch, first):
    columns = [column(["gold", "silver"], "Tier")]
    answers, sent = ask_model(monkeypatch, columns, first, answer(PLAN))
    assert answers == {0: "plan_code"} and len(sent) == 2


@pytest.mark.parametrize(
    ("replies", "requests"),
    [
        ([httpx.Response(503), httpx.Response(503)], 2),
        ([httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")], 2),
        ([httpx.Response(400)], 1),
        ([httpx.Response(200, json={"candidates": []})], 1),
    ],
)
def test_model_failure_is_reported_and_keeps_the_rule_suggestions(monkeypatch, replies, requests):
    columns = [column(["a@example.com", "b@example.com"], "Contact")]
    answers, sent = ask_model(monkeypatch, columns, *replies)
    assert answers is None and len(sent) == requests
    assert model.apply(columns, answers) == columns
