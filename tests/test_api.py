
import os

from fastapi.testclient import TestClient

from server.main import app


client = TestClient(app)

TOKEN = os.getenv("KELVIN_API_TOKEN")

assert TOKEN, "KELVIN_API_TOKEN must be configured in .env"

AUTH_HEADERS = {
    "Authorization": f"Bearer {TOKEN}"
}


def test_root_endpoint():
    response = client.get("/", headers=AUTH_HEADERS)

    assert response.status_code == 200
    assert response.json()["application"] == "Kelvin AI Remote Operator"


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_device_endpoint():
    response = client.get("/device", headers=AUTH_HEADERS)

    assert response.status_code == 200
    assert response.json()["operating_system"] == "Windows"


def test_system_endpoint():
    response = client.get("/system", headers=AUTH_HEADERS)

    assert response.status_code == 200
    assert "memory" in response.json()


def test_tools_endpoint():
    response = client.get("/tools", headers=AUTH_HEADERS)

    assert response.status_code == 200

    data = response.json()

    assert data["count"] == 2
    assert len(data["tools"]) == 2

    device_tool = next(
        tool for tool in data["tools"]
        if tool["name"] == "get_device_identity"
    )

    assert device_tool["description"]
    assert device_tool["risk_level"] == "low"
    assert device_tool["requires_approval"] is False
    assert device_tool["arguments_schema"]["type"] == "object"

