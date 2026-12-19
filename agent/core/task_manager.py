
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError

from agent.core.logger import get_logger
from agent.tools.registry import TOOL_REGISTRY
from database.database import (
    save_task,
    get_task,
    get_all_tasks,
    count_tasks,
)


logger = get_logger("task_manager")


class TaskManager:
    """Manage tasks with persistent SQLite storage."""

    def execute(
        self,
        tool_name: str,
        arguments: dict | None = None,
    ) -> dict:
        """Validate and execute a registered tool."""

        task_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()

        task = {
            "task_id": task_id,
            "tool": tool_name,
            "status": "pending",
            "created_at": created_at,
            "completed_at": None,
            "result": None,
            "error": None,
        }

        tool_definition = TOOL_REGISTRY.get(tool_name)

        supplied_arguments = (
            {} if arguments is None else arguments
        )

        # 1. Confirm that the tool exists.
        if tool_definition is None:
            task["status"] = "failed"
            task["error"] = "Tool is not registered."

        # 2. Confirm that arguments are an object.
        elif not isinstance(supplied_arguments, dict):
            task["status"] = "failed"
            task["error"] = "Tool arguments must be an object."

        # 3. Reject tools requiring approval.
        elif tool_definition.requires_approval:
            task["status"] = "failed"
            task["error"] = "This tool requires explicit approval."

        else:
            try:
                # 4. Validate arguments using the tool's schema.
                validated_arguments = (
                    tool_definition.arguments_model.model_validate(
                        supplied_arguments
                    )
                )

            except ValidationError as exc:
                task["status"] = "failed"

                has_extra_fields = any(
                    error["type"] == "extra_forbidden"
                    for error in exc.errors()
                )

                if has_extra_fields:
                    task["error"] = "Unsupported tool arguments."
                else:
                    task["error"] = "Invalid tool arguments."

                logger.warning(
                    "Task %s rejected: %s",
                    task_id,
                    task["error"],
                )

            else:
                # 5. Execute only after successful validation.
                task["status"] = "running"
                save_task(task)

                logger.info(
                    "Task %s started: %s",
                    task_id,
                    tool_name,
                )

                try:
                    result = tool_definition.function(
                        **validated_arguments.model_dump()
                    )

                    task["status"] = "completed"
                    task["result"] = result

                    logger.info(
                        "Task %s completed.",
                        task_id,
                    )

                except Exception:
                    task["status"] = "failed"
                    task["error"] = "Tool execution failed."

                    logger.exception(
                        "Task %s failed.",
                        task_id,
                    )

        # 6. Record completion time and persist final state.
        task["completed_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        save_task(task)

        return task

    def get_task(self, task_id: str) -> dict | None:
        """Retrieve a task from persistent storage."""
        return get_task(task_id)

    def get_all_tasks(
        self,
        limit: int = 20,
        offset: int = 0,
    ) -> list:
        """Retrieve a page of recorded tasks."""
        return get_all_tasks(
            limit=limit,
            offset=offset,
        )

    def count_tasks(self) -> int:
        """Return the total number of recorded tasks."""
        return count_tasks()