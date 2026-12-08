"""Multi-Tenant Bot Orchestrator running multiple independent Telegram bots from a single Python process."""

import argparse
import asyncio
from contextlib import AsyncExitStack
import json
from pathlib import Path
import signal
import sqlite3
import sys
from typing import Any, Dict, List, Optional

from zoe.db.connections import (
    ensure_databases_initialized,
    open_community_memory_db,
    open_official_knowledge_db,
    open_operational_db,
)
from zoe.inbox.inbox_service import ensure_project_registered, init_polling_state
from zoe.knowledge.model import prewarm_model
from zoe.llm.factory import get_llm_client
from zoe.outbox.service import drain_outbox
from zoe.settings import load_project_config, load_project_secrets, validate_config
from zoe.telegram.adapter import PTBTelegramAdapter
from zoe.telegram.polling_loop import PollingLoop
from zoe.utils.logging import get_logger, set_current_project
from zoe.worker.claim import claim_next_inbox_row
from zoe.worker.pipeline import process_message

logger = get_logger("zoe.orchestrator")


class BotInstance:
    """Encapsulates runtime state for a single tenant bot."""

    def __init__(
        self,
        project_id: str,
        config: Dict[str, Any],
        secrets: Dict[str, Any],
        db_conns: Dict[str, sqlite3.Connection],
        adapter: Any,
        llm_client: Any,
        model: Any,
    ) -> None:
        self.project_id = project_id
        self.config = config
        self.secrets = secrets
        self.db_conns = db_conns
        self.adapter = adapter
        self.llm_client = llm_client
        self.model = model
        self.group_id = str(config.get("telegram", {}).get("group_id", ""))
        self.hmac_key = str(secrets.get("hmac_key", "default_hmac_key_32_characters_minimum"))
        self.poll_interval = float(config.get("telegram", {}).get("poll_interval_seconds", 0.1))
        self.platform = str(config.get("platform", "telegram")).lower()

        if self.platform == "telegram":
            self.polling_loop = PollingLoop(
                project_id=self.project_id,
                adapter=self.adapter,
                db_conn=self.db_conns["operational"],
                configured_group_id=self.group_id,
                hmac_key=self.hmac_key,
                poll_timeout=2,
                allow_gap_recovery=True,
            )
            self.polling_loop.init_state()
        else:
            self.polling_loop = None

    async def step(self) -> int:
        """Run one polling, processing, and delivery cycle for this bot."""
        conn_op = self.db_conns["operational"]

        # 1. Poll updates
        if self.platform == "telegram" and self.polling_loop:
            persist_res = await self.polling_loop.step()
            if persist_res.inserted_count > 0:
                logger.info("Received %d new update(s) from Telegram.", persist_res.inserted_count)
        elif self.platform in ("discord", "twitter") and hasattr(self.adapter, "get_next_message"):
            from zoe.inbox.inbox_service import persist_batch
            while True:
                msg = await self.adapter.get_next_message(timeout=0.01)
                if not msg:
                    break
                pres = persist_batch(conn_op, self.project_id, [msg], msg.telegram_update_id)
                if pres.inserted_count > 0:
                    logger.info("Received %d new update(s) from %s.", pres.inserted_count, self.platform.capitalize())

        # 2. Process pending inbox items
        processed_count = 0
        while True:
            claim = claim_next_inbox_row(
                conn_op,
                project_id=self.project_id,
                worker_id=f"orch_{self.project_id}",
                lease_duration_seconds=60,
            )
            if not claim:
                break

            text_preview = claim.get("text", "")[:40]
            logger.info("Processing inbox msg %d: '%s'...", claim["id"], text_preview)

            try:
                res = await asyncio.to_thread(
                    process_message,
                    inbox_row=claim,
                    db_conns=None,
                    llm_client=self.llm_client,
                    model=self.model,
                    simulated=False,
                    adapter=self.adapter,
                )
                processed_count += 1
                logger.info(
                    "Inbox msg %d processed: decision=%s, reason=%s, responded=%s",
                    claim["id"],
                    res.decision.decision,
                    res.decision.reason,
                    res.responded,
                )
            except Exception as proc_exc:
                logger.error("Unhandled error processing inbox msg %d: %s", claim["id"], proc_exc, exc_info=True)
                from zoe.inbox.lifecycle import transition
                try:
                    transition(conn_op, claim["id"], "failed", error=str(proc_exc))
                except Exception:
                    pass

        # 3. Drain outbox
        delivered = await drain_outbox(
            conn=conn_op,
            project_id=self.project_id,
            adapter=self.adapter,
            worker_id=f"drain_{self.project_id}",
        )
        if delivered > 0:
            logger.info("Successfully delivered %d live response(s) to Telegram!", delivered)

        return persist_res.inserted_count + processed_count + delivered


