"""Tests for Pillar 3: AI Workflow Engine, atomic credit deduction, and failure refunds."""

from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "saas-dashboard" / "backend"))

import main as backend_main  # noqa: E402
from zoe.agents.workflow_engine import WorkflowEngine  # noqa: E402
from zoe.billing.credit_manager import CreditManager  # noqa: E402


def _setup_wf_db(tmp_path: Path, credits: int = 100) -> sqlite3.Connection:
    db_path = tmp_path / "wf_test.db"
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    CreditManager.ensure_schema(conn)
    conn.execute(
        "INSERT OR REPLACE INTO dev_entitlements (user_id, plan, credits, updated_at) VALUES (?, 'free', ?, '2026-12-08T00:00:00Z')",
        ("wf-user", credits),
    )
    conn.commit()
    return conn


def test_workflow_engine_full_token_research_and_refund_on_failure(tmp_path, monkeypatch):
    conn = _setup_wf_db(tmp_path, credits=100)
    monkeypatch.setattr(CreditManager, "_get_supabase", classmethod(lambda cls: None))
    monkeypatch.setattr(CreditManager, "_get_dev_db_path", classmethod(lambda cls: tmp_path / "wf_test.db"))

    import zoe.tools.scanner as scanner_mod
    import zoe.tools.x_intel as x_intel_mod

    async def _fake_scan(ca: str):
        return {
            "valid": True,
            "ca": ca,
            "name": "OneLove",
            "symbol": "ONELOVE",
            "risk": {"level": "LOW", "score": 15},
            "market": {"liquidity_usd": 120000.0, "price_usd": 0.042},
        }

    async def _fake_osint(q: str):
        return {"website": "https://onelove.example", "summary": "Verified founder"}

    async def _fake_x(target: str):
        return {"sentiment": "Bullish", "summary": "Strong community momentum"}

    monkeypatch.setattr(scanner_mod, "scan_solana_token", _fake_scan)
    monkeypatch.setattr(scanner_mod, "investigate_project_osint", _fake_osint)
    monkeypatch.setattr(x_intel_mod, "analyze_x_sentiment", _fake_x)

    import asyncio

    # 1. Full success: deducts 45 credits (100 -> 55)
    res = asyncio.run(
        WorkflowEngine.execute_workflow(
            workflow_name="full_token_research",
            input_data="So11111111111111111111111111111111111111112",
            project_id="proj-1",
            user_id="wf-user",
            role="project_owner",
        )
    )
    assert res["success"] is True
    assert res["credits_charged"] == 45
    assert res["credits_refunded"] == 0
    assert len(res["steps"]) == 4
    assert "OneLove" in res["report"]
    bal_after, _ = CreditManager.get_balance("wf-user")
    assert bal_after == 55

    # 2. Mid-workflow failure on step 3 refunds step 3's 10 credits
    async def _failing_x(target: str):
        raise RuntimeError("X API timeout")

    monkeypatch.setattr(x_intel_mod, "analyze_x_sentiment", _failing_x)
    res_fail = asyncio.run(
        WorkflowEngine.execute_workflow(
            workflow_name="full_token_research",
            input_data="So11111111111111111111111111111111111111112",
            project_id="proj-1",
            user_id="wf-user",
            role="project_owner",
        )
    )
    assert res_fail["success"] is False
    assert res_fail["failed_step"] == "check_x_sentiment"
    assert res_fail["credits_refunded"] == 10
    # Step 1 (15) + Step 2 (10) = 25 deducted; Step 3 (10) refunded => 55 - 25 = 30
    bal_after_fail, _ = CreditManager.get_balance("wf-user")
    assert bal_after_fail == 30
    conn.close()


def test_workflows_execute_endpoint_enforces_credits(tmp_path, monkeypatch):
    conn = _setup_wf_db(tmp_path, credits=20)
    monkeypatch.setattr(CreditManager, "_get_supabase", classmethod(lambda cls: None))
    monkeypatch.setattr(CreditManager, "_get_dev_db_path", classmethod(lambda cls: tmp_path / "wf_test.db"))

    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: {
        "id": "wf-user",
        "role": "project_owner",
        "email": "wf@test.io",
    }
    try:
        client = TestClient(backend_main.app)
        res = client.post(
            "/api/workflows/execute",
            json={
                "workflow_name": "full_token_research",
                "input_data": "So11111111111111111111111111111111111111112",
                "project_id": "proj-1",
            },
        )
        assert res.status_code == 402
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()
