"""File state machine. Every step can run twice without changing the result.

received -> needs_review -> approved -> loaded, or dead_letter after repeated failures.
Each step locks the file row and commits the data and the new status together.
"""

import csv
import hashlib
import io

from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app import mapping, model

MAX_BYTES = 1_000_000
MAX_ROWS = 5_000
MAX_FILES = 40
MAX_STORED_FILES = 5_000  # Across all visitors, to stay inside a small database.
MAX_EVENTS = 50  # Per file. Only repeated deliveries and duplicates can reach it.


class Rejected(Exception):
    """The request cannot be accepted. The message is safe to show."""


def parse(content: str) -> tuple[list[str], list[list[str]]]:
    first_line = content.partition("\n")[0]
    delimiter = max(",;\t|", key=first_line.count)
    table = [r for r in csv.reader(io.StringIO(content), delimiter=delimiter) if any(r)]
    if len(table) < 2:
        raise Rejected("The file needs a header and at least one row.")
    headers = [h.strip() for h in table[0]]
    if len(set(headers)) != len(headers) or "" in headers:
        raise Rejected("Every column needs its own name.")
    if len(table) - 1 > MAX_ROWS:
        raise Rejected(f"The limit is {MAX_ROWS} rows.")
    for number, row in enumerate(table[1:], start=1):
        if len(row) != len(headers):
            raise Rejected(f"Row {number} has {len(row)} cells, but the header has {len(headers)}.")
    return headers, table[1:]


def _event(db: Connection, file_id, kind: str, detail: str = "") -> None:
    db.execute(
        "INSERT INTO events (file_id, kind, detail) VALUES (%s, %s, %s)", (file_id, kind, detail)
    )


def _repeatable_event(db: Connection, file_id, kind: str, detail: str) -> None:
    """Record an event that a visitor can cause without end, up to a limit."""
    if _count_events(db, file_id) < MAX_EVENTS:
        _event(db, file_id, kind, detail)


def _count_events(db: Connection, file_id) -> int:
    return db.execute("SELECT count(*) AS n FROM events WHERE file_id = %s", (file_id,)).fetchone()[
        "n"
    ]