def test_create_task():
    response = client.post(
        "/tasks",
        json={"tool_name": "get_device_identity"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 201
    assert response.json()["status"] == "completed"


def test_reject_unauthorized_tool():
    response = client.post(
        "/tasks",
        json={"tool_name": "execute_powershell"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_reject_extra_command_fields():
    response = client.post(
        "/tasks",
        json={
            "tool_name": "get_device_identity",
            "command": "some arbitrary command",
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_missing_task():
    response = client.get(
        "/tasks/nonexistent-task",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404


def test_device_rejects_missing_token():
    response = client.get("/device")

    assert response.status_code == 401


def test_device_rejects_wrong_token():
    response = client.get(
        "/device",
        headers={"Authorization": "Bearer incorrect-token"},
    )

    assert response.status_code == 401


def test_tasks_reject_missing_token():
    response = client.post(
        "/tasks",
        json={"tool_name": "get_device_identity"},
    )

    assert response.status_code == 401



def test_list_tasks():
    created = client.post(
        "/tasks",
        json={"tool_name": "get_device_identity"},
        headers=AUTH_HEADERS,
    )
    assert created.status_code == 201

    task_id = created.json()["task_id"]

    response = client.get("/tasks", headers=AUTH_HEADERS)

    assert response.status_code == 200
    assert response.json()["total"] >= 1
    assert response.json()["returned"] >= 1

    task_ids = [
        task["task_id"]
        for task in response.json()["tasks"]
    ]

    assert task_id in task_ids


def test_approvals_reject_missing_token():
    response = client.get("/approvals")

    assert response.status_code == 401


def test_list_approvals(monkeypatch):
    sample_approval = {
        "approval_id": "approval-api-test-001",
        "tool_name": "protected_test_tool",
        "arguments": {"message": "test"},
        "requested_by": "kelvin",
        "status": "pending",
        "created_at": "2026-12-18T10:00:00+00:00",
        "expires_at": "2026-12-18T10:15:00+00:00",
        "decided_by": None,
        "decided_at": None,
        "execution_task_id": None,
        "arguments_hash": "internal-hash-value",
    }

    monkeypatch.setattr(
        "server.main.get_approval_requests",
        lambda **kwargs: [sample_approval],
    )

    response = client.get(
        "/approvals",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["returned"] == 1
    assert data["approvals"][0]["approval_id"] == "approval-api-test-001"
    assert data["approvals"][0]["arguments"] == {"message": "test"}

    # Internal database hash must never be exposed.
    assert "arguments_hash" not in data["approvals"][0]


def test_list_approvals_passes_filters_and_pagination(monkeypatch):
    captured = {}

    def fake_get_approval_requests(**kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(
        "server.main.get_approval_requests",
        fake_get_approval_requests,
    )

    response = client.get(
        "/approvals?status=pending&limit=5&offset=10",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["returned"] == 0

    assert captured == {
        "status_filter": "pending",
        "limit": 5,
        "offset": 10,
    }


def test_list_approvals_rejects_invalid_status():
    response = client.get(
        "/approvals?status=unknown",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422

def test_get_approval_details(monkeypatch):
    sample_approval = {
        "approval_id": "approval-detail-test-001",
        "tool_name": "protected_test_tool",
        "arguments": {"message": "test"},
        "requested_by": "kelvin",
        "status": "pending",
        "created_at": "2026-12-18T10:00:00+00:00",
        "expires_at": "2026-12-18T10:15:00+00:00",
        "decided_by": None,
        "decided_at": None,
        "execution_task_id": None,
        "arguments_hash": "internal-hash-value",
    }

    sample_events = [
        {
            "event_id": "event-detail-test-001",
            "approval_id": "approval-detail-test-001",
            "event_type": "created",
            "event_details": "Approval request created.",
            "created_at": "2026-12-18T10:00:00+00:00",
            "actor": "kelvin",
        }
    ]

    monkeypatch.setattr(
        "server.main.get_approval_request",
        lambda approval_id: sample_approval,
    )
    monkeypatch.setattr(
        "server.main.get_approval_events",
        lambda approval_id: sample_events,
    )

    response = client.get(
        "/approvals/approval-detail-test-001",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["approval"]["approval_id"] == "approval-detail-test-001"
    assert data["approval"]["arguments"] == {"message": "test"}
    assert data["event_count"] == 1
    assert data["events"][0]["event_type"] == "created"
    assert data["events"][0]["actor"] == "kelvin"

    assert "arguments_hash" not in data["approval"]
    assert "approval_id" not in data["events"][0]


def test_get_approval_details_not_found(monkeypatch):
    monkeypatch.setattr(
        "server.main.get_approval_request",
        lambda approval_id: None,
    )

    response = client.get(
        "/approvals/nonexistent-approval",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Approval request not found."


def test_get_approval_details_rejects_missing_token():
    response = client.get("/approvals/approval-detail-test-001")

    assert response.status_code == 401


def test_get_approval_details_with_no_events(monkeypatch):
    sample_approval = {
        "approval_id": "approval-no-events-001",
        "tool_name": "protected_test_tool",
        "arguments": {},
        "requested_by": "kelvin",
        "status": "pending",
        "created_at": "2026-12-18T10:00:00+00:00",
        "expires_at": "2026-12-18T10:15:00+00:00",
        "decided_by": None,
        "decided_at": None,
        "execution_task_id": None,
    }

    monkeypatch.setattr(
        "server.main.get_approval_request",
        lambda approval_id: sample_approval,
    )
    monkeypatch.setattr(
        "server.main.get_approval_events",
        lambda approval_id: [],
    )

    response = client.get(
        "/approvals/approval-no-events-001",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["event_count"] == 0
    assert response.json()["events"] == []


# Approval decision API tests

import json
from datetime import datetime, timezone, timedelta
from uuid import uuid4

import database.database as db


def create_api_test_approval():
    now = datetime.now(timezone.utc)
    approval_id = f"approval-{uuid4()}"

    arguments_json = json.dumps({"message": "safe test"})

    approval = {
        "approval_id": approval_id,
        "tool_name": "protected_test_tool",
        "arguments_json": arguments_json,
        "arguments_hash": db.calculate_arguments_hash(arguments_json),
        "status": "pending",
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=15)).isoformat(),
        "requested_by": "kelvin",
    }

    event = {
        "event_id": f"event-{uuid4()}",
        "approval_id": approval_id,
        "event_type": "created",
        "event_details": "Approval request created.",
        "created_at": now.isoformat(),
        "actor": "kelvin",
    }

    db.create_approval_request(approval, event)
    return approval_id


def test_approval_decision_endpoint_approves_request():
    approval_id = create_api_test_approval()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "approved"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["approval"]["status"] == "approved"
    assert response.json()["approval"]["decided_by"] == "kelvin"

    events = db.get_approval_events(approval_id)
    assert events[-1]["event_type"] == "approved"


def test_approval_decision_endpoint_rejects_request():
    approval_id = create_api_test_approval()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "rejected"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["approval"]["status"] == "rejected"


def test_approval_decision_rejects_missing_token():
    approval_id = create_api_test_approval()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "approved"},
    )

    assert response.status_code == 401


def test_approval_decision_rejects_unknown_request():
    response = client.post(
        "/approvals/unknown-approval/decision",
        json={"decision": "approved"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404


def test_approval_decision_rejects_duplicate_decision():
    approval_id = create_api_test_approval()

    first = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "approved"},
        headers=AUTH_HEADERS,
    )

    second = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "rejected"},
        headers=AUTH_HEADERS,
    )

    assert first.status_code == 200
    assert second.status_code == 409


def test_approval_decision_rejects_invalid_body():
    approval_id = create_api_test_approval()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "execute"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_approval_decision_does_not_accept_caller_identity():
    approval_id = create_api_test_approval()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "approved", "actor": "attacker"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_approval_decision_marks_expired_request():
    approval_id = create_api_test_approval()

    expired_at = (
        datetime.now(timezone.utc) - timedelta(minutes=1)
    ).isoformat()

    with db.get_connection() as connection:
        connection.execute(
            """
            UPDATE approval_requests
            SET expires_at = ?
            WHERE approval_id = ?
            """,
            (expired_at, approval_id),
        )

    response = client.post(
        f"/approvals/{approval_id}/decision",
        json={"decision": "approved"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409
    assert db.get_approval_request(approval_id)["status"] == "expired"
