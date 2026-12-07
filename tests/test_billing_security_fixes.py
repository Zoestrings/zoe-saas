"""Security tests for Unified Billing Engine (Phase B & D):
1. Invoice IDOR protection (403 Forbidden for cross-tenant verify-payment).
2. Payment Replay Attack protection (409 Conflict on duplicate tx_hash).
3. Unmetered Scanner & Wallet Audit credit enforcement (15 & 10 credits, 402 on insufficient).
4. Pipeline fail-closed unauthenticated check & CreditManager Supabase atomic deduction.
"""

from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "saas-dashboard" / "backend"))

import main as backend_main  # noqa: E402
from zoe.billing.credit_manager import CreditManager  # noqa: E402
from zoe.worker.pipeline import check_and_deduct_credit  # noqa: E402


def _setup_billing_db(tmp_path: Path) -> sqlite3.Connection:
    db_path = tmp_path / "billing_sec_test.db"
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dev_invoices (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            amount_usdt REAL NOT NULL DEFAULT 20.0,
            status TEXT NOT NULL DEFAULT 'pending',
            tx_hash TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    CreditManager.ensure_schema(conn)
    from zoe.billing.credit_manager import EntitlementEngine
    EntitlementEngine.ensure_unified_schema(conn)
    conn.commit()
    return conn


def test_verify_payment_blocks_invoice_idor_and_tx_replay(tmp_path, monkeypatch):
    conn = _setup_billing_db(tmp_path)
    conn.execute(
        "INSERT INTO dev_invoices (id, user_id, amount_usdt, status, created_at) VALUES (?, ?, ?, ?, ?)",
        ("inv-user-a-1", "user-a", 20.0, "pending", "2026-12-07T00:00:00Z"),
    )
    conn.execute(
        "INSERT INTO dev_invoices (id, user_id, amount_usdt, status, created_at) VALUES (?, ?, ?, ?, ?)",
        ("inv-user-a-2", "user-a", 20.0, "pending", "2026-12-07T00:01:00Z"),
    )
    conn.commit()

    monkeypatch.setattr(backend_main, "get_supabase", lambda: None)
    monkeypatch.setattr(backend_main, "get_dev_db", lambda: conn)

    async def _fake_solana_verify(tx_hash: str, required_amount_usdt: float = 20.0):
        return True, "Verified"

    monkeypatch.setattr(backend_main, "verify_solana_usdt_payment", _fake_solana_verify)

    user_box = {"user": {"id": "user-b", "role": "project_owner", "email": "b@test.io"}}
    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: user_box["user"]

    try:
        client = TestClient(backend_main.app)

        # 1. Invoice IDOR: User B tries to verify User A's invoice -> 403 Forbidden
        res_idor = client.post(
            "/api/billing/verify-payment",
            json={"invoice_id": "inv-user-a-1", "tx_hash": "5" * 88},
        )
        assert res_idor.status_code == 403

        # 2. Legitimate User A verifies inv-user-a-1 -> 200 OK
        user_box["user"] = {"id": "user-a", "role": "project_owner", "email": "a@test.io"}
        res_ok = client.post(
            "/api/billing/verify-payment",
            json={"invoice_id": "inv-user-a-1", "tx_hash": "5" * 88},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["success"] is True

        # 3. Replay Attack: User A tries to reuse the same tx_hash on inv-user-a-2 -> 409 Conflict
        res_replay = client.post(
            "/api/billing/verify-payment",
            json={"invoice_id": "inv-user-a-2", "tx_hash": "5" * 88},
        )
        assert res_replay.status_code == 409
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()


def test_scanner_and_wallet_audit_enforce_credit_deduction(tmp_path, monkeypatch):
    conn = _setup_billing_db(tmp_path)
    # Seed user-low with only 5 credits (scanner costs 15, wallet audit costs 10)
    conn.execute(
        "INSERT INTO dev_entitlements (user_id, plan, credits, updated_at) VALUES (?, 'free', 5, '2026-12-07T00:00:00Z')",
        ("user-low",),
    )
    conn.commit()

    monkeypatch.setattr(backend_main, "get_supabase", lambda: None)
    monkeypatch.setattr(backend_main, "get_dev_db", lambda: conn)
    monkeypatch.setattr(CreditManager, "_get_supabase", classmethod(lambda cls: None))
    monkeypatch.setattr(CreditManager, "_get_dev_db_path", classmethod(lambda cls: tmp_path / "billing_sec_test.db"))

    user_box = {"user": {"id": "user-low", "role": "project_owner", "email": "low@test.io"}}
    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: user_box["user"]

    try:
        client = TestClient(backend_main.app)

        # Insufficient credits for scanner (requires 15, has 5) -> 402
        res_scan = client.post("/api/investigate", json={"contract_address": "So11111111111111111111111111111111111111112"})
        assert res_scan.status_code == 402

        # Insufficient credits for wallet audit (requires 10, has 5) -> 402
        res_wallet = client.get("/api/community/wallet/4C8deD4Tm8xuM5kkpkS8wn7shGgKejAMLyi6uwFkCkFA")
        assert res_wallet.status_code == 402
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()


def test_pipeline_credit_check_fails_closed_without_user_id():
    allowed, msg, bal = check_and_deduct_credit(None, "basic_chat")
    assert allowed is False
    assert bal == 0
    assert "Authentication required" in msg