async def run_bot_worker(bot: BotInstance, shutdown_event: asyncio.Event) -> None:
    """Supervised worker loop with fault isolation and backoff restart."""
    set_current_project(bot.project_id)
    logger.info("Bot worker started for project '%s' (platform: %s, group %s).", bot.project_id, bot.platform, bot.group_id)

    # Start Discord / Twitter adapter background listener if applicable
    if bot.platform in ("discord", "twitter") and hasattr(bot.adapter, "start"):
        await bot.adapter.start()

    # Register Telegram bot command menu on startup
    if bot.platform == "telegram":
        try:
            from zoe.conversation.prompt_builder import get_project_display_name
            from zoe.telegram.bot import init_bot
            bot_display = get_project_display_name(bot.project_id) or "Zoe"
            await init_bot(bot.adapter, bot_name=bot_display)
        except Exception as cmd_exc:
            logger.warning("Could not register bot command menu on startup for '%s': %s", bot.project_id, cmd_exc)

    backoff_delay = 1.0
    max_backoff = 30.0

    try:
        while not shutdown_event.is_set():
            activity = 0
            try:
                set_current_project(bot.project_id)
                activity = await bot.step()
                backoff_delay = 1.0  # Reset on successful iteration
            except asyncio.CancelledError:
                break
            except Exception as exc:
                set_current_project(bot.project_id)
                logger.error(
                    "Unhandled error in bot '%s': %s. Retrying with backoff in %.1fs...",
                    bot.project_id,
                    str(exc),
                    backoff_delay,
                    exc_info=True,
                )
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=backoff_delay)
                    break
                except asyncio.TimeoutError:
                    pass
                backoff_delay = min(backoff_delay * 2.0, max_backoff)

            # Responsive polling delay: if work was processed/delivered, loop immediately (0.01s)
            next_wait = 0.01 if activity > 0 else bot.poll_interval
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=next_wait)
                break
            except asyncio.TimeoutError:
                pass
    finally:
        if bot.platform in ("discord", "twitter") and hasattr(bot.adapter, "stop"):
            await bot.adapter.stop()
        logger.info("Bot worker stopped cleanly for project '%s'.", bot.project_id)


