from backend.agent.permissions import ApprovalBroker, Decision
from backend.api.routes.approvals import (
    ApprovalResolutionRequest,
    list_pending_approvals,
    resolve_approval,
)


def test_list_pending_approvals_uses_broker_payload(monkeypatch):
    pending = [{"id": "approval-1", "tool": "execute_command"}]

    class FakeBroker:
        def list_pending(self):
            return pending

    monkeypatch.setattr(ApprovalBroker, "get_instance", lambda: FakeBroker())

    assert list_pending_approvals() == {
        "status": "ok",
        "pending": pending,
        "count": 1,
    }


def test_resolve_approval_uses_broker_contract(monkeypatch):
    calls = []

    class FakeBroker:
        def resolve(self, **kwargs):
            calls.append(kwargs)
            return True

    monkeypatch.setattr(ApprovalBroker, "get_instance", lambda: FakeBroker())

    result = resolve_approval(
        "approval-1",
        ApprovalResolutionRequest(decision="allow_once", reason="User approved"),
    )

    assert calls == [{
        "req_id": "approval-1",
        "decision": "allow_once",
        "note": "User approved",
    }]
    assert result["decision"] == Decision.ALLOW
