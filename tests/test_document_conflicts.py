import pytest
from pydantic import ValidationError

from apps.core.app.api.documents import DocumentConflictDecisionRequest
from apps.core.app.services.document_conflicts import ConflictAnalysis, supported_differences


def test_apply_both_requires_a_scope_note() -> None:
    with pytest.raises(ValidationError):
        DocumentConflictDecisionRequest(choice="apply_both")


def test_apply_both_accepts_a_bounded_scope_note() -> None:
    request = DocumentConflictDecisionRequest(
        choice="apply_both", note="Áp dụng cho khối văn phòng"
    )
    assert request.choice == "apply_both"
    assert request.note == "Áp dụng cho khối văn phòng"


def test_conflict_analysis_only_keeps_verifiable_nontrivial_evidence() -> None:
    analysis = ConflictAnalysis.model_validate(
        {
            "differences": [
                {
                    "topic": "Thời hạn",
                    "claim_a": "30 ngày",
                    "claim_b": "15 ngày",
                    "relation": "contradiction",
                    "severity": "high",
                    "evidence_a": "thời hạn là 30 ngày",
                    "evidence_b": "thời hạn là 15 ngày",
                    "citation_a": "A, mục 1",
                    "citation_b": "B, mục 2",
                },
                {
                    "topic": "Bịa",
                    "claim_a": "x",
                    "claim_b": "y",
                    "relation": "contradiction",
                    "severity": "high",
                    "evidence_a": "not in source A",
                    "evidence_b": "not in source B",
                    "citation_a": "A",
                    "citation_b": "B",
                },
                {
                    "topic": "Compatible",
                    "claim_a": "x",
                    "claim_b": "x",
                    "relation": "compatible",
                    "severity": "high",
                    "evidence_a": "shared text in A",
                    "evidence_b": "shared text in B",
                    "citation_a": "A",
                    "citation_b": "B",
                },
            ]
        }
    )
    retained = supported_differences(
        analysis,
        "Điều khoản: thời hạn là 30 ngày.",
        "Điều khoản: thời hạn là 15 ngày. shared text in B",
    )
    assert len(retained) == 1
    assert retained[0]["topic"] == "Thời hạn"
