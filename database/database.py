
import hashlib
import json
import sqlite3

from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATABASE_DIRECTORY = PROJECT_ROOT / "database"
DATABASE_FILE = DATABASE_DIRECTORY / "tasks.db"


@contextmanager
def get_connection():
    """Provide a database connection and always close it."""

    DATABASE_DIRECTORY.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        DATABASE_FILE,
        timeout=10,
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    try:
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def ensure_column(
    connection,
    table_name: str,
    column_name: str,
    definition: str,
):
    """Add a database column only when it does not already exist."""

    existing_columns = {
        row["name"]
        for row in connection.execute(
            f"PRAGMA table_info({table_name})"
        )
    }

    if column_name not in existing_columns:
        connection.execute(
            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
        )


def initialize_database():
    """Create all required database tables if they do not exist."""

    with get_connection() as connection:

        # Existing task history table.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                result TEXT,
                error TEXT
            )
            """
        )

        # Stores actions awaiting or requiring approval.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_requests (
                approval_id TEXT PRIMARY KEY,
                tool_name TEXT NOT NULL,
                arguments_json TEXT NOT NULL,
                arguments_hash TEXT NOT NULL,
                requested_by TEXT NOT NULL DEFAULT 'kelvin',
                decided_by TEXT,
                status TEXT NOT NULL CHECK (
                    status IN (
                        'pending',
                        'approved',
                        'rejected',
                        'expired',
                        'executed',
                        'failed'
                    )
                ),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decided_at TEXT,
                execution_task_id TEXT
            )
            """
        )

        # Stores the history of approval-related events.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_events (
                event_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                event_details TEXT,
                actor TEXT NOT NULL DEFAULT 'system',
                created_at TEXT NOT NULL,
                FOREIGN KEY (approval_id)
                    REFERENCES approval_requests(approval_id)
            )
            """
        )

        # Safely migrate existing approval tables.
        ensure_column(
            connection,
            "approval_requests",
            "requested_by",
            "TEXT NOT NULL DEFAULT 'kelvin'",
        )

        ensure_column(
            connection,
            "approval_requests",
            "decided_by",
            "TEXT",
        )

        ensure_column(
            connection,
            "approval_events",
            "actor",
            "TEXT NOT NULL DEFAULT 'system'",
        )

        # Indexes for efficient approval lookups.
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_approval_requests_status
            ON approval_requests(status)
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS
            idx_approval_events_approval_id
            ON approval_events(approval_id)
            """
        )


def calculate_arguments_hash(arguments_json: str) -> str:
    """Calculate a SHA-256 fingerprint of serialized arguments."""

    return hashlib.sha256(
        arguments_json.encode("utf-8")
    ).hexdigest()


def validate_approval_request(approval: dict):
    """Validate approval request data before database insertion."""

    if not isinstance(approval, dict):
        raise ValueError("Approval request must be a dictionary.")

    required_fields = (
        "approval_id",
        "tool_name",
        "arguments_json",
        "arguments_hash",
        "status",
        "created_at",
        "expires_at",
        "requested_by",
    )

    for field in required_fields:
        if field not in approval:
            raise ValueError(f"Missing approval field: {field}")

    for field in ("approval_id", "tool_name", "requested_by"):
        value = approval[field]

        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string.")

    if approval["status"] != "pending":
        raise ValueError("New approval requests must have pending status.")

    if not isinstance(approval["arguments_json"], str):
        raise ValueError("Approval arguments must be serialized JSON.")

    try:
        arguments = json.loads(approval["arguments_json"])

    except (json.JSONDecodeError, TypeError):
        raise ValueError("Approval arguments must contain valid JSON.")

    if not isinstance(arguments, dict):
        raise ValueError("Approval arguments must be a JSON object.")

    expected_hash = calculate_arguments_hash(
        approval["arguments_json"]
    )

    if expected_hash != approval["arguments_hash"]:
        raise ValueError("Approval arguments hash does not match.")

    try:
        created_at = datetime.fromisoformat(
            approval["created_at"]
        )

        expires_at = datetime.fromisoformat(
            approval["expires_at"]
        )

    except (ValueError, TypeError):
        raise ValueError(
            "Approval timestamps must be valid ISO 8601 dates."
        )

    if created_at.tzinfo is None or expires_at.tzinfo is None:
        raise ValueError(
            "Approval timestamps must include a timezone."
        )

    if expires_at <= created_at:
        raise ValueError(
            "Approval expiration must be later than creation."
        )