class Pipeline:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def submit(
        self, workspace: str, client: str, name: str, content: str, fail_times: int = 0
    ) -> tuple[str, bool]:
        """Store a file. Returns its id and whether it still needs processing."""
        if len(content.encode()) > MAX_BYTES:
            raise Rejected("The file is too large.")
        parse(content)
        digest = hashlib.sha256(content.encode()).hexdigest()
        with self.pool.connection() as db:
            self._clean_up(db)
            count = db.execute(
                "SELECT count(*) AS n FROM files WHERE workspace = %s", (workspace,)
            ).fetchone()["n"]
            if count >= MAX_FILES:
                raise Rejected("This workspace is full. Start a new one.")
            row = db.execute(
                """INSERT INTO files (workspace, client, name, sha256, content, fail_times)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (workspace, client, sha256) DO NOTHING RETURNING id""",
                (workspace, client, name, digest, content, fail_times),
            ).fetchone()
            if row:
                _event(db, row["id"], "received", name)
                return str(row["id"]), True
            row = db.execute(
                "SELECT id, status FROM files WHERE workspace=%s AND client=%s AND sha256=%s",
                (workspace, client, digest),
            ).fetchone()
            _repeatable_event(
                db, row["id"], "duplicate_ignored", "Same content as this file; nothing loaded."
            )
            # Publish again if an earlier request stored the file but failed to publish it.
            return str(row["id"]), row["status"] in ("received", "approved")

    def _clean_up(self, db: Connection) -> None:
        """Drop files after a day, or sooner when the demo holds too many."""
        db.execute(
            """DELETE FROM files WHERE created_at < now() - interval '1 day' OR id IN (
                SELECT id FROM files ORDER BY created_at DESC OFFSET %s)""",
            (MAX_STORED_FILES,),
        )
        # A returning visitor starts the tour again, so old approvals must not answer for them.
        db.execute(
            """DELETE FROM client_columns c WHERE NOT EXISTS (
                SELECT 1 FROM files f WHERE f.workspace = c.workspace)"""
        )

    def handle(self, file_id: str, attempt: int) -> None:
        """Process one delivery. Duplicates find the work done and return."""
        answers = self._ask_model(file_id) if model.enabled() else None
        with self.pool.connection() as db:
            file = self._lock(db, file_id)
            if file and file["status"] == "received":
                self._propose(db, file, answers)
            elif file and file["status"] == "loaded":
                _repeatable_event(
                    db, file_id, "redelivery_ignored", "Already loaded. Nothing changed."
                )
        try:
            with self.pool.connection() as db:
                file = self._lock(db, file_id)
                if file and file["status"] == "approved":
                    self._load(db, file, attempt)
        except Exception as error:
            # The load rolled back. Record the failure in its own transaction.
            with self.pool.connection() as db:
                _event(db, file_id, "attempt_failed", f"Attempt {attempt}: {error}")
            raise

    def _lock(self, db: Connection, file_id: str) -> dict | None:
        return db.execute("SELECT * FROM files WHERE id = %s FOR UPDATE", (file_id,)).fetchone()

    def _ask_model(self, file_id: str) -> dict[int, str] | None:
        """Ask while no connection is open: a slow answer must not hold a lock or a connection."""
        with self.pool.connection() as db:
            file = db.execute("SELECT * FROM files WHERE id = %s", (file_id,)).fetchone()
            if not file or file["status"] != "received":
                return None
            memory = self._memory(db, file)
        return model.ask(mapping.propose(*parse(file["content"]), memory))

    def _memory(self, db: Connection, file: dict) -> dict[str, dict]:
        """Columns that a person approved in earlier files from this client."""
        return {
            r["header"]: {"target": r["target"], "date_format": r["date_format"]}
            for r in db.execute(
                """SELECT header, target, date_format FROM client_columns
                WHERE workspace = %s AND client = %s""",
                (file["workspace"], file["client"]),
            )
        }

    def _propose(self, db: Connection, file: dict, answers: dict[int, str] | None) -> None:
        headers, rows = parse(file["content"])
        # Read the approvals again: a person may have changed them while the model was answering.
        memory = self._memory(db, file)
        columns = [
            column | {"asked": column["review"]}
            for column in model.apply(mapping.propose(headers, rows, memory), answers)
        ]
        pending = sum(c["review"] for c in columns)
        # The first file from a client always waits for a person, even when every column is clear.
        automatic = bool(memory) and not pending and not mapping.problems(columns)
        db.execute(
            "UPDATE files SET columns = %s, preview = %s, status = %s WHERE id = %s",
            (
                Jsonb(columns),
                Jsonb(rows[:3]),
                "approved" if automatic else "needs_review",
                file["id"],
            ),
        )
        if automatic:
            _event(
                db, file["id"], "auto_approved", "Every column was already approved or is clear."
            )
        else:
            _event(db, file["id"], "needs_review", f"{pending} of {len(columns)} columns to check.")

    def approve(self, workspace: str, file_id: str, choices: list[dict]) -> None:
        """Save a person's decisions and remember them for this client."""
        with self.pool.connection() as db:
            file = self._lock(db, file_id)
            if not file or str(file["workspace"]) != workspace:
                raise LookupError(file_id)
            if file["status"] != "needs_review":
                raise Rejected("This file is not waiting for review.")
            if len(choices) != len(file["columns"]):
                raise Rejected("Send one decision for every column.")
            columns = []
            for column, choice in zip(file["columns"], choices, strict=True):
                target = choice["target"]
                fmt = choice["date_format"] if target in mapping.DATE_TARGETS else None
                changed = (target, fmt) != (column["target"], column["date_format"])
                origin = "person" if changed else column["origin"]
                columns.append(
                    column
                    | {"target": target, "date_format": fmt, "review": False, "origin": origin}
                )
            if found := mapping.problems(columns):
                raise Rejected("; ".join(found).capitalize() + ".")
            with db.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO client_columns VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (workspace, client, header) DO UPDATE
                    SET target = excluded.target, date_format = excluded.date_format""",
                    [
                        (workspace, file["client"], c["header"], c["target"], c["date_format"])
                        for c in columns
                    ],
                )
            db.execute(
                "UPDATE files SET columns = %s, status = 'approved' WHERE id = %s",
                (Jsonb(columns), file_id),
            )
            changes = sum(c["origin"] == "person" for c in columns)
            _event(db, file_id, "approved", f"By a person, with {changes} changes.")

    def _load(self, db: Connection, file: dict, attempt: int) -> None:
        _, rows = parse(file["content"])
        good, bad, seen = [], [], set()
        for number, row in enumerate(rows, start=1):
            member, errors = mapping.convert(file["columns"], row)
            if member["member_id"] in seen:
                errors.append("member_id is repeated in this file")
            if errors:
                bad.append((file["id"], number, errors))
            else:
                seen.add(member["member_id"])
                good.append(
                    member
                    | {
                        "workspace": file["workspace"],
                        "client": file["client"],
                        "file_id": file["id"],
                    }
                )
        half = len(good) // 2
        with db.cursor() as cursor:
            cursor.executemany(UPSERT, good[:half])
            if attempt <= file["fail_times"]:
                raise RuntimeError(f"simulated failure after {half} rows; rolled back")
            cursor.executemany(UPSERT, good[half:])
            cursor.executemany("INSERT INTO quarantine VALUES (%s, %s, %s)", bad)
        db.execute(
            """UPDATE files SET status = 'loaded', error = NULL, rows_loaded = %s,
            rows_quarantined = %s WHERE id = %s""",
            (len(good), len(bad), file["id"]),
        )
        _event(db, file["id"], "loaded", f"{len(good)} rows loaded, {len(bad)} quarantined.")

    def dead_letter(self, file_id: str, error: str | None = None) -> None:
        """Set a file aside. Pub/Sub does not send the error, so the event log supplies it."""
        with self.pool.connection() as db:
            row = db.execute(
                """UPDATE files SET status = 'dead_letter', error = coalesce(%s, (
                    SELECT detail FROM events WHERE file_id = files.id AND kind = 'attempt_failed'
                    ORDER BY id DESC LIMIT 1), 'Delivery failed.')
                WHERE id = %s AND status IN ('received', 'approved') RETURNING id""",
                (error, file_id),
            ).fetchone()
            if row:
                _event(db, file_id, "dead_letter", "No attempts left. Waiting for a replay.")

    def replay(self, workspace: str, file_id: str) -> None:
        """Return a dead-lettered file to the step where it failed."""
        with self.pool.connection() as db:
            row = db.execute(
                """UPDATE files SET error = NULL, fail_times = 0,
                status = CASE WHEN columns IS NULL THEN 'received' ELSE 'approved' END
                WHERE id = %s AND workspace = %s AND status = 'dead_letter' RETURNING id""",
                (file_id, workspace),
            ).fetchone()
            if not row:
                raise Rejected("Only a dead-lettered file can be replayed.")
            _event(db, file_id, "replayed", "Sent back by a person.")

    def overview(self, workspace: str) -> dict:
        with self.pool.connection() as db:
            files = db.execute(
                """SELECT id, client, name, status, rows_loaded, rows_quarantined, columns
                FROM files WHERE workspace = %s ORDER BY created_at DESC, id""",
                (workspace,),
            ).fetchall()
            members = db.execute(
                "SELECT count(*) AS n FROM members WHERE workspace = %s", (workspace,)
            ).fetchone()["n"]
        loaded = [f for f in files if f["status"] == "loaded"]
        columns = [c for f in loaded for c in f["columns"]]
        for file in files:
            del file["columns"]
        return {
            "files": files,
            "members": members,
            "totals": {
                "files_loaded": len(loaded),
                "rows_held": sum(f["rows_quarantined"] for f in loaded),
                "columns": len(columns),
                "columns_asked": sum(c["asked"] for c in columns),
            },
        }

    def check_loaded(self, workspace: str, file_id: str) -> None:
        if self.detail(workspace, file_id)["status"] != "loaded":
            raise Rejected("Only a loaded file can be delivered again.")
        with self.pool.connection() as db:
            if _count_events(db, file_id) >= MAX_EVENTS:
                raise Rejected("This file has reached the demo's limit of repeated deliveries.")

    def detail(self, workspace: str, file_id: str) -> dict:
        with self.pool.connection() as db:
            file = db.execute(
                """SELECT id, client, name, status, columns, preview, error, rows_loaded,
                rows_quarantined FROM files WHERE id = %s AND workspace = %s""",
                (file_id, workspace),
            ).fetchone()
            if not file:
                raise LookupError(file_id)
            file["events"] = db.execute(
                "SELECT at, kind, detail FROM events WHERE file_id = %s ORDER BY id", (file_id,)
            ).fetchall()
            file["quarantine"] = db.execute(
                """SELECT row_number, reasons FROM quarantine WHERE file_id = %s
                ORDER BY row_number LIMIT 50""",
                (file_id,),
            ).fetchall()
            file["members"] = db.execute(
                """SELECT member_id, first_name, last_name, birth_date, sex, plan_code,
                effective_date, termination_date FROM members WHERE file_id = %s
                ORDER BY member_id LIMIT 5""",
                (file_id,),
            ).fetchall()
        return file


UPSERT = """
INSERT INTO members (workspace, client, member_id, first_name, last_name, birth_date, sex,
    email, phone, plan_code, effective_date, termination_date, file_id)
VALUES (%(workspace)s, %(client)s, %(member_id)s, %(first_name)s, %(last_name)s,
    %(birth_date)s, %(sex)s, %(email)s, %(phone)s, %(plan_code)s, %(effective_date)s,
    %(termination_date)s, %(file_id)s)
ON CONFLICT (workspace, client, member_id) DO UPDATE SET
    first_name = excluded.first_name, last_name = excluded.last_name,
    birth_date = excluded.birth_date, sex = excluded.sex, email = excluded.email,
    phone = excluded.phone, plan_code = excluded.plan_code,
    effective_date = excluded.effective_date, termination_date = excluded.termination_date,
    file_id = excluded.file_id
"""
