from types import SimpleNamespace
from unittest.mock import AsyncMock

from apps.agent_runtime import action_tools
from apps.core.app.services import usage_help


def headings(result):
    return [section["heading"] for section in result["sections"]]


def test_each_role_sees_only_its_guides():
    admin_question = "cách cấu hình gmail watcher và sao lưu"
    employee = usage_help.search(admin_question, set())
    assert employee["guides"] == ["Hướng dẫn nhân viên"]
    assert all(s["guide"] == "Hướng dẫn nhân viên" for s in employee["sections"])
    admin = usage_help.search(admin_question, {"system.llm.manage"})
    assert "Hướng dẫn quản trị" in admin["guides"]
    assert any(h.startswith("Gmail watcher") for h in headings(admin))
    hr = usage_help.search("tạo mã liên kết cho nhân viên", {"hr.employee.write"})
    assert headings(hr)[0] == "Cấp liên kết chat cho nhân viên"


def test_search_matches_accented_words_and_lists_topics_when_nothing_fits():
    assert headings(usage_help.search("lệnh trên discord là gì", set())) == [
        "Lệnh trên Telegram và Discord"
    ]
    assert headings(usage_help.search("sao lưu thế nào", {"rbac.manage"}))[0] == (
        "Sao lưu và khôi phục"
    )
    nothing = usage_help.search("blah xyz", set())
    assert nothing["sections"] == [] and nothing["topics"]


def test_every_guide_file_exists_and_has_sections():
    for guide in usage_help.GUIDES:
        path = usage_help.HELP_DIR / guide.file
        assert path.is_file(), guide.file
        assert usage_help.load_sections([guide])


async def test_tool_adds_current_settings(monkeypatch):
    monkeypatch.setattr(
        action_tools, "effective_permissions", AsyncMock(return_value={"docs.read": "all"})
    )
    monkeypatch.setattr(
        action_tools,
        "get_leave_chat_config",
        AsyncMock(
            return_value={"mode": "email_guide", "email_to": "hcns@congty.vn", "extra_note": ""}
        ),
    )
    result = await action_tools._get_usage_help(
        None, SimpleNamespace(id=1), {"question": "xin nghỉ phép thế nào"}
    )
    assert headings(result)[0] == "Xin nghỉ phép"
    assert result["current_settings"]["leave_email_to"] == "hcns@congty.vn"
    assert "email" in result["current_settings"]["leave_in_chat"]
    assert "Hướng dẫn quản trị" not in result["guides"]