def validate_approval_event(event: dict, approval: dict):
    """Validate the creation event before database insertion."""

    if not isinstance(event, dict):
        raise ValueError("Approval event must be a dictionary.")

    required_fields = (
        "event_id",
        "approval_id",
        "event_type",
        "created_at",
        "actor",
    )

    for field in required_fields:
        if field not in event:
            raise ValueError(f"Missing event field: {field}")

    for field in ("event_id", "approval_id", "event_type", "actor"):
        value = event[field]

        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string.")

    if event["approval_id"] != approval["approval_id"]:
        raise ValueError(
            "Event approval ID does not match the approval request."
        )

    if event["event_type"] != "created":
        raise ValueError(
            "New approval requests must have a created event."
        )

    if event["actor"] != approval["requested_by"]:
        raise ValueError(
            "Event actor must match the approval requester."
        )

    try:
        event_created_at = datetime.fromisoformat(
            event["created_at"]
        )

    except (ValueError, TypeError):
        raise ValueError(
            "Event timestamp must be a valid ISO 8601 date."
        )

    if event_created_at.tzinfo is None:
        raise ValueError(
            "Event timestamp must include a timezone."
        )

    event_details = event.get("event_details")

    if event_details is not None and not isinstance(event_details, str):
        raise ValueError(
            "Event details must be a string or None."
        )


def create_approval_request(approval: dict, event: dict):
    """Save an approval request and its creation event atomically."""

    validate_approval_request(approval)
    validate_approval_event(event, approval)

    with get_connection() as connection:

        # Acquire the write lock before inserting either record.
        connection.execute("BEGIN IMMEDIATE")

        connection.execute(
            """
            INSERT INTO approval_requests (
                approval_id,
                tool_name,
                arguments_json,
                arguments_hash,
                requested_by,
                status,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval["approval_id"],
                approval["tool_name"],
                approval["arguments_json"],
                approval["arguments_hash"],
                approval["requested_by"],
                approval["status"],
                approval["created_at"],
                approval["expires_at"],
            ),
        )

        connection.execute(
            """
            INSERT INTO approval_events (
                event_id,
                approval_id,
                event_type,
                event_details,
                created_at,
                actor
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"],
                event["approval_id"],
                event["event_type"],
                event.get("event_details"),
                event["created_at"],
                event["actor"],
            ),
        )


def get_approval_request(approval_id: str) -> dict | None:
    """Retrieve an approval request by its ID."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM approval_requests
            WHERE approval_id = ?
            """,
            (approval_id,),
        ).fetchone()

    if row is None:
        return None

    approval = dict(row)

    approval["arguments"] = json.loads(
        approval.pop("arguments_json")
    )

    return approval


