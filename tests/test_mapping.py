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


def ask_model(monkeypatch, columns, reply):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    sent = []

    def respond(request):
        sent.append(request.content.decode())
        return reply

    client = httpx.Client(transport=httpx.MockTransport(respond))
    return model.suggest(columns, client), sent


def answer(items):
    part = {"text": json.dumps(items)}
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})


def test_model_only_prefills_the_review_and_never_sees_values(monkeypatch):
    columns = [column(["gold", "silver"], "Tier")]
    reply = answer([{"number": 0, "target": "plan_code"}])
    result, sent = ask_model(monkeypatch, columns, reply)
    assert result[0]["target"] == "plan_code" and result[0]["origin"] == "model"
    assert result[0]["review"]
    assert "gold" not in sent[0]


def test_model_answer_that_does_not_fit_the_values_is_dropped(monkeypatch):
    columns = [column(["gold", "silver"], "Tier")]
    reply = answer([{"number": 0, "target": "birth_date"}])
    assert ask_model(monkeypatch, columns, reply)[0] == columns


def test_model_failure_keeps_the_rule_suggestions(monkeypatch):
    columns = [column(["a@example.com", "b@example.com"], "Contact")]
    assert ask_model(monkeypatch, columns, httpx.Response(503))[0] == columns
