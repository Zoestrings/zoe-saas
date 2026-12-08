# Zoe Intelligence — Disaster Recovery Runbook

This guide documents how to restore the Zoe Intelligence platform from an automated backup (`zoe_backup_YYYY-MM-DD_HH-MM.zip`).

---

## 1. Backup Contents

Each backup archive (`zoe_backup_YYYY-MM-DD_HH-MM.zip`) stored in the private **`zoe-backups`** Supabase Storage bucket contains:
- `supabase/*.json` — JSON exports of `projects`, `entitlements`, `invoices`, `subscriptions`, `investigations`, and `research_reports`.
- `data/` — Local SQLite databases (`operational.db`, `official_knowledge.db`, `community_memory.db`, `saas_dev.db`) and FAISS vector indexes.

Backups older than **30 days** are pruned automatically.

---

## 2. Step-by-Step Recovery Procedure

### Step 1: Download the Backup Archive
1. Open the **Supabase Dashboard -> Storage -> `zoe-backups`** (private bucket).
2. Download the latest `zoe_backup_YYYY-MM-DD_HH-MM.zip` archive.

### Step 2: Restore Local Databases & FAISS Indexes (`/data`)
1. Stop the Railway `zoe-worker` and `zoe-saas` services (or SSH/mount the Railway volume).
2. Unzip the archive into a temporary directory:
   ```bash
   unzip zoe_backup_YYYY-MM-DD_HH-MM.zip -d /tmp/zoe_restore
   ```
3. Copy the restored `data/` folder back into the mounted Railway `DATA_DIR` volume:
   ```bash
   cp -r /tmp/zoe_restore/data/* /data/
   ```

### Step 3: Re-Import Supabase Tables
1. Inspect `/tmp/zoe_restore/supabase/*.json`.
2. Re-import any deleted or corrupted rows into Supabase using `upsert` via Python or the Supabase SQL/Table Editor:
   ```python
   import json, os
   from pathlib import Path
   from supabase import create_client

   sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
   for json_path in Path("/tmp/zoe_restore/supabase").glob("*.json"):
       table_name = json_path.stem
       rows = json.loads(json_path.read_text(encoding="utf-8"))
       if rows:
           sb.table(table_name).upsert(rows).execute()
   ```

### Step 4: Restart Services & Verify
1. Restart `zoe-saas`, `zoe-worker`, and `zoe-dashboard` on Railway.
2. Open **Super Admin Overview -> System Backups** and click **Run Backup Now** to verify a clean post-recovery snapshot.
