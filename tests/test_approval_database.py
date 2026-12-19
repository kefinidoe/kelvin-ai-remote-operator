
import json

import pytest

import database.database as db

from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    """Use an isolated database for each test."""

    monkeypatch.setattr(
        db,
        "DATABASE_FILE",
        tmp_path / "test_tasks.db",
    )

    db.initialize_database()


def sample_approval():
    arguments = {"example": "value"}
    arguments_json = json.dumps(arguments)

    now = datetime.now(timezone.utc)

    return {
        "approval_id": "approval-test-001",
        "tool_name": "protected_test_tool",
        "arguments_json": arguments_json,
        "arguments_hash": db.calculate_arguments_hash(
            arguments_json
        ),
        "status": "pending",
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=15)).isoformat(),
        "requested_by": "kelvin",
    }


def test_approve_pending_request(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    result = db.decide_approval_request(
        approval["approval_id"],
        "approved",
        "kelvin",
    )

    assert result["status"] == "approved"
    assert result["decided_by"] == "kelvin"
    assert result["decided_at"] is not None

    events = db.get_approval_events(
        approval["approval_id"]
    )

    assert events[-1]["event_type"] == "approved"
    assert events[-1]["actor"] == "kelvin"


def test_reject_pending_request(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    result = db.decide_approval_request(
        approval["approval_id"],
        "rejected",
        "kelvin",
    )

    assert result["status"] == "rejected"
    assert result["decided_by"] == "kelvin"



def test_expired_request_cannot_be_approved(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    # Simulate a request that expires after it was legitimately created.
    with db.get_connection() as connection:
        connection.execute(
            """
            UPDATE approval_requests
            SET expires_at = ?
            WHERE approval_id = ?
            """,
            (
                (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                approval["approval_id"],
            ),
        )

    result = db.decide_approval_request(
        approval["approval_id"],
        "approved",
        "kelvin",
    )

    assert result["status"] == "expired"
    assert result["decided_by"] is None

    events = db.get_approval_events(approval["approval_id"])
    assert events[-1]["event_type"] == "expired"
    assert events[-1]["actor"] == "system"


def test_cannot_decide_same_request_twice(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    db.decide_approval_request(
        approval["approval_id"],
        "approved",
        "kelvin",
    )

    with pytest.raises(ValueError):
        db.decide_approval_request(
            approval["approval_id"],
            "rejected",
            "kelvin",
        )


def test_invalid_decision_is_rejected(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    with pytest.raises(ValueError):
        db.decide_approval_request(
            approval["approval_id"],
            "executed",
            "kelvin",
        )


def sample_event():
    return {
        "event_id": "event-test-001",
        "approval_id": "approval-test-001",
        "event_type": "created",
        "event_details": "Approval request created.",
        "created_at": "2026-12-18T10:00:00+00:00",
        "actor": "kelvin",
    }


def test_create_and_retrieve_approval(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    retrieved = db.get_approval_request(
        approval["approval_id"]
    )

    assert retrieved is not None
    assert retrieved["approval_id"] == approval["approval_id"]
    assert retrieved["tool_name"] == "protected_test_tool"
    assert retrieved["arguments"] == {"example": "value"}
    assert retrieved["status"] == "pending"
    assert retrieved["requested_by"] == "kelvin"


def test_retrieve_approval_events(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    events = db.get_approval_events(
        approval["approval_id"]
    )

    assert len(events) == 1
    assert events[0]["event_type"] == "created"
    assert events[0]["actor"] == "kelvin"


def test_reject_arguments_hash_mismatch(temporary_database):
    approval = sample_approval()
    event = sample_event()

    approval["arguments_hash"] = "incorrect-hash"

    with pytest.raises(ValueError):
        db.create_approval_request(approval, event)

    assert db.get_approval_request(
        approval["approval_id"]
    ) is None


def test_creation_is_atomic(temporary_database):
    approval = sample_approval()
    event = sample_event()

    # Deliberately use an event ID that already exists.
    db.create_approval_request(approval, event)

    second_approval = sample_approval()
    second_approval["approval_id"] = "approval-test-002"

    second_event = sample_event()
    second_event["approval_id"] = "approval-test-002"

    # Duplicate event ID should make the second transaction fail.
    with pytest.raises(Exception):
        db.create_approval_request(
            second_approval,
            second_event,
        )

    assert db.get_approval_request(
        "approval-test-002"
    ) is None


def test_concurrent_decisions_allow_only_one_winner(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    barrier = Barrier(2)

    def make_decision(decision):
        barrier.wait()

        try:
            result = db.decide_approval_request(
                approval["approval_id"],
                decision,
                "kelvin",
            )
            return result["status"]
        except ValueError:
            return "rejected_attempt"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(make_decision, "approved"),
            executor.submit(make_decision, "rejected"),
        ]

        results = [future.result() for future in futures]

    assert results.count("approved") + results.count("rejected") == 1
    assert results.count("rejected_attempt") == 1

    stored = db.get_approval_request(approval["approval_id"])

    assert stored["status"] in ("approved", "rejected")

    events = db.get_approval_events(approval["approval_id"])

    decision_events = [
        event for event in events
        if event["event_type"] in ("approved", "rejected")
    ]

    assert len(decision_events) == 1


def test_reject_empty_actor(temporary_database):
    approval = sample_approval()
    db.create_approval_request(approval, sample_event())

    with pytest.raises(ValueError, match="Actor identity is required"):
        db.decide_approval_request(
            approval["approval_id"],
            "approved",
            "   ",
        )



def test_reject_timezone_naive_expiration(temporary_database):
    approval = sample_approval()
    approval["expires_at"] = "2026-12-18T16:00:00"

    with pytest.raises(ValueError, match="timezone"):
        db.create_approval_request(approval, sample_event())

    assert db.get_approval_request(approval["approval_id"]) is None



def test_reject_malformed_expiration(temporary_database):
    approval = sample_approval()
    approval["expires_at"] = "not-a-valid-date"

    with pytest.raises(ValueError, match="ISO 8601"):
        db.create_approval_request(approval, sample_event())

    assert db.get_approval_request(approval["approval_id"]) is None


def test_reject_missing_approval_id(temporary_database):
    approval = sample_approval()
    approval["approval_id"] = ""

    with pytest.raises(ValueError, match="approval_id"):
        db.create_approval_request(approval, sample_event())


def test_reject_blank_tool_name(temporary_database):
    approval = sample_approval()
    approval["tool_name"] = "   "

    with pytest.raises(ValueError, match="tool_name"):
        db.create_approval_request(approval, sample_event())


def test_reject_non_pending_initial_status(temporary_database):
    approval = sample_approval()
    approval["status"] = "approved"

    with pytest.raises(ValueError, match="pending status"):
        db.create_approval_request(approval, sample_event())


def test_reject_invalid_json_arguments(temporary_database):
    approval = sample_approval()
    approval["arguments_json"] = "{invalid json"
    approval["arguments_hash"] = db.calculate_arguments_hash(
        approval["arguments_json"]
    )

    with pytest.raises(ValueError, match="valid JSON"):
        db.create_approval_request(approval, sample_event())


def test_reject_non_object_json_arguments(temporary_database):
    approval = sample_approval()
    approval["arguments_json"] = '["delete", "everything"]'
    approval["arguments_hash"] = db.calculate_arguments_hash(
        approval["arguments_json"]
    )

    with pytest.raises(ValueError, match="JSON object"):
        db.create_approval_request(approval, sample_event())


def test_reject_expiration_before_creation(temporary_database):
    approval = sample_approval()
    approval["expires_at"] = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    ).isoformat()

    with pytest.raises(ValueError, match="later than creation"):
        db.create_approval_request(approval, sample_event())


def test_reject_missing_event_id(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event.pop("event_id")

    with pytest.raises(ValueError, match="Missing event field"):
        db.create_approval_request(approval, event)


def test_reject_mismatched_event_approval_id(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["approval_id"] = "different-approval-id"

    with pytest.raises(ValueError, match="does not match"):
        db.create_approval_request(approval, event)


def test_reject_invalid_creation_event_type(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["event_type"] = "approved"

    with pytest.raises(ValueError, match="created event"):
        db.create_approval_request(approval, event)


def test_reject_event_actor_mismatch(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["actor"] = "another-user"

    with pytest.raises(ValueError, match="match the approval requester"):
        db.create_approval_request(approval, event)


def test_reject_malformed_event_timestamp(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["created_at"] = "not-a-valid-date"

    with pytest.raises(ValueError, match="valid ISO 8601"):
        db.create_approval_request(approval, event)


def test_reject_timezone_naive_event_timestamp(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["created_at"] = "2026-12-18T10:00:00"

    with pytest.raises(ValueError, match="timezone"):
        db.create_approval_request(approval, event)


def test_reject_non_string_event_details(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["event_details"] = {"unexpected": "object"}

    with pytest.raises(ValueError, match="string or None"):
        db.create_approval_request(approval, event)


def test_reject_blank_event_actor(temporary_database):
    approval = sample_approval()
    event = sample_event()
    event["actor"] = "   "

    with pytest.raises(ValueError, match="non-empty string"):
        db.create_approval_request(approval, event)


def test_retrieve_approval_requests(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    results = db.get_approval_requests()

    assert len(results) == 1
    assert results[0]["approval_id"] == approval["approval_id"]
    assert results[0]["arguments"] == {"example": "value"}


def test_retrieve_approval_requests_with_status_filter(temporary_database):
    approval = sample_approval()
    event = sample_event()

    db.create_approval_request(approval, event)

    db.decide_approval_request(
        approval["approval_id"],
        "approved",
        "kelvin",
    )

    approved = db.get_approval_requests(
        status_filter="approved"
    )

    pending = db.get_approval_requests(
        status_filter="pending"
    )

    assert len(approved) == 1
    assert approved[0]["status"] == "approved"
    assert pending == []


def test_retrieve_approval_requests_with_pagination(temporary_database):
    approval_ids = []

    for index in range(3):
        approval = sample_approval()
        event = sample_event()

        approval["approval_id"] = f"approval-test-{index}"
        event["approval_id"] = approval["approval_id"]
        event["event_id"] = f"event-test-{index}"

        db.create_approval_request(approval, event)
        approval_ids.append(approval["approval_id"])

    results = db.get_approval_requests(
        limit=1,
        offset=1,
    )

    assert len(results) == 1
    assert results[0]["approval_id"] == approval_ids[-2]


def test_reject_invalid_approval_status_filter(temporary_database):
    with pytest.raises(ValueError, match="Invalid approval status"):
        db.get_approval_requests(
            status_filter="unknown"
        )
