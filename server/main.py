
import os
import secrets
from typing import Literal

from dotenv import load_dotenv
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field



from agent.core.logger import get_logger
from agent.core.task_manager import TaskManager
from agent.tools.registry import (
    TOOL_REGISTRY,
    get_available_tools,
    get_tool_catalog,
)
from database.database import (
    decide_approval_request,
    get_approval_events,
    get_approval_request,
    get_approval_requests,
    initialize_database,
)
from fastapi import Depends, FastAPI, HTTPException, Query, status


load_dotenv()

API_TOKEN = os.getenv("KELVIN_API_TOKEN")

bearer_scheme = HTTPBearer(auto_error=False)

logger = get_logger("api")


def require_api_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
):
    """Reject requests without a valid bearer token."""

    if not API_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API authentication is not configured.",
        )

    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not secrets.compare_digest(credentials.credentials, API_TOKEN)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return True


from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    logger.info("Database initialized successfully.")
    yield


app = FastAPI(
    title="Kelvin AI Remote Operator",
    description="Local API for the Kelvin AI computer operator.",
    version="0.1.0",
    lifespan=lifespan,
)

task_manager = TaskManager()



class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str
    arguments: dict[str, object] = Field(default_factory=dict)

class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]

@app.get("/")
def root(authenticated: bool = Depends(require_api_token)):
    return {
        "application": "Kelvin AI Remote Operator",
        "version": "0.1.0",
        "status": "running",
    }


@app.get("/health")
def health():
    # Public liveness check. Does not expose computer information.
    return {"status": "healthy"}


@app.get("/device")
def device(authenticated: bool = Depends(require_api_token)):
    return TOOL_REGISTRY["get_device_identity"].function()


@app.get("/system")
def system(authenticated: bool = Depends(require_api_token)):
    return TOOL_REGISTRY["get_system_information"].function()
@app.get("/tools")
def available_tools(authenticated: bool = Depends(require_api_token)):
    return {
        "count": len(TOOL_REGISTRY),
        "tools": get_tool_catalog(),
    }




@app.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(
    request: TaskRequest,
    authenticated: bool = Depends(require_api_token),
):
    if request.tool_name not in get_available_tools():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tool is not registered.",
        )

    logger.info("Received task request: %s", request.tool_name)

    return task_manager.execute(
        request.tool_name,
        request.arguments,
    )



@app.get("/tasks")
def list_tasks(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authenticated: bool = Depends(require_api_token),
):
    tasks = task_manager.get_all_tasks(
        limit=limit,
        offset=offset,
    )

    total = task_manager.count_tasks()

    return {
        "total": total,
        "returned": len(tasks),
        "limit": limit,
        "offset": offset,
        "tasks": tasks,
    }


@app.get("/approvals")
def list_approvals(
    status_filter: Literal[
        "pending",
        "approved",
        "rejected",
        "expired",
        "executed",
        "failed",
    ] | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authenticated: bool = Depends(require_api_token),
):
    approvals = get_approval_requests(
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )

    # Return only fields needed for reviewing approval requests.
    # Never expose the internal argument hash.
    public_approvals = [
        {
            "approval_id": approval["approval_id"],
            "tool_name": approval["tool_name"],
            "arguments": approval["arguments"],
            "requested_by": approval["requested_by"],
            "status": approval["status"],
            "created_at": approval["created_at"],
            "expires_at": approval["expires_at"],
            "decided_by": approval["decided_by"],
            "decided_at": approval["decided_at"],
            "execution_task_id": approval["execution_task_id"],
        }
        for approval in approvals
    ]

    return {
        "returned": len(public_approvals),
        "limit": limit,
        "offset": offset,
        "status": status_filter,
        "approvals": public_approvals,
    }

@app.get("/approvals/{approval_id}")
def get_approval_details(
    approval_id: str,
    authenticated: bool = Depends(require_api_token),
):
    approval = get_approval_request(approval_id)

    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        )

    events = get_approval_events(approval_id)

    # Return only fields needed for reviewing the request.
    # Never expose internal hashes or raw database JSON.
    public_approval = {
        "approval_id": approval["approval_id"],
        "tool_name": approval["tool_name"],
        "arguments": approval["arguments"],
        "requested_by": approval["requested_by"],
        "status": approval["status"],
        "created_at": approval["created_at"],
        "expires_at": approval["expires_at"],
        "decided_by": approval["decided_by"],
        "decided_at": approval["decided_at"],
        "execution_task_id": approval["execution_task_id"],
    }

    public_events = [
        {
            "event_id": event["event_id"],
            "event_type": event["event_type"],
            "event_details": event["event_details"],
            "created_at": event["created_at"],
            "actor": event["actor"],
        }
        for event in events
    ]

    return {
        "approval": public_approval,
        "events": public_events,
        "event_count": len(public_events),
    }

@app.post("/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    request: ApprovalDecisionRequest,
    authenticated: bool = Depends(require_api_token),
):
    """Approve or reject a pending request."""

    approval = get_approval_request(approval_id)

    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        )

    try:
        updated_approval = decide_approval_request(
            approval_id=approval_id,
            decision=request.decision,
            actor="kelvin",
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if updated_approval["status"] == "expired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval request has expired.",
        )

    return {
        "message": "Approval decision recorded successfully.",
        "approval": {
            "approval_id": updated_approval["approval_id"],
            "tool_name": updated_approval["tool_name"],
            "status": updated_approval["status"],
            "requested_by": updated_approval["requested_by"],
            "decided_by": updated_approval["decided_by"],
            "decided_at": updated_approval["decided_at"],
        },
    }