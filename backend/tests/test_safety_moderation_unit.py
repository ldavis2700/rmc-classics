"""Regression coverage for reviewable, role-gated safety moderation."""
import ast
from pathlib import Path

import pytest


SERVER = Path(__file__).parents[1] / "server.py"


class FakeHTTPException(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def functions():
    tree = ast.parse(SERVER.read_text())
    return {
        node.name: ast.unparse(node)
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def load_report_normalizers():
    tree = ast.parse(SERVER.read_text())
    nodes = [
        node
        for node in tree.body
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "_SAFETY_REPORT_CONTEXTS"
                for target in node.targets
            )
        )
        or (
            isinstance(node, ast.FunctionDef)
            and node.name in {"_normalized_report_reason", "_normalized_report_context"}
        )
    ]
    module = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {"HTTPException": FakeHTTPException}
    exec(compile(module, str(SERVER), "exec"), namespace)
    return namespace["_normalized_report_reason"], namespace["_normalized_report_context"]


def test_report_inputs_are_normalized_and_restricted():
    reason, context = load_report_normalizers()
    assert reason("  repeated   harassment  ") == "repeated harassment"
    assert context(" Friends ") == "friends"
    with pytest.raises(FakeHTTPException):
        reason("   ")
    with pytest.raises(FakeHTTPException):
        context("arbitrary-client-value")


def test_report_queue_is_abuse_bounded_and_deduplicated():
    source = functions()["report_user"]
    assert "count_documents" in source
    assert "status_code=429" in source
    assert "duplicate" in source
    assert "_normalized_report_reason" in source
    assert "_normalized_report_context" in source


def test_moderation_queue_and_resolution_are_role_gated_and_audited():
    source = functions()
    assert "moderation_operator" in source["get_moderation_operator"]
    for endpoint in ("list_safety_reports", "resolve_safety_report"):
        assert "Depends(get_moderation_operator)" in source[endpoint]
    resolution = source["resolve_safety_report"]
    assert "'status': 'open'" in resolution
    assert "resolved_by_user_id" in resolution
    assert "status_code=409" in resolution


def test_default_admin_credentials_are_removed_and_legacy_seed_is_disabled():
    text = SERVER.read_text()
    assert "admin123" not in text
    startup = functions()["startup"]
    assert "os.environ.get('ADMIN_EMAIL', '')" in startup
    assert "os.environ.get('ADMIN_PASSWORD', '')" in startup
    assert "validate_startup_configuration()" in startup
    assert "must be at least 12 characters" in functions()["validate_startup_configuration"]
    assert "'disabled': True" in startup
    assert "'role': 'moderation_operator'" in startup


def test_disabled_accounts_cannot_login_or_reuse_existing_tokens():
    source = functions()
    assert "user.get('disabled')" in source["login"]
    assert "user.get('disabled')" in source["get_current_user"]


@pytest.mark.parametrize('terminal_status', [None, 'cancelled', 'completed', 'corrupt_decision'])
def test_repeated_block_does_not_flood_moderation_queue(monkeypatch, terminal_status):
    """Execute the route without importing FastAPI or connecting to Mongo."""
    import asyncio
    from datetime import datetime, timezone
    from types import ModuleType, SimpleNamespace
    from unittest.mock import AsyncMock
    import sys
    import uuid
    # This focused CI suite intentionally has no backend dependencies. Stub the
    # persistence boundary, not the route or pair-cleanup helper under test.
    # HTTP/Mongo suites exercise the real terminal-decision implementation.
    decisions_module = ModuleType('battle_outcome_decision')
    cancel = AsyncMock(return_value={'status': terminal_status})
    decisions_module.cancel_outcome = cancel
    monkeypatch.setitem(sys.modules, 'battle_outcome_decision', decisions_module)
    completion_id = str(uuid.uuid4())

    async def admissions():
        if terminal_status is not None:
            yield {'_id': completion_id}

    tree = ast.parse(SERVER.read_text())
    node = next(node for node in tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "block_user")
    node.decorator_list = []
    node.args.defaults = []
    helper = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "cancel_pair_battle_admissions")
    module = ast.Module(body=[helper, node], type_ignores=[])
    ast.fix_missing_locations(module)
    actor = {"id": "actor", "blocked_user_ids": ["target"],
             "block_audit_intents": []}
    target = {"id": "target"}

    async def find_user(query, *args, **kwargs):
        return dict(actor if query["id"] == actor["id"] else target)

    users = SimpleNamespace(find_one=AsyncMock(side_effect=find_user),
                            update_one=AsyncMock(return_value=SimpleNamespace(modified_count=0)))
    audit = AsyncMock()
    legacy_audit = AsyncMock()
    reports = SimpleNamespace(insert_one=AsyncMock(), update_one=AsyncMock())
    namespace = {
        "db": SimpleNamespace(users=users, safety_reports=reports,
                              game_tables=SimpleNamespace(update_many=AsyncMock()),
                              battle_outcome_decisions=object(),
                              battle_admissions=SimpleNamespace(update_many=AsyncMock(), find=lambda query: admissions())),
        '__package__': '',
        "uuid": uuid, "datetime": datetime, "timezone": timezone,
        "_deleted_account_ref": lambda uid: "deleted:" + uid,
        "HTTPException": FakeHTTPException, "_battle_rooms": {},
        "retain_block_audit_once": audit, "_retain_safety_report": legacy_audit,
        "logger": SimpleNamespace(warning=lambda *args: None),
    }
    exec(compile(module, str(SERVER), "exec"), namespace)

    async def run():
        for _ in range(3):
            if terminal_status == 'corrupt_decision':
                with pytest.raises(FakeHTTPException) as error:
                    await namespace["block_user"]("target", dict(actor))
                assert error.value.status_code == 503
            else:
                response = await namespace["block_user"]("target", dict(actor))
                assert response == {"ok": True, "blocked_user_id": "target", "already_blocked": True}
        if terminal_status is None:
            cancel.assert_not_awaited()
        else:
            assert cancel.await_count == 3
            cancel.assert_awaited_with(namespace['db'].battle_outcome_decisions, completion_id)
        if terminal_status == 'corrupt_decision':
            namespace['db'].battle_admissions.update_many.assert_not_awaited()
        else:
            assert namespace['db'].battle_admissions.update_many.await_count == 3
        audit.assert_not_awaited()
        legacy_audit.assert_not_awaited()
        reports.insert_one.assert_not_awaited()
        reports.update_one.assert_not_awaited()

    asyncio.run(run())

