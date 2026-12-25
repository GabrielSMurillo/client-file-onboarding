import os
import shutil
import tempfile
import time
import uuid

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def database_url():
    if url := os.getenv("TEST_DATABASE_URL"):
        yield url
        return
    import pgserver

    # A short path: Unix socket paths have a length limit.
    folder = tempfile.mkdtemp(prefix="pg", dir="/tmp")
    server = pgserver.get_server(folder, cleanup_mode="stop")
    yield server.get_uri()
    server.cleanup()
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="session")
def app_client(database_url):
    os.environ["DATABASE_URL"] = database_url
    os.environ["RETRY_BASE_SECONDS"] = "0.01"
    os.environ["READS_PER_MINUTE"] = os.environ["WRITES_PER_MINUTE"] = "1000000"
    for name in ("GEMINI_API_KEY", "PUBSUB_TOPIC"):
        os.environ.pop(name, None)
    from app.main import app

    with TestClient(app) as client:
        yield client


class Visitor:
    """One browser with its own workspace."""

    def __init__(self, client):
        self.client = client
        self.headers = {"X-Workspace": str(uuid.uuid4())}

    def get(self, path):
        return self.client.get(path, headers=self.headers)

    def post(self, path, body=None):
        return self.client.post(path, headers=self.headers, json=body)

    def send(self, sample, fail_times=0):
        response = self.post("/api/files", {"sample": sample, "fail_times": fail_times})
        assert response.status_code == 202, response.text
        return response.json()["id"]

    def wait(self, file_id, status):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            file = self.get(f"/api/files/{file_id}").json()
            if file["status"] == status:
                return file
            time.sleep(0.02)
        raise AssertionError(f"wanted {status}, got {file['status']}: {file['events']}")

    def approve(self, file, **changes):
        """Approve the proposal. changes maps a header to (target, date format)."""
        columns = []
        for column in file["columns"]:
            default = (column["target"], column["date_format"])
            target, date_format = changes.get(column["header"], default)
            columns.append({"target": target, "date_format": date_format})
        return self.post(f"/api/files/{file['id']}/approve", {"columns": columns})

    def members(self):
        return self.get("/api/files").json()["members"]


@pytest.fixture
def visitor(app_client):
    return Visitor(app_client)


@pytest.fixture
def other_visitor(app_client):
    return Visitor(app_client)


@pytest.fixture
def swap_state(app_client):
    """Replace parts of the app for one test. monkeypatch deletes them instead of restoring."""
    from app.main import app

    before = {}

    def swap(name, value):
        before.setdefault(name, getattr(app.state, name))
        setattr(app.state, name, value)

    yield swap
    for name, value in before.items():
        setattr(app.state, name, value)
