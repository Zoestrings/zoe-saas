"""Automated Backup & Retention Script for Zoe Intelligence.

Exports critical Supabase tables to JSON, archives the local data/ directory
(SQLite databases & FAISS indexes), uploads the timestamped zip to private
Supabase Storage bucket `zoe-backups`, prunes backups older than 30 days,
and logs the result to `system_logs`.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any, Dict, List, Optional
import uuid
import zipfile

CRITICAL_TABLES = (
    "projects",
    "entitlements",
    "invoices",
    "subscriptions",
    "investigations",
    "research_reports",
)
BACKUP_BUCKET = "zoe-backups"
RETENTION_DAYS = 30


def _get_supabase_client():
    url = os.getenv("SUPABASE_URL", "").strip()
    key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or "").strip()
    if not url or not key:
        return None
    try:
        from supabase import create_client
        return create_client(url, key)
    except Exception:
        return None


def _get_data_dir() -> Path:
    env_dir = os.getenv("DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent.parent / "data"


def _log_system_event(status_str: str, message: str, metadata: Dict[str, Any]) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    log_id = str(uuid.uuid4())
    sb = _get_supabase_client()
    if sb:
        try:
            sb.table("system_logs").insert({
                "id": log_id,
                "event_type": "system_backup",
                "status": status_str,
                "message": message,
                "metadata_json": metadata,
                "created_at": now_iso,
            }).execute()
        except Exception:
            pass

    try:
        db_path = _get_data_dir() / "saas_dev.db"
        if not db_path.parent.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dev_system_logs (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                metadata_json TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO dev_system_logs (id, event_type, status, message, metadata_json, created_at) VALUES (?, 'system_backup', ?, ?, ?, ?)",
            (log_id, status_str, message, json.dumps(metadata), now_iso),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def run_backup(
    data_dir: Optional[Path] = None,
    retention_days: int = RETENTION_DAYS,
) -> Dict[str, Any]:
    """Execute a full backup of Supabase tables + data/ directory and prune old backups."""
    target_data_dir = data_dir or _get_data_dir()
    now_utc = datetime.now(timezone.utc)
    stamp = now_utc.strftime("%Y-%m-%d_%H-%M")
    archive_name = f"zoe_backup_{stamp}.zip"

    sb = _get_supabase_client()
    exported_tables: Dict[str, int] = {}
    files_archived = 0
    uploaded_remote = False

    try:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_dir = Path(tmp_str)
            supa_dir = tmp_dir / "supabase"
            supa_dir.mkdir(parents=True, exist_ok=True)

            # 1. Export critical Supabase tables
            if sb:
                for tbl in CRITICAL_TABLES:
                    try:
                        res = sb.table(tbl).select("*").execute()
                        rows = res.data or []
                        (supa_dir / f"{tbl}.json").write_text(
                            json.dumps(rows, indent=2, default=str),
                            encoding="utf-8",
                        )
                        exported_tables[tbl] = len(rows)
                    except Exception:
                        exported_tables[tbl] = 0

            # 2. Zip data/ directory + exported Supabase JSON
            local_backup_dir = target_data_dir.parent / "backups"
            local_backup_dir.mkdir(parents=True, exist_ok=True)
            archive_path = local_backup_dir / archive_name

            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for json_file in supa_dir.glob("*.json"):
                    zf.write(json_file, arcname=f"supabase/{json_file.name}")
                    files_archived += 1

                if target_data_dir.exists():
                    for item in target_data_dir.rglob("*"):
                        if item.is_file():
                            rel = item.relative_to(target_data_dir)
                            zf.write(item, arcname=f"data/{rel.as_posix()}")
                            files_archived += 1

            archive_bytes = archive_path.read_bytes()

            # 3. Upload to private Supabase Storage bucket `zoe-backups`
            if sb:
                try:
                    bucket = sb.storage.from_(BACKUP_BUCKET)
                    bucket.upload(
                        path=archive_name,
                        file=archive_bytes,
                        file_options={"content-type": "application/zip", "upsert": "true"},
                    )
                    uploaded_remote = True

                    # 4. Prune remote backups older than retention_days
                    cutoff = now_utc - timedelta(days=retention_days)
                    listed = bucket.list() or []
                    to_delete: List[str] = []
                    for obj in listed:
                        name = obj.get("name") if isinstance(obj, dict) else getattr(obj, "name", "")
                        created_raw = obj.get("created_at") if isinstance(obj, dict) else getattr(obj, "created_at", None)
                        if not name or not created_raw:
                            continue
                        try:
                            created_dt = datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
                            if created_dt < cutoff:
                                to_delete.append(name)
                        except Exception:
                            continue
                    if to_delete:
                        bucket.remove(to_delete)
                except Exception as exc:
                    print(f"[WARNING] Remote Supabase backup upload/prune warning: {exc}")

            # Prune local fallback backups older than retention_days
            cutoff_ts = (now_utc - timedelta(days=retention_days)).timestamp()
            for old_zip in local_backup_dir.glob("zoe_backup_*.zip"):
                if old_zip.stat().st_mtime < cutoff_ts:
                    old_zip.unlink(missing_ok=True)

            result = {
                "success": True,
                "status": "Success",
                "archive_name": archive_name,
                "files_archived": files_archived,
                "exported_tables": exported_tables,
                "uploaded_remote": uploaded_remote,
                "size_bytes": len(archive_bytes),
                "timestamp": now_utc.isoformat(),
            }
            _log_system_event(
                "Success",
                f"Backup {archive_name} completed ({files_archived} files, {len(archive_bytes)} bytes).",
                result,
            )
            return result
    except Exception as exc:
        err_result = {
            "success": False,
            "status": "Failed",
            "archive_name": archive_name,
            "error": str(exc),
            "timestamp": now_utc.isoformat(),
        }
        _log_system_event("Failed", f"Backup failed: {exc}", err_result)
        return err_result


if __name__ == "__main__":
    out = run_backup()
    print(json.dumps(out, indent=2))
    if not out.get("success"):
        raise SystemExit(1)
