from agent.tools.registry import TOOL_REGISTRY, ToolDefinition
from agent.core.task_manager import TaskManager


def test_system_information_task():
    manager = TaskManager()

    task = manager.execute("get_system_information")

    assert task["status"] == "completed"
    assert task["result"] is not None
    assert "memory" in task["result"]


def test_device_identity_task():
    manager = TaskManager()

    task = manager.execute("get_device_identity")

    assert task["status"] == "completed"
    assert task["result"]["application"] == "Kelvin AI Remote Operator"


def test_unregistered_tool_is_rejected():
    manager = TaskManager()

    task = manager.execute("execute_powershell")

    assert task["status"] == "failed"
    assert task["result"] is None


def test_task_can_be_retrieved():
    manager = TaskManager()

    task = manager.execute("get_device_identity")

    retrieved = manager.get_task(task["task_id"])

    assert retrieved == task


def test_task_survives_task_manager_restart():
    first_manager = TaskManager()

    task = first_manager.execute("get_device_identity")

    # Simulate creating a fresh task manager.
    second_manager = TaskManager()

    retrieved = second_manager.get_task(task["task_id"])

    assert retrieved is not None
    assert retrieved["task_id"] == task["task_id"]
    assert retrieved["status"] == "completed"
    assert retrieved["result"]["application"] == "Kelvin AI Remote Operator"

def test_reject_non_dictionary_arguments():
    manager = TaskManager()

    invalid_inputs = [
        [],
        "",
        0,
        False,
    ]

    for invalid_input in invalid_inputs:
        task = manager.execute(
            "get_device_identity",
            invalid_input,
        )

        assert task["status"] == "failed"
        assert task["error"] == "Tool arguments must be an object."


def test_reject_unsupported_arguments():
    manager = TaskManager()

    task = manager.execute(
        "get_device_identity",
        {"unexpected": "value"},
    )

    assert task["status"] == "failed"
    assert task["error"] == "Unsupported tool arguments."


def test_accept_empty_dictionary_arguments():
    manager = TaskManager()

    task = manager.execute(
        "get_device_identity",
        {},
    )

    assert task["status"] == "completed"
    assert task["result"] is not None

def test_tool_requiring_approval_is_rejected(monkeypatch):
    manager = TaskManager()

    execution_log = []

    def protected_tool():
        execution_log.append("executed")
        return {"success": True}

    monkeypatch.setitem(
        TOOL_REGISTRY,
        "protected_test_tool",
        ToolDefinition(
            function=protected_tool,
            description="Test tool that requires explicit approval.",
            requires_approval=True,
        ),
    )

    task = manager.execute("protected_test_tool", {})

    assert task["status"] == "failed"
    assert task["error"] == "This tool requires explicit approval."
    assert execution_log == []