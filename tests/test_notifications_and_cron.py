"""Tests for Real-Time Notifications (/api/notifications), Daily Reports Cron, and BYOB Watcher."""

from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "saas-dashboard" / "backend"))

import main as backend_main  # noqa: E402
from zoe.agents.research_agent import schedule_daily_reports  # noqa: E402


def test_notifications_tenant_isolation_and_mark_read(tmp_path, monkeypatch):
    db_path = tmp_path / "notif_test.db"
    conn = sqlite3.connect(str(db_path), check_same_thread=False)

    monkeypatch.setattr(backend_main, "get_supabase", lambda: None)
    monkeypatch.setattr(backend_main, "get_dev_db", lambda: conn)

    backend_main.record_user_notification("user-a", "Payment verified! Added 500 Credits.", category="billing")
    backend_main.record_user_notification("user-b", "Secret user B notification", category="billing")

    user_box = {"user": {"id": "user-a", "role": "project_owner", "email": "a@test.io"}}
    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: user_box["user"]

    try:
        client = TestClient(backend_main.app)

        res = client.get("/api/notifications")
        assert res.status_code == 200
        data = res.json()
        assert data["unread_count"] == 1
        assert len(data["notifications"]) == 1
        assert "500 Credits" in data["notifications"][0]["message"]

        res_read = client.post("/api/notifications/read")
        assert res_read.status_code == 200

        res_after = client.get("/api/notifications")
        assert res_after.status_code == 200
        assert res_after.json()["unread_count"] == 0
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()


def test_cron_and_byob_watcher_wired():
    assert callable(schedule_daily_reports)
    run_all_text = (ROOT / "scripts" / "run_all_bots.py").read_text(encoding="utf-8")
    assert "async def watch_for_new_bots" in run_all_text
    assert "schedule_daily_reports" in run_all_text
    assert "status_val != \"deploying\"" in run_all_text
    assert '"status": "live"' in run_all_text
