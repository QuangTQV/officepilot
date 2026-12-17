from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from apps.core.app.services.document_conflict_alerts import (
    MAX_ATTEMPTS,
    RETRY_MINUTES,
    format_conflict_alert,
    retry_document_conflict_alerts,
)


def test_conflict_alert_contains_source_identity_without_document_contents() -> None:
    document_a = SimpleNamespace(
        title="Quy chế nghỉ phép",
        document_no="HR-01",
        version="1",
        content_text="Nội dung không được gửi trong cảnh báo",
    )
    document_b = SimpleNamespace(
        title="Quy chế nghỉ phép cập nhật",
        document_no="HR-01",
        version="2",
        content_text="Cũng không gửi nội dung này",
    )

    alert = format_conflict_alert(document_a, document_b)

    assert "HR-01" in alert
    assert "phiên bản 1" in alert
    assert "phiên bản 2" in alert
    assert document_a.content_text not in alert
    assert document_b.content_text not in alert
    assert "AI không chọn" in alert


def test_conflict_alert_retry_policy_is_bounded() -> None:
    assert MAX_ATTEMPTS == len(RETRY_MINUTES) + 1
    assert RETRY_MINUTES == (1, 5, 15, 60)


@pytest.mark.asyncio
async def test_conflict_alert_retry_query_compiles_for_postgres() -> None:
    class EmptyResult:
        def all(self):
            return []

    class CompileOnlySession:
        async def execute(self, statement):
            statement.compile(dialect=postgresql.dialect())
            return EmptyResult()

    assert await retry_document_conflict_alerts(CompileOnlySession()) == 0