def get_approval_events(approval_id: str) -> list:
    """Retrieve the event history for an approval request."""

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM approval_events
            WHERE approval_id = ?
            ORDER BY created_at ASC, event_id ASC
            """,
            (approval_id,),
        ).fetchall()

    return [dict(row) for row in rows]


def decide_approval_request(
    approval_id: str,
    decision: str,
    actor: str,
) -> dict:
    """Approve or reject a pending request atomically."""

    if decision not in ("approved", "rejected"):
        raise ValueError(
            "Decision must be approved or rejected."
        )

    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("Actor identity is required.")

    actor = actor.strip()

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    with get_connection() as connection:

        # Acquire the write lock before checking the current state.
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT * FROM approval_requests
            WHERE approval_id = ?
            """,
            (approval_id,),
        ).fetchone()

        if row is None:
            raise ValueError("Approval request not found.")

        approval = dict(row)

        if approval["status"] != "pending":
            raise ValueError(
                "Only pending approval requests can be decided."
            )

        try:
            expires_at = datetime.fromisoformat(
                approval["expires_at"]
            )

        except (ValueError, TypeError):
            raise ValueError(
                "Approval expiration must be a valid ISO 8601 date."
            )

        if expires_at.tzinfo is None:
            raise ValueError(
                "Approval expiration must include a timezone."
            )

        if now >= expires_at:

            connection.execute(
                """
                UPDATE approval_requests
                SET status = 'expired'
                WHERE approval_id = ?
                  AND status = 'pending'
                """,
                (approval_id,),
            )

            event_type = "expired"
            new_status = "expired"
            decided_by = None
            decided_at = None

        else:

            cursor = connection.execute(
                """
                UPDATE approval_requests
                SET status = ?,
                    decided_by = ?,
                    decided_at = ?
                WHERE approval_id = ?
                  AND status = 'pending'
                """,
                (
                    decision,
                    actor,
                    now_iso,
                    approval_id,
                ),
            )

            if cursor.rowcount != 1:
                raise ValueError(
                    "Approval request is no longer pending."
                )

            event_type = decision
            new_status = decision
            decided_by = actor
            decided_at = now_iso

        # Record the decision or expiration event.
        connection.execute(
            """
            INSERT INTO approval_events (
                event_id,
                approval_id,
                event_type,
                event_details,
                created_at,
                actor
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                approval_id,
                event_type,
                f"Approval request {new_status}.",
                now_iso,
                "system" if new_status == "expired" else actor,
            ),
        )

        approval["status"] = new_status
        approval["decided_by"] = decided_by
        approval["decided_at"] = decided_at

    return approval


def save_task(task: dict):
    """Insert a new task or update an existing task."""

    result_json = (
        json.dumps(task["result"])
        if task.get("result") is not None
        else None
    )

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                task_id,
                tool,
                status,
                created_at,
                completed_at,
                result,
                error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(task_id) DO UPDATE SET
                tool = excluded.tool,
                status = excluded.status,
                completed_at = excluded.completed_at,
                result = excluded.result,
                error = excluded.error
            """,
            (
                task["task_id"],
                task["tool"],
                task["status"],
                task["created_at"],
                task.get("completed_at"),
                result_json,
                task.get("error"),
            ),
        )


def get_task(task_id: str) -> dict | None:
    """Retrieve one task using its ID."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM tasks
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()

    if row is None:
        return None

    task = dict(row)

    if task["result"] is not None:
        task["result"] = json.loads(task["result"])

    return task


def get_all_tasks(limit: int = 20, offset: int = 0) -> list:
    """Retrieve a page of tasks, newest first."""

    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM tasks
            ORDER BY created_at DESC, task_id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()

    tasks = []

    for row in rows:
        task = dict(row)

        if task["result"] is not None:
            task["result"] = json.loads(task["result"])

        tasks.append(task)

    return tasks


def count_tasks() -> int:
    """Return the total number of stored tasks."""

    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM tasks
            """
        ).fetchone()

    return row["total"]

def get_approval_requests(
    status_filter: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list:
    """Retrieve paginated approval requests, optionally filtered by status."""

    allowed_statuses = {
        "pending",
        "approved",
        "rejected",
        "expired",
        "executed",
        "failed",
    }

    if status_filter is not None and status_filter not in allowed_statuses:
        raise ValueError("Invalid approval status filter.")

    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")

    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("Offset must be zero or greater.")

    with get_connection() as connection:

        if status_filter is None:
            rows = connection.execute(
                """
                SELECT * FROM approval_requests
                ORDER BY created_at DESC, approval_id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()

        else:
            rows = connection.execute(
                """
                SELECT * FROM approval_requests
                WHERE status = ?
                ORDER BY created_at DESC, approval_id DESC
                LIMIT ? OFFSET ?
                """,
                (status_filter, limit, offset),
            ).fetchall()

    approvals = []

    for row in rows:
        approval = dict(row)

        approval["arguments"] = json.loads(
            approval.pop("arguments_json")
        )

        approvals.append(approval)

    return approvals

if __name__ == "__main__":
    initialize_database()

    print("Database initialized successfully.")
    print(f"Database location: {DATABASE_FILE}")
