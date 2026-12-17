from apps.core.app.rbac.authorize import resolve_effective_permissions


def test_role_grants_pass_through_sorted():
    assert resolve_effective_permissions({"b.read": "all", "a.read": "self"}, []) == {
        "a.read": "self",
        "b.read": "all",
    }


def test_grant_override_adds_or_rescopes_and_deny_removes():
    result = resolve_effective_permissions(
        {"hr.contract.read": "department", "contract.create": "all"},
        [
            ("hr.contract.read", "grant", "all"),
            ("contract.create", "deny", "all"),
            ("sheets.import", "grant", "all"),
        ],
    )
    assert result == {"hr.contract.read": "all", "sheets.import": "all"}
