
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Any

from pydantic import BaseModel, ConfigDict

from agent.core.identity import get_device_identity
from agent.tools.system_info import get_system_information


class NoArguments(BaseModel):
    """Schema for tools that accept no arguments."""

    model_config = ConfigDict(extra="forbid", strict=True)


class RiskLevel(str, Enum):
    """Risk classifications for registered tools."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class ToolDefinition:
    """Describe a tool, its arguments, and its security requirements."""

    function: Callable[..., Any]
    description: str
    arguments_model: type[BaseModel] = NoArguments
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False

    def __post_init__(self):
        """Enforce approval requirements for dangerous tools."""

        if self.risk_level in (
            RiskLevel.HIGH,
            RiskLevel.CRITICAL,
        ) and not self.requires_approval:
            raise ValueError(
                "HIGH and CRITICAL risk tools must require approval."
            )


# Only explicitly registered tools can be executed.
TOOL_REGISTRY = {
    "get_device_identity": ToolDefinition(
        function=get_device_identity,
        description="Retrieve basic information about this computer.",
        risk_level=RiskLevel.LOW,
    ),

    "get_system_information": ToolDefinition(
        function=get_system_information,
        description="Retrieve computer health information, including CPU, memory, disk, and battery status.",
        risk_level=RiskLevel.LOW,
    ),
}


def get_available_tools() -> list:
    """Return the names of registered tools."""

    return list(TOOL_REGISTRY.keys())


def get_tool_catalog() -> list:
    """Return structured descriptions of registered tools."""

    return [
        {
            "name": name,
            "description": definition.description,
            "risk_level": definition.risk_level.value,
            "requires_approval": definition.requires_approval,
            "arguments_schema": definition.arguments_model.model_json_schema(),
        }
        for name, definition in TOOL_REGISTRY.items()
    ]
