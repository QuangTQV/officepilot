from scripts.evaluate_qwen_user_journeys import CASES


def test_qwen_eval_cases_are_unique_and_have_expected_user_visible_criteria() -> None:
    assert len(CASES) >= 6
    assert len({case.case_id for case in CASES}) == len(CASES)
    assert all(case.user_message.strip() for case in CASES)
    assert all(
        case.expected_tools or case.forbidden_tools or case.required_groups for case in CASES
    )


def test_qwen_eval_only_offers_synthetic_read_tools() -> None:
    available_tools = {"get_leave_balance", "list_leave_requests", "search_knowledge"}
    write_tools = {"create_leave_request", "approve_leave_request", "update_leave_request"}

    assert available_tools.isdisjoint(write_tools)
    assert all(case.expected_tools <= available_tools for case in CASES)