def ensure_knowledge_indexes(model: Optional[Any] = None) -> None:
    """Auto-ingest project knowledge if FAISS index files do not exist."""
    import shutil
    from zoe.knowledge.ingestion import ingest_document
    from zoe.settings import get_data_dir

    data_dir = get_data_dir()
    project_docs = [
        ("zoe", "zoe_info.txt"),
        ("onelove", "onelove_info.txt"),
        ("live_test", "hummingbird_info.txt"),
    ]
    for project_id, filename in project_docs:
        target_knowledge_dir = data_dir / "knowledge"
        target_knowledge_dir.mkdir(parents=True, exist_ok=True)
        target_doc_path = target_knowledge_dir / filename

        # Search candidates and sync knowledge doc to target volume if missing or updated
        candidates = [
            Path("data/knowledge") / filename,
            Path("/app/data/knowledge") / filename,
            Path(__file__).resolve().parent.parent / "data" / "knowledge" / filename,
        ]
        repo_cand = None
        for cand in candidates:
            if cand.exists():
                repo_cand = cand
                break

        if repo_cand:
            should_sync = not target_doc_path.exists()
            if not should_sync:
                try:
                    if repo_cand.stat().st_mtime > target_doc_path.stat().st_mtime or repo_cand.read_text(encoding="utf-8") != target_doc_path.read_text(encoding="utf-8"):
                        should_sync = True
                except Exception:
                    pass
            if should_sync:
                try:
                    shutil.copy2(repo_cand, target_doc_path)
                    logger.info("Auto-seeded/synced %s to %s", repo_cand, target_doc_path)
                except Exception as copy_err:
                    logger.warning("Could not sync %s to %s: %s", repo_cand, target_doc_path, copy_err)

        doc_path = target_doc_path if target_doc_path.exists() else None
        index_file = data_dir / "indexes" / project_id / "index.faiss"
        needs_ingestion = False
        if not index_file.exists() or index_file.stat().st_size == 0:
            needs_ingestion = True
        elif doc_path and doc_path.exists() and doc_path.stat().st_mtime > index_file.stat().st_mtime:
            needs_ingestion = True

        if needs_ingestion:
            if doc_path and doc_path.exists():
                msg_start = f"[INGESTION] Building FAISS index for {project_id.upper()}..."
                print(msg_start, flush=True)
                logger.info(msg_start)
                try:
                    res = ingest_document(
                        filepath=doc_path,
                        project_id=project_id,
                        db_path=data_dir / "official_knowledge" / "official_knowledge.db",
                        index_dir=data_dir / "indexes",
                        model=model,
                    )
                    msg_done = f"[INGESTION] Successfully ingested {res.chunk_count} chunks for {project_id.upper()}."
                    print(msg_done, flush=True)
                    logger.info(msg_done)
                except Exception as exc:
                    msg_err = f"[INGESTION ERROR] Failed to ingest {doc_path} for '{project_id}': {exc}"
                    print(msg_err, flush=True)
                    logger.error(msg_err)
            else:
                msg_warn = f"[INGESTION WARNING] Knowledge document '{filename}' not found for '{project_id}'. Skipping index generation."
                print(msg_warn, flush=True)
                logger.warning(msg_warn)
        else:
            logger.info("Knowledge index exists and is up to date for project '%s' (%d bytes).", project_id, index_file.stat().st_size)


def ensure_baseline_projects_seeded(data_dir: Path) -> None:
    """Ensure baseline bot configs (Hummingbird/live_test and onelove) exist in persistent storage."""
    import shutil
    import yaml
    from zoe.settings import load_project_secrets

    persistent_cfg_dir = data_dir / "config" / "projects"
    persistent_sec_dir = data_dir / "config" / "secrets"
    persistent_cfg_dir.mkdir(parents=True, exist_ok=True)
    persistent_sec_dir.mkdir(parents=True, exist_ok=True)

    root = Path(__file__).resolve().parent.parent

    # 1. Seed project YAMLs
    for p_id in ("zoe", "live_test", "onelove"):
        target_yaml = persistent_cfg_dir / f"{p_id}.yaml"
        candidates = [
            Path("config/projects") / f"{p_id}.yaml",
            root / "config/projects" / f"{p_id}.yaml",
            Path("/app/config/projects") / f"{p_id}.yaml",
        ]
        repo_cand = None
        for c in candidates:
            if c.exists():
                repo_cand = c
                break
        if repo_cand:
            should_sync = not target_yaml.exists()
            if not should_sync:
                try:
                    # Sync if repo file was modified later or differs
                    if repo_cand.stat().st_mtime > target_yaml.stat().st_mtime or repo_cand.read_text(encoding="utf-8") != target_yaml.read_text(encoding="utf-8"):
                        should_sync = True
                except Exception:
                    pass
            if should_sync:
                try:
                    shutil.copy2(repo_cand, target_yaml)
                    logger.info("Auto-seeded/synced config for '%s' to %s", p_id, target_yaml)
                except Exception as exc:
                    logger.warning("Could not sync config %s: %s", repo_cand, exc)

        # 2. Seed secrets YAMLs if token exists in env or local file
        target_sec = persistent_sec_dir / f"{p_id}.secrets.yaml"
        if not target_sec.exists():
            try:
                sec_data = load_project_secrets(p_id)
                if sec_data.get("bot_token"):
                    with open(target_sec, "w", encoding="utf-8") as f:
                        yaml.dump(sec_data, f)
                    try:
                        os.chmod(target_sec, 0o600)
                    except Exception:
                        pass
                    logger.info("Persisted secrets for '%s' to volume at %s", p_id, target_sec)
            except Exception as sec_exc:
                logger.warning("Could not seed persistent secrets for '%s': %s", p_id, sec_exc)


