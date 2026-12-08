"""Tests for Project Identity & Branding API and Scanner Official Links injection."""

from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "saas-dashboard" / "backend"))

import main as backend_main  # noqa: E402
from zoe.tools.scanner import format_scan_report  # noqa: E402


def _setup_branding_db(tmp_path: Path) -> sqlite3.Connection:
    db_path = tmp_path / "branding_test.db"
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dev_projects (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            name TEXT NOT NULL,
            telegram_bot_token TEXT NOT NULL,
            telegram_group_id TEXT,
            token_address TEXT,
            custom_instructions TEXT,
            status TEXT DEFAULT 'live',
            status_error TEXT,
            api_key TEXT,
            created_at TEXT NOT NULL,
            logo_url TEXT,
            website_url TEXT,
            twitter_url TEXT,
            telegram_url TEXT,
            verified_badge INTEGER DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        INSERT INTO dev_projects (id, owner_id, name, telegram_bot_token, token_address, created_at)
        VALUES ('proj-brand', 'owner-1', 'OneLove', 'tok', 'So11111111111111111111111111111111111111112', '2026-12-08T00:00:00Z')
        """
    )
    conn.commit()
    return conn


def test_branding_upload_and_tenant_isolation(tmp_path, monkeypatch):
    conn = _setup_branding_db(tmp_path)
    monkeypatch.setattr(backend_main, "get_supabase", lambda: None)
    monkeypatch.setattr(backend_main, "get_dev_db", lambda: conn)
    monkeypatch.setattr(backend_main, "_backend_data_dir", lambda: tmp_path)

    user_box = {"user": {"id": "owner-2", "role": "project_owner", "email": "other@test.io"}}
    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: user_box["user"]

    try:
        client = TestClient(backend_main.app)

        # Cross-tenant owner-2 cannot update owner-1's project branding
        res_403 = client.post(
            "/api/projects/proj-brand/branding",
            data={"website_url": "https://evil.io"},
        )
        assert res_403.status_code == 403

        # Legitimate owner-1 uploads PNG + official links
        user_box["user"] = {"id": "owner-1", "role": "project_owner", "email": "owner@test.io"}
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        res_ok = client.post(
            "/api/projects/proj-brand/branding",
            data={
                "website_url": "https://onelove.io",
                "twitter_url": "https://x.com/onelove",
                "telegram_url": "https://t.me/onelove",
            },
            files={"logo": ("logo.png", png_bytes, "image/png")},
        )
        assert res_ok.status_code == 200
        body = res_ok.json()
        assert body["logo_url"].startswith("/api/uploads/logos/proj-brand_")
        assert body["website_url"] == "https://onelove.io"
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()


def test_scanner_includes_official_links_for_own_token(monkeypatch):
    import zoe.tools.scanner as scanner_mod

    monkeypatch.setattr(
        scanner_mod,
        "_fetch_project_branding",
        lambda pid: {
            "token_address": "So11111111111111111111111111111111111111112",
            "website_url": "https://onelove.io",
            "twitter_url": "https://x.com/onelove",
            "telegram_url": "https://t.me/onelove",
        },
    )

    base_report = {
        "valid": True,
        "ca": "So11111111111111111111111111111111111111112",
        "ca_short": "So11...1112",
        "name": "OneLove",
        "symbol": "ONELOVE",
        "market": {"found": True, "price_usd": 0.05, "market_cap": 1000000, "liquidity_usd": 100000},
        "security": {"success": True, "mint_revoked": True, "freeze_revoked": True},
        "risk": {"level": "LOW", "reasons": []},
    }
    text = format_scan_report(base_report, project_id="proj-brand")
    assert "Official Links:" in text
    assert "Website: https://onelove.io" in text
    assert "Twitter: https://x.com/onelove" in text
    assert "Telegram: https://t.me/onelove" in text

    other_report = {**base_report, "ca": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"}
    other_text = format_scan_report(other_report, project_id="proj-brand")
    assert "Official Links:" not in other_text
