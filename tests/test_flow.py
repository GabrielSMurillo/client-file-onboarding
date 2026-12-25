import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.broker import MAX_ATTEMPTS
from app.main import app


def kinds(file):
    return [event["kind"] for event in file["events"]]


def load_january(visitor, fail_times=0):
    file = visitor.wait(visitor.send("a-january", fail_times), "needs_review")
    assert visitor.approve(file).status_code == 202
    return file["id"]


def test_first_file_waits_for_a_person_then_loads_and_quarantines(visitor):
    file = visitor.wait(visitor.send("a-january"), "needs_review")
    assert not any(c["review"] for c in file["columns"])
    assert visitor.members() == 0

    visitor.approve(file)
    file = visitor.wait(file["id"], "loaded")
    assert (file["rows_loaded"], file["rows_quarantined"]) == (96, 4)
    assert visitor.members() == 96
    assert {q["row_number"]: q["reasons"] for q in file["quarantine"]} == {
        8: ["birth_date is not a valid MM/DD/YYYY date"],
        19: ["member_id is missing"],
        34: ["member_id is repeated in this file"],
        53: ["coverage ends before it starts"],
    }


def test_layout_change_asks_only_about_new_columns_then_runs_alone(visitor):
    visitor.wait(load_january(visitor), "loaded")

    february = visitor.wait(visitor.send("a-february"), "needs_review")
    assert [c["header"] for c in february["columns"] if c["review"]] == ["Cell", "Comments"]
    assert visitor.approve(february, Cell=("phone", None)).status_code == 202
    visitor.wait(february["id"], "loaded")

    march = visitor.wait(visitor.send("a-march"), "loaded")
    assert "auto_approved" in kinds(march) and "needs_review" not in kinds(march)
    assert visitor.members() == 120


def test_same_file_twice_is_loaded_once(visitor):
    file_id = load_january(visitor)
    visitor.wait(file_id, "loaded")
    again = visitor.post("/api/files", {"sample": "a-january"}).json()
    assert again == {"id": file_id, "accepted": False}
    assert visitor.members() == 96


def test_duplicate_deliveries_load_once(visitor):
    file_id = load_january(visitor)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: app.state.pipeline.handle(file_id, 1), range(16)))
    assert kinds(visitor.wait(file_id, "loaded")).count("loaded") == 1
    assert visitor.members() == 96


def test_failure_midway_rolls_back_and_a_retry_recovers(visitor):
    file = visitor.wait(load_january(visitor, fail_times=2), "loaded")
    assert kinds(file)[-3:] == ["attempt_failed", "attempt_failed", "loaded"]
    assert visitor.members() == 96


def test_dead_letter_leaves_no_rows_and_can_be_replayed(visitor):
    file_id = load_january(visitor, fail_times=MAX_ATTEMPTS)
    file = visitor.wait(file_id, "dead_letter")
    assert kinds(file).count("attempt_failed") == MAX_ATTEMPTS
    assert visitor.members() == 0

    assert visitor.post(f"/api/files/{file_id}/replay").status_code == 202
    visitor.wait(file_id, "loaded")
    assert visitor.members() == 96
    assert visitor.post(f"/api/files/{file_id}/replay").status_code == 409


def test_ambiguous_dates_cannot_be_approved_without_a_format(visitor):
    file = visitor.wait(visitor.send("d"), "needs_review")
    assert {c["header"] for c in file["columns"] if c["review"]} == {
        "Date of Birth",
        "Effective Date",
    }
    refused = visitor.approve(file)
    assert refused.status_code == 409 and "needs a date format" in refused.json()["detail"]
    accepted = visitor.approve(
        file,
        **{
            "Date of Birth": ("birth_date", "MM/DD/YYYY"),
            "Effective Date": ("effective_date", "MM/DD/YYYY"),
        },
    )
    assert accepted.status_code == 202
    assert visitor.wait(file["id"], "loaded")["rows_quarantined"] == 0


def test_spanish_and_legacy_files_load_every_row(visitor):
    for sample, count in (("b", 80), ("c", 90)):
        file = visitor.wait(visitor.send(sample), "needs_review")
        assert visitor.approve(file).status_code == 202
        file = visitor.wait(file["id"], "loaded")
        assert (file["rows_loaded"], file["rows_quarantined"]) == (count, 0)


def test_visitors_cannot_reach_each_other(visitor, other_visitor):
    file = visitor.wait(visitor.send("a-january"), "needs_review")
    path = f"/api/files/{file['id']}"
    assert other_visitor.get(path).status_code == 404
    assert other_visitor.approve(file).status_code == 404
    assert other_visitor.post(f"{path}/replay").status_code == 409
    assert other_visitor.get("/api/files").json()["files"] == []


def test_totals_count_only_what_people_were_asked(visitor):
    visitor.wait(load_january(visitor), "loaded")
    february = visitor.wait(visitor.send("a-february"), "needs_review")
    visitor.approve(february)
    visitor.wait(february["id"], "loaded")
    assert visitor.get("/api/files").json()["totals"] == {
        "files_loaded": 2,
        "rows_held": 4,
        "columns": 21,
        "columns_asked": 2,
    }


def test_redelivery_changes_nothing_and_is_recorded(visitor):
    file_id = load_january(visitor)
    visitor.wait(file_id, "loaded")
    assert visitor.post(f"/api/files/{file_id}/redeliver").status_code == 202
    deadline = time.monotonic() + 5
    while "redelivery_ignored" not in kinds(visitor.wait(file_id, "loaded")):
        assert time.monotonic() < deadline
    assert visitor.members() == 96


def build(visitor, **recipe):
    response = visitor.post("/api/files", {"recipe": recipe})
    assert response.status_code == 202, response.text
    return response.json()["id"]


@pytest.mark.parametrize("dates", ["month_first", "day_first", "year_first", "ambiguous"])
@pytest.mark.parametrize("headers", ["english", "spanish", "abbreviated", "meaningless"])
def test_every_built_file_reaches_review(visitor, headers, dates):
    file = visitor.wait(build(visitor, headers=headers, dates=dates), "needs_review")
    asked = [c for c in file["columns"] if c["review"]]
    if headers == "meaningless":
        assert len(asked) == len(file["columns"])
    elif dates == "ambiguous":
        assert len(asked) == 3
    else:
        assert not asked and visitor.approve(file).status_code == 202
        assert visitor.wait(file["id"], "loaded")["rows_quarantined"] == 0


def test_built_problems_are_held_back_and_next_month_runs_alone(visitor):
    problems = ["impossible_date", "missing_id", "repeated_id", "broken_email"]
    file = visitor.wait(build(visitor, problems=problems), "needs_review")
    visitor.approve(file)
    file = visitor.wait(file["id"], "loaded")
    assert (file["rows_loaded"], file["rows_quarantined"]) == (31, 4)
    visitor.wait(build(visitor, month=2), "loaded")


def test_changing_the_date_order_later_asks_again(visitor):
    visitor.approve(visitor.wait(build(visitor), "needs_review"))
    changed = visitor.wait(build(visitor, month=2, dates="day_first"), "needs_review")
    asked = [c["header"] for c in changed["columns"] if c["review"]]
    assert asked == ["Date of Birth", "Start Date", "End Date"]
