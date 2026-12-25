from types import SimpleNamespace

import pytest

from app import pipeline
from app.limits import RateLimiter, visitor_address


def test_limits_are_per_visitor_and_kind_and_reset_each_minute():
    now = [0.0]
    limiter = RateLimiter(reads=2, writes=1, clock=lambda: now[0])
    assert limiter.allow("a", "write") and not limiter.allow("a", "write")
    assert limiter.allow("a", "read") and limiter.allow("b", "write")
    now[0] = 61
    assert limiter.allow("a", "write")


def test_requests_over_the_limit_get_429_but_the_page_still_opens(visitor, swap_state):
    swap_state("limiter", RateLimiter(reads=1, writes=0))
    assert visitor.get("/api/files").status_code == 200
    blocked = visitor.get("/api/files")
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "60"
    assert visitor.post("/api/preview", {}).status_code == 429
    assert visitor.get("/").status_code == 200


@pytest.mark.parametrize(("service", "expected"), [("demo", "3.3.3.3"), (None, "9.9.9.9")])
def test_only_the_last_forwarded_address_is_trusted(monkeypatch, service, expected):
    if service:
        monkeypatch.setenv("K_SERVICE", service)
    else:
        monkeypatch.delenv("K_SERVICE", raising=False)
    request = SimpleNamespace(
        headers={"x-forwarded-for": "1.1.1.1, 3.3.3.3"}, client=SimpleNamespace(host="9.9.9.9")
    )
    assert visitor_address(request) == expected


def test_events_per_file_are_capped(visitor, monkeypatch):
    file = visitor.wait(visitor.send("a-january"), "needs_review")
    visitor.approve(file)
    count = len(visitor.wait(file["id"], "loaded")["events"])
    monkeypatch.setattr(pipeline, "MAX_EVENTS", count + 1)
    for _ in range(3):
        visitor.send("a-january")
    assert len(visitor.get(f"/api/files/{file['id']}").json()["events"]) == count + 1
    response = visitor.post(f"/api/files/{file['id']}/redeliver")
    assert response.status_code == 409 and "limit" in response.json()["detail"]


def test_the_oldest_files_and_their_approvals_go_first(visitor, other_visitor, monkeypatch):
    visitor.approve(visitor.wait(visitor.send("a-january"), "needs_review"))
    # The clean-up runs before the insert: at zero, only the new file stays.
    monkeypatch.setattr(pipeline, "MAX_STORED_FILES", 0)
    other_visitor.send("b")
    monkeypatch.undo()
    assert visitor.get("/api/files").json()["files"] == []
    assert len(other_visitor.get("/api/files").json()["files"]) == 1
    # Without the old approvals, the first file waits for a person again.
    visitor.wait(visitor.send("a-january"), "needs_review")


def test_browsers_revalidate_the_page_after_a_deploy(app_client):
    for path in ("/", "/static/app.js", "/static/style.css"):
        response = app_client.get(path)
        assert response.headers["cache-control"] == "no-cache"
        unchanged = app_client.get(path, headers={"If-None-Match": response.headers["etag"]})
        assert path == "/" or unchanged.status_code == 304
