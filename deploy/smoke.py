"""Walk one file through a running demo: review, a failed attempt, a load and a redelivery.

Usage: uv run python deploy/smoke.py http://localhost:8080
"""

import sys
import time
import uuid

import httpx


def main(url: str) -> None:
    headers = {"X-Workspace": str(uuid.uuid4())}
    with httpx.Client(base_url=url, headers=headers, timeout=30) as http:

        def call(method: str, path: str, body: dict | None = None) -> dict:
            response = http.request(method, path, json=body)
            response.raise_for_status()
            return response.json()

        def wait(file_id: str, done) -> dict:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                file = call("GET", f"/api/files/{file_id}")
                if done(file):
                    return file
                time.sleep(0.25)
            raise SystemExit(f"Timed out in status {file['status']}: {file['events']}")

        def happened(file: dict, kind: str) -> bool:
            return any(event["kind"] == kind for event in file["events"])

        http.get("/").raise_for_status()
        file_id = call("POST", "/api/files", {"sample": "a-january", "fail_times": 1})["id"]
        file = wait(file_id, lambda f: f["status"] == "needs_review")
        columns = [{k: c[k] for k in ("target", "date_format")} for c in file["columns"]]
        call("POST", f"/api/files/{file_id}/approve", {"columns": columns})
        file = wait(file_id, lambda f: f["status"] == "loaded")
        assert happened(file, "attempt_failed"), file["events"]
        assert (file["rows_loaded"], file["rows_quarantined"]) == (96, 4), file
        call("POST", f"/api/files/{file_id}/redeliver")
        wait(file_id, lambda f: happened(f, "redelivery_ignored"))
        assert call("GET", "/api/files")["members"] == 96
    print("Smoke test passed: 96 rows loaded once, 4 quarantined, 1 failed attempt retried.")


if __name__ == "__main__":
    main(sys.argv[1])
