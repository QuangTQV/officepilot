from scripts.evaluate_qwen_user_journeys import CASES


def test_qwen_eval_cases_are_unique_and_have_expected_user_visible_criteria() -> None:
    assert len(CASES) >= 6
    assert len({case.case_id for case in CASES}) == len(CASES)
    assert all(case.user_message.strip() for case in CASES)
    assert all(
        case.expected_tools or case.forbidden_tools or case.required_groups for case in CASES
    )


def test_qwen_eval_only_offers_read_and_draft_tools_with_synthetic_results() -> None:
    # Draft tools only prepare something that waits for the sender's confirmation.
    draft_tools = {"submit_leave_request", "request_hr_handoff", "report_attendance_exception"}
    available_tools = {
        "get_leave_balance",
        "list_leave_requests",
        "search_knowledge",
        *draft_tools,
    }
    write_tools = {"create_leave_request", "approve_leave_request", "update_leave_request"}

    assert available_tools.isdisjoint(write_tools)
    assert all(case.expected_tools <= available_tools for case in CASES)
    for case in CASES:
        for tool in draft_tools & case.expected_tools:
            assert case.tool_results and tool in case.tool_results


def test_qwen_eval_forbids_drafting_leave_when_dates_are_unclear() -> None:
    unclear = {"QWEN-UJ-03-ambiguous-relative-date"}
    assert unclear <= {case.case_id for case in CASES}
    for case in CASES:
        if case.case_id in unclear:
            assert "submit_leave_request" in case.forbidden_tools


def test_qwen_eval_pins_the_dates_the_system_resolves() -> None:
    # Relative dates the code resolves may be drafted, but only with the resolved dates.
    by_id = {case.case_id: case for case in CASES}
    assert by_id["QWEN-UJ-11-relative-date-resolved-by-system"].expected_args
    assert by_id["QWEN-UJ-06-two-periods-resolved-by-system"].allowed_calls