def discover_projects(config_dir: str = "config/projects") -> List[str]:
    """Scan persistent volume and local directory for valid project configuration files."""
    from zoe.settings import get_data_dir

    data_dir = get_data_dir()
    search_dirs = [
        data_dir / "config" / "projects",
        Path(config_dir),
        Path(__file__).resolve().parent.parent / "config" / "projects",
    ]

    projects_set = set()
    for d in search_dirs:
        if d.exists():
            for file in d.glob("*.yaml"):
                project_id = file.stem
                if not project_id.startswith("."):
                    projects_set.add(project_id)

    return sorted(list(projects_set))


async def start_orchestrator(
    config_dir: str = "config/projects",
    project_filter: Optional[List[str]] = None,
    shared_model: Optional[Any] = None,
    mock_adapters: Optional[Dict[str, Any]] = None,
    mock_llms: Optional[Dict[str, Any]] = None,
    run_once: bool = False,
) -> None:
    """Initialize and coordinate all active multi-tenant bots."""
    set_current_project("orchestrator")
    logger.info("Starting Zoe Multi-Tenant Bot Orchestrator...")

    from zoe.settings import get_data_dir
    data_dir = get_data_dir()
    logger.info("Using data directory: %s", data_dir.resolve())

    # 0. Auto-initialize SQLite databases and apply schemas if missing
    ensure_databases_initialized(data_dir)

    # 0b. Auto-seed and restore baseline bot configs (Hummingbird/live_test and onelove) to persistent volume
    ensure_baseline_projects_seeded(data_dir)

    # 1. Discover all project configs
    all_projects = discover_projects(config_dir)
    all_projects = [p for p in all_projects if not p.startswith("example")]

    if project_filter:
        logger.info("Project filter provided via CLI: %s", project_filter)
        # Prevent legacy CLI filters (e.g. from Railway dashboard settings) from locking out core bot 'zoe'
        if "zoe" in all_projects and "zoe" not in project_filter:
            logger.info("Auto-including core bot 'zoe' alongside filter %s", project_filter)
            project_filter.append("zoe")
        all_projects = [p for p in all_projects if p in project_filter]

    if not all_projects:
        logger.warning("No projects found to orchestrate in '%s'.", config_dir)
        return

    logger.info("Discovered %d project configuration(s): %s", len(all_projects), all_projects)

    # 2. Asynchronous Model Pre-Warming & Cold-Start Knowledge Indexing
    def _bg_prewarm_and_index() -> None:
        try:
            m = prewarm_model()
            ensure_knowledge_indexes(model=m)
        except Exception as exc:
            logger.error("Background model pre-warming or index rebuild failed: %s", exc)

    if shared_model is None:
        logger.info("[orchestrator] Model pre-warming started in background. Starting Telegram workers...")
        asyncio.create_task(asyncio.to_thread(_bg_prewarm_and_index))
    else:
        ensure_knowledge_indexes(model=shared_model)

    # 3. Setup shutdown coordinator
    shutdown_event = asyncio.Event()

    def handle_signal():
        set_current_project("orchestrator")
        logger.info("Shutdown signal received. Initiating graceful shutdown for all bots...")
        shutdown_event.set()

    # Wire signal handlers if supported (non-Windows / main thread)
    loop = asyncio.get_running_loop()
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, handle_signal)
    except (NotImplementedError, AttributeError):
        pass

    async with AsyncExitStack() as stack:
        bot_instances: List[BotInstance] = []

        for p_id in all_projects:
            set_current_project(p_id)
            try:
                cfg = load_project_config(p_id)
                sec = load_project_secrets(p_id)
                validate_config(cfg, sec)
            except Exception as e:
                logger.warning("Skipping project '%s' due to invalid config/secrets: %s", p_id, str(e))
                continue

            if not cfg.get("project", {}).get("active", 1):
                logger.info("Project '%s' is marked inactive in config; skipping.", p_id)
                continue

            # DB Connections with WAL mode & busy timeout
            conn_op = open_operational_db(data_dir / "operational" / "operational.db")
            conn_kb = open_official_knowledge_db(
                cfg.get("knowledge", {}).get("db_path") or (data_dir / "official_knowledge" / "official_knowledge.db")
            )
            conn_mem = open_community_memory_db(
                cfg.get("memory", {}).get("db_path") or (data_dir / "community_memory" / "community_memory.db")
            )

            stack.callback(conn_op.close)
            stack.callback(conn_kb.close)
            stack.callback(conn_mem.close)

            ensure_project_registered(
                conn_op,
                project_id=p_id,
                name=cfg.get("project", {}).get("name", p_id),
                telegram_group_id=str(cfg.get("telegram", {}).get("group_id", "")),
                config_json=json.dumps(cfg),
            )
            init_polling_state(conn_op, p_id)

            db_conns = {
                "operational": conn_op,
                "knowledge": conn_kb,
                "memory": conn_mem,
            }

            # Adapter selection
            platform = str(cfg.get("platform", "telegram")).lower()
            if mock_adapters and p_id in mock_adapters:
                adapter = mock_adapters[p_id]
            elif platform == "discord":
                discord_token = sec.get("discord_token") or sec.get("bot_token")
                if not discord_token:
                    logger.warning("Project '%s' missing discord_token; skipping live polling.", p_id)
                    continue
                from zoe.discord.adapter import DiscordAdapter
                channel_id = cfg.get("discord", {}).get("channel_id")
                adapter = DiscordAdapter(
                    bot_token=discord_token,
                    project_id=p_id,
                    channel_id=channel_id,
                    hmac_key=sec.get("hmac_key", "default_hmac_key_32_characters_minimum"),
                )
            elif platform == "twitter":
                api_key = sec.get("twitter_api_key")
                api_secret = sec.get("twitter_api_secret")
                access_token = sec.get("twitter_access_token")
                access_secret = sec.get("twitter_access_secret")
                if not (api_key and api_secret and access_token and access_secret):
                    logger.warning("Project '%s' missing Twitter API keys; skipping live polling.", p_id)
                    continue
                from zoe.twitter.adapter import TwitterAdapter
                adapter = TwitterAdapter(
                    project_id=p_id,
                    api_key=api_key,
                    api_secret=api_secret,
                    access_token=access_token,
                    access_secret=access_secret,
                    poll_interval_seconds=int(cfg.get("twitter", {}).get("poll_interval_seconds", 120)),
                    hmac_key=sec.get("hmac_key", "default_hmac_key_32_characters_minimum"),
                )
            else:
                token = sec.get("bot_token")
                if not token:
                    logger.warning("Project '%s' missing bot_token; skipping live polling.", p_id)
                    continue
                adapter = PTBTelegramAdapter(bot_token=token, request_timeout=30.0)

            # LLM Client selection
            if mock_llms and p_id in mock_llms:
                llm = mock_llms[p_id]
            else:
                llm = get_llm_client(p_id)

            instance = BotInstance(
                project_id=p_id,
                config=cfg,
                secrets=sec,
                db_conns=db_conns,
                adapter=adapter,
                llm_client=llm,
                model=shared_model,
            )
            bot_instances.append(instance)

        if not bot_instances:
            set_current_project("orchestrator")
            logger.warning("No initial bot instances found; BYOB watcher will monitor for new deployments.")

        set_current_project("orchestrator")
        logger.info("Successfully initialized %d bot instance(s). Spawning workers...", len(bot_instances))

        # Wire BotManager singleton so all bots are observable via GET /health and internal API
        from datetime import datetime, timezone
        import uvicorn
        from zoe.api import bot_manager, engine_app
        bot_manager.shared_model = shared_model

        for bot in bot_instances:
            bot_manager.statuses[bot.project_id] = "running"
            bot_manager.configs[bot.project_id] = bot.config
            bot_manager.started_at[bot.project_id] = datetime.now(timezone.utc).isoformat()
            bot_manager.shutdown_events[bot.project_id] = shutdown_event

        if run_once:
            # Single iteration across all bots
            for bot in bot_instances:
                set_current_project(bot.project_id)
                await bot.step()
            return

        # Spawn concurrent supervised tasks for initial bots
        tasks = []
        for bot in bot_instances:
            t = asyncio.create_task(run_bot_worker(bot, shutdown_event))
            bot_manager.tasks[bot.project_id] = t
            tasks.append(t)

        # Spawn 08:00 UTC Autonomous Research Reporter cron task (Pillar 3)
        from zoe.agents.research_agent import schedule_daily_reports, _get_supabase_client

        research_task = asyncio.create_task(
            schedule_daily_reports(shutdown_event=shutdown_event, active_bots=bot_instances, target_hour_utc=8)
        )
        tasks.append(research_task)

        # BYOB Watcher: polls Supabase every 60s for status='deploying' or unbooted active projects
        async def watch_for_new_bots() -> None:
            import yaml
            from zoe.security.encryption import decrypt_secret

            projects_dir = Path("config/projects")
            projects_dir.mkdir(parents=True, exist_ok=True)

            while not shutdown_event.is_set():
                try:
                    sb_client = _get_supabase_client()
                    if sb_client:
                        res = (
                            sb_client.table("projects")
                            .select("id, name, status, active, telegram_bot_token, bot_token, telegram_group_id, token_address")
                            .execute()
                        )
                        for row in (res.data or []):
                            pid = str(row.get("id") or "").strip()
                            if not pid:
                                continue
                            status_val = str(row.get("status") or "").lower()
                            is_active = bool(row.get("active", True))
                            existing_task = bot_manager.tasks.get(pid)
                            already_running = existing_task is not None and not existing_task.done()
                            if already_running:
                                continue
                            if status_val != "deploying" and not (is_active and status_val in ("live", "active")):
                                continue

                            raw_token = str(row.get("telegram_bot_token") or row.get("bot_token") or "").strip()
                            if not raw_token:
                                continue
                            try:
                                bot_token = decrypt_secret(raw_token) if raw_token.startswith("gAAAAA") else raw_token
                            except Exception:
                                bot_token = raw_token

                            cfg_path = projects_dir / f"{pid}.yaml"
                            sec_path = projects_dir / f"{pid}.secrets.yaml"
                            if not cfg_path.exists():
                                cfg_data = {
                                    "project": {"id": pid, "name": row.get("name") or pid, "active": 1},
                                    "platform": "telegram",
                                    "telegram": {
                                        "group_id": str(row.get("telegram_group_id") or ""),
                                        "poll_interval_seconds": 0.2,
                                    },
                                }
                                cfg_path.write_text(yaml.safe_dump(cfg_data), encoding="utf-8")
                            if not sec_path.exists():
                                sec_data = {
                                    "bot_token": bot_token,
                                    "hmac_key": "default_hmac_key_32_characters_minimum",
                                }
                                sec_path.write_text(yaml.safe_dump(sec_data), encoding="utf-8")

                            cfg = load_project_config(pid)
                            sec = load_project_secrets(pid)
                            conn_op = open_operational_db(data_dir / "operational" / "operational.db")
                            conn_kb = open_official_knowledge_db(
                                cfg.get("knowledge", {}).get("db_path") or (data_dir / "official_knowledge" / "official_knowledge.db")
                            )
                            conn_mem = open_community_memory_db(
                                cfg.get("memory", {}).get("db_path") or (data_dir / "community_memory" / "community_memory.db")
                            )
                            stack.callback(conn_op.close)
                            stack.callback(conn_kb.close)
                            stack.callback(conn_mem.close)

                            ensure_project_registered(
                                conn_op,
                                project_id=pid,
                                name=cfg.get("project", {}).get("name", pid),
                                telegram_group_id=str(cfg.get("telegram", {}).get("group_id", "")),
                                config_json=json.dumps(cfg),
                            )
                            init_polling_state(conn_op, pid)

                            adapter = PTBTelegramAdapter(bot_token=bot_token, request_timeout=30.0)
                            llm = get_llm_client(pid)
                            instance = BotInstance(
                                project_id=pid,
                                config=cfg,
                                secrets=sec,
                                db_conns={"operational": conn_op, "knowledge": conn_kb, "memory": conn_mem},
                                adapter=adapter,
                                llm_client=llm,
                                model=shared_model,
                            )
                            bot_instances.append(instance)
                            bot_manager.statuses[pid] = "running"
                            bot_manager.configs[pid] = cfg
                            bot_manager.started_at[pid] = datetime.now(timezone.utc).isoformat()
                            bot_manager.shutdown_events[pid] = shutdown_event
                            t = asyncio.create_task(run_bot_worker(instance, shutdown_event))
                            bot_manager.tasks[pid] = t
                            tasks.append(t)

                            try:
                                sb_client.table("projects").update({"status": "live"}).eq("id", pid).execute()
                            except Exception as upd_exc:
                                logger.warning("Could not update project '%s' status to live: %s", pid, upd_exc)
                            logger.info("BYOB Watcher booted bot '%s' and marked status='live'.", pid)
                except Exception as exc:
                    logger.warning("BYOB watch_for_new_bots error: %s", exc)

                for _ in range(12):
                    if shutdown_event.is_set():
                        return
                    await asyncio.sleep(5.0)

        byob_task = asyncio.create_task(watch_for_new_bots())
        tasks.append(byob_task)

        # Automated 24-hour Backup Cron Task
        async def _daily_backup_loop() -> None:
            from scripts.backup import run_backup

            while not shutdown_event.is_set():
                try:
                    await asyncio.to_thread(run_backup)
                except Exception as exc:
                    logger.error("Daily automated backup failed: %s", exc)

                elapsed = 0
                while elapsed < 86400 and not shutdown_event.is_set():
                    await asyncio.sleep(5.0)
                    elapsed += 5

        backup_task = asyncio.create_task(_daily_backup_loop())
        tasks.append(backup_task)

        # Stage F: Dynamic Integration Sync Loop (kills disconnected bots from platform_integrations)
        async def _integration_sync_loop() -> None:
            import os
            dev_db = Path(os.getenv("DATA_DIR", "data")) / "saas_dev.db"
            if not dev_db.exists():
                dev_db = Path(__file__).resolve().parent.parent / "saas-dashboard" / "backend" / "saas_dev.db"
            while not shutdown_event.is_set():
                try:
                    if dev_db.exists():
                        conn_i = sqlite3.connect(str(dev_db), timeout=5.0)
                        rows = conn_i.execute(
                            "SELECT project_id, status FROM platform_integrations WHERE status = 'disconnected'"
                        ).fetchall()
                        conn_i.close()
                        for pid, _ in rows:
                            t = bot_manager.tasks.get(str(pid))
                            if t and not t.done():
                                logger.info("Integration disconnected for '%s'; stopping polling task.", pid)
                                t.cancel()
                                bot_manager.statuses[str(pid)] = "stopped"
                except Exception as exc:
                    logger.debug("Integration sync tick error: %s", exc)
                await asyncio.sleep(15.0)

        sync_task = asyncio.create_task(_integration_sync_loop())
        tasks.append(sync_task)

        # Launch Engine FastAPI on port 8080 concurrently
        uvi_config = uvicorn.Config(engine_app, host="0.0.0.0", port=8080, log_level="warning")
        uvi_server = uvicorn.Server(uvi_config)
        logger.info("Starting Zoe Engine Internal API on http://0.0.0.0:8080...")
        api_task = asyncio.create_task(uvi_server.serve())
        tasks.append(api_task)

        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except (KeyboardInterrupt, asyncio.CancelledError):
            handle_signal()
            uvi_server.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)

        set_current_project("orchestrator")
        logger.info("All bot workers terminated. Clean shutdown complete.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-Tenant Bot Orchestrator")
    parser.add_argument("--projects", nargs="*", help="Specific project IDs to run")
    parser.add_argument("--once", action="store_true", help="Run a single step for all bots and exit")
    args = parser.parse_args()

    try:
        asyncio.run(
            start_orchestrator(
                project_filter=args.projects,
                run_once=args.once,
            )
        )
    except KeyboardInterrupt:
        print("\nOrchestrator stopped by operator.")
        sys.exit(0)


if __name__ == "__main__":
    main()

