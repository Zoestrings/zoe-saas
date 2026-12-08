"""Tests for Automated Backup Script, 30-day retention, and Admin Backup API endpoints."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import sys
import zipfile

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "saas-dashboard" / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import backup as backup_script  # noqa: E402
import main as backend_main  # noqa: E402


def test_backup_script_archives_data_and_prunes_old_zips(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "operational.db").write_bytes(b"SQLiteTestData")
    (data_dir / "index.faiss").write_bytes(b"FAISSTestData")

    backups_dir = tmp_path / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    stale_zip = backups_dir / "zoe_backup_2025-01-01_00-00.zip"
    stale_zip.write_bytes(b"old")
    old_ts = (datetime.now(timezone.utc) - timedelta(days=35)).timestamp()
    os.utime(stale_zip, (old_ts, old_ts))

    monkeypatch.setattr(backup_script, "_get_supabase_client", lambda: None)
    monkeypatch.setattr(backup_script, "_get_data_dir", lambda: data_dir)

    res = backup_script.run_backup(data_dir=data_dir, retention_days=30)
    assert res["success"] is True
    assert res["status"] == "Success"
    assert res["files_archived"] == 2
    assert not stale_zip.exists()

    archive_path = backups_dir / res["archive_name"]
    assert archive_path.exists()
    with zipfile.ZipFile(archive_path, "r") as zf:
        names = set(zf.namelist())
        assert "data/operational.db" in names
        assert "data/index.faiss" in names


def test_admin_backup_endpoints_require_super_admin_and_run_backup(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "sample.db").write_bytes(b"db")
    conn = sqlite3.connect(str(data_dir / "saas_dev.db"), check_same_thread=False)

    monkeypatch.setattr(backend_main, "get_supabase", lambda: None)
    monkeypatch.setattr(backend_main, "get_dev_db", lambda: conn)
    monkeypatch.setattr(backend_main, "_backend_data_dir", lambda: data_dir)
    monkeypatch.setattr(backup_script, "_get_supabase_client", lambda: None)
    monkeypatch.setattr(backup_script, "_get_data_dir", lambda: data_dir)

    user_box = {"user": {"id": "owner-1", "role": "project_owner", "email": "owner@test.io"}}
    backend_main.app.dependency_overrides[backend_main.get_current_user] = lambda: user_box["user"]

    try:
        client = TestClient(backend_main.app)

        # Project Owner cannot trigger or view admin backups
        assert client.post("/api/admin/backup/run").status_code == 403
        assert client.get("/api/admin/backup/status").status_code == 403

        # Super Admin triggers backup and reads status
        user_box["user"] = {"id": "admin-1", "role": "super_admin", "email": "admin@zoe.ai"}
        res_run = client.post("/api/admin/backup/run")
        assert res_run.status_code == 200
        assert res_run.json()["status"] == "Success"

        res_status = client.get("/api/admin/backup/status")
        assert res_status.status_code == 200
        assert res_status.json()["status"] == "Success"
        assert res_status.json()["last_backup"] is not None
    finally:
        backend_main.app.dependency_overrides.clear()
        conn.close()
