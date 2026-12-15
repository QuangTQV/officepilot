import pytest
from pydantic import ValidationError

from apps.core.app.api.tool_config import WorkflowDefinitionInput, WorkflowRegistryUpdate
from apps.core.app.services.workflow_registry import load_workflow_guidance


def _workflow(**overrides):
    value = {
        "code": "leave_balance_lookup",
        "name": "Tra cứu phép năm",
        "purpose": "Trả số dư phép năm theo nhân viên và năm được hỏi.",
        "instructions": "Tra cứu số dư phép năm; hỏi lại nếu chưa rõ nhân viên hoặc năm.",
        "examples": ["Năm nay tôi còn bao nhiêu phép?"],
        "required_inputs": ["employee_code", "year"],
        "steps": ["get_leave_balance"],
        "business_rules": ["Chỉ dùng đơn nghỉ đã được HR ghi nhận."],
        "expected_output": "Số được hưởng, đã dùng và còn lại.",
        "enabled": True,
    }
    return {**value, **overrides}


def test_workflow_only_accepts_registered_read_tools() -> None:
    definition = WorkflowDefinitionInput.model_validate(_workflow())
    assert definition.steps == ["get_leave_balance"]

    with pytest.raises(ValidationError, match="tool tra cứu"):
        WorkflowDefinitionInput.model_validate(_workflow(steps=["browser_operate"]))


def test_registry_rejects_duplicate_workflow_codes() -> None:
    with pytest.raises(ValidationError, match="không được trùng"):
        WorkflowRegistryUpdate(workflows=[_workflow(), _workflow(name="Bản sao")])


@pytest.mark.asyncio
async def test_agent_workflow_guidance_contains_enabled_definitions_only() -> None:
    class Setting:
        value = {
            "workflows": [
                {**_workflow(), "version": 2},
                {**_workflow(code="disabled_flow", enabled=False), "version": 1},
            ]
        }

    class Session:
        async def get(self, _model, _key):
            return Setting()

    guidance = await load_workflow_guidance(Session())

    assert "Tra cứu phép năm" in guidance
    assert "hỏi lại nếu chưa rõ" in guidance
    assert "get_leave_balance" in guidance
    assert "disabled_flow" not in guidance
    assert "hỏi lại" in guidance
