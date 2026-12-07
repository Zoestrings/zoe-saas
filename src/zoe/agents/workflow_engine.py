"""Autonomous AI Workflow Engine for multi-step Web3 intelligence pipelines.

Executes ordered tool chains with atomic per-step credit deduction via CreditManager
and automatic per-step credit refunds if any step fails.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from zoe.billing.credit_manager import CreditManager
from zoe.utils.logging import get_logger

logger = get_logger("zoe.agents.workflow_engine")


WORKFLOW_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "full_token_research": {
        "name": "full_token_research",
        "title": "Full Token Research",
        "description": (
            "Autonomous 4-step due diligence: (1) On-chain contract scan, "
            "(2) Project OSINT & founder discovery, (3) X / Twitter sentiment analysis, "
            "and (4) Final synthesized investment risk brief."
        ),
        "input_label": "Contract Address (Solana CA)",
        "input_placeholder": "e.g. So11111111111111111111111111111111111111112",
        "total_credits": 45,
        "steps": [
            {"id": "scan_contract", "label": "Scan Contract", "credits": 15},
            {"id": "run_osint", "label": "Run OSINT", "credits": 10},
            {"id": "check_x_sentiment", "label": "Check X Sentiment", "credits": 10},
            {"id": "synthesize_report", "label": "Synthesize Final Report", "credits": 10},
        ],
    },
    "project_health_check": {
        "name": "project_health_check",
        "title": "Project Health Check",
        "description": (
            "Autonomous 4-step ecosystem check: (1) Check Liquidity & market depth, "
            "(2) Check Top Holders concentration, (3) Check Recent News & catalysts, "
            "and (4) Synthesize health summary."
        ),
        "input_label": "Token Name or Contract Address",
        "input_placeholder": "e.g. SOL or DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        "total_credits": 30,
        "steps": [
            {"id": "check_liquidity", "label": "Check Liquidity", "credits": 10},
            {"id": "check_top_holders", "label": "Check Top Holders", "credits": 10},
            {"id": "check_recent_news", "label": "Check Recent News", "credits": 10},
            {"id": "synthesize_health", "label": "Synthesize Health Report", "credits": 0},
        ],
    },
}


class WorkflowEngine:
    """Multi-step autonomous workflow executor with atomic credit metering & refunds."""

    @classmethod
    def list_workflows(cls) -> List[Dict[str, Any]]:
        """Return all available workflow definitions and credit costs."""
        return list(WORKFLOW_DEFINITIONS.values())

    @classmethod
    def get_workflow_cost(cls, workflow_name: str) -> Optional[int]:
        """Return total credit cost for a workflow, or None if unknown."""
        wf = WORKFLOW_DEFINITIONS.get((workflow_name or "").strip().lower())
        return int(wf["total_credits"]) if wf else None

    @classmethod
    async def _run_step(
        cls,
        step_id: str,
        input_data: str,
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Execute an individual workflow step using existing Zoe intelligence tools."""
        if step_id in ("scan_contract", "check_liquidity"):
            from zoe.tools.scanner import scan_solana_token

            scan_res = await scan_solana_token(input_data)
            context["scan"] = scan_res
            if not scan_res or (isinstance(scan_res, dict) and scan_res.get("error") and not scan_res.get("valid")):
                raise RuntimeError(str(scan_res.get("error") or "Contract scan failed"))
            return {
                "token_name": scan_res.get("name") or input_data,
                "symbol": scan_res.get("symbol") or "",
                "valid": bool(scan_res.get("valid")),
                "risk": scan_res.get("risk") or {},
                "liquidity_usd": (scan_res.get("market") or {}).get("liquidity_usd"),
                "price_usd": (scan_res.get("market") or {}).get("price_usd"),
            }

        if step_id == "run_osint":
            from zoe.tools.scanner import investigate_project_osint

            scan_ctx = context.get("scan") or {}
            token_query = str(scan_ctx.get("name") or scan_ctx.get("symbol") or input_data)
            osint_res = await investigate_project_osint(token_query)
            context["osint"] = osint_res
            return osint_res if isinstance(osint_res, dict) else {"summary": str(osint_res)}

        if step_id == "check_x_sentiment":
            from zoe.tools.x_intel import analyze_x_sentiment

            scan_ctx = context.get("scan") or {}
            sym = scan_ctx.get("symbol")
            target = f"${sym}" if sym else str(scan_ctx.get("name") or input_data)
            x_res = await analyze_x_sentiment(target)
            context["x_sentiment"] = x_res
            return x_res if isinstance(x_res, dict) else {"summary": str(x_res)}

        if step_id == "check_top_holders":
            scan_ctx = context.get("scan") or {}
            holders = scan_ctx.get("holders") or scan_ctx.get("top_holders") or {}
            risk = scan_ctx.get("risk") or {}
            context["holders"] = holders
            return {
                "top_10_pct": holders.get("top_10_pct") if isinstance(holders, dict) else None,
                "holder_count": holders.get("count") if isinstance(holders, dict) else None,
                "risk_flags": risk.get("flags") or risk.get("warnings") or [],
            }

        if step_id == "check_recent_news":
            from zoe.tools.crypto_news import fetch_crypto_news

            scan_ctx = context.get("scan") or {}
            query = str(scan_ctx.get("name") or input_data)
            news = await fetch_crypto_news(query, max_results=5)
            context["news"] = news or []
            return {"articles_count": len(news or []), "articles": (news or [])[:5]}

        if step_id in ("synthesize_report", "synthesize_health"):
            return {"synthesized": True}

        raise ValueError(f"Unknown workflow step: {step_id}")

    @classmethod
    def _build_synthesis(
        cls,
        workflow_name: str,
        input_data: str,
        project_id: str,
        context: Dict[str, Any],
        step_results: List[Dict[str, Any]],
    ) -> str:
        """Build a structured Markdown intelligence synthesis from collected step outputs."""
        scan = context.get("scan") or {}
        name = scan.get("name") or input_data
        symbol = f" (${scan['symbol']})" if scan.get("symbol") else ""
        risk = scan.get("risk") or {}
        risk_level = risk.get("level") or "UNKNOWN"
        risk_score = risk.get("score")
        market = scan.get("market") or {}
        liq = market.get("liquidity_usd")
        price = market.get("price_usd")

        lines = [
            f"## 🤖 Zoe Autonomous Workflow Report — `{workflow_name}`",
            f"**Target:** `{name}{symbol}` | **Project:** `{project_id or 'workspace'}`",
            "",
        ]

        if workflow_name == "full_token_research":
            osint = context.get("osint") or {}
            x_sent = context.get("x_sentiment") or {}
            lines.extend([
                "### 1. On-Chain Contract & Market Risk",
                f"- **Risk Level:** `{risk_level}`" + (f" (Score: `{risk_score}`)" if risk_score is not None else ""),
                f"- **Liquidity:** {f'${float(liq):,.2f}' if liq is not None else 'N/A'} | **Price:** {f'${float(price):.6f}' if price is not None else 'N/A'}",
                "",
                "### 2. OSINT & Project Footprint",
                f"- **Website / Links:** {osint.get('website') or osint.get('summary') or 'Discovered via OSINT scan'}",
                "",
                "### 3. X (Twitter) Social Sentiment",
                f"- **Sentiment:** `{x_sent.get('sentiment', 'Unknown')}`",
                f"- **Summary:** {x_sent.get('summary') or 'No recent narrative summary available.'}",
                "",
                "### 4. Final Assessment",
                f"Completed {len(step_results)}/4 autonomous verification steps. Review contract risk flags and liquidity depth before taking any position.",
            ])
        else:
            holders = context.get("holders") or {}
            news = context.get("news") or []
            lines.extend([
                "### 1. Liquidity & Market Depth",
                f"- **Liquidity:** {f'${float(liq):,.2f}' if liq is not None else 'N/A'} | **Risk Level:** `{risk_level}`",
                "",
                "### 2. Top Holder Concentration",
                f"- **Top 10 Holders %:** {holders.get('top_10_pct', 'N/A') if isinstance(holders, dict) else 'N/A'}",
                "",
                "### 3. Recent News & Catalysts",
                f"- **Recent Articles Found:** {len(news)}",
            ])
            for art in news[:3]:
                title = art.get("title") if isinstance(art, dict) else str(art)
                lines.append(f"  - {title}")
            lines.extend([
                "",
                "### 4. Health Summary",
                f"Completed {len(step_results)}/4 health check steps for `{name}{symbol}`.",
            ])

        return "\n".join(lines)

    @classmethod
    async def execute_workflow(
        cls,
        workflow_name: str,
        input_data: str,
        project_id: str = "",
        user_id: Optional[str] = None,
        role: str = "project_owner",
    ) -> Dict[str, Any]:
        """Execute a named workflow step-by-step with atomic credit deduction and failure refunds."""
        wf_key = (workflow_name or "").strip().lower()
        wf = WORKFLOW_DEFINITIONS.get(wf_key)
        if not wf:
            return {
                "success": False,
                "workflow_name": workflow_name,
                "error": f"Unknown workflow '{workflow_name}'. Available: {', '.join(WORKFLOW_DEFINITIONS.keys())}.",
                "steps": [],
                "credits_charged": 0,
                "credits_refunded": 0,
            }

        clean_input = (input_data or "").strip()
        if not clean_input:
            return {
                "success": False,
                "workflow_name": wf_key,
                "error": "Input data (contract address or token name) is required.",
                "steps": [],
                "credits_charged": 0,
                "credits_refunded": 0,
            }

        execution_id = f"wf_{uuid.uuid4().hex[:14]}"
        context: Dict[str, Any] = {}
        step_results: List[Dict[str, Any]] = []
        total_charged = 0
        total_refunded = 0
        is_admin = role == "super_admin"

        for step in wf["steps"]:
            step_id = step["id"]
            step_label = step["label"]
            step_cost = int(step["credits"])
            tx_id: Optional[str] = None

            if step_cost > 0 and user_id and not is_admin:
                ok, msg, _bal, tx_id = CreditManager.deduct_credits(
                    user_id=str(user_id),
                    amount=step_cost,
                    action_type="workflow_execution",
                    idempotency_key=f"{execution_id}:{step_id}",
                    metadata={
                        "workflow_name": wf_key,
                        "step_id": step_id,
                        "project_id": project_id,
                    },
                )
                if not ok:
                    return {
                        "success": False,
                        "execution_id": execution_id,
                        "workflow_name": wf_key,
                        "failed_step": step_id,
                        "error": msg,
                        "steps": step_results,
                        "credits_charged": total_charged,
                        "credits_refunded": total_refunded,
                    }
                total_charged += step_cost

            try:
                output = await cls._run_step(step_id, clean_input, context)
                step_results.append({
                    "id": step_id,
                    "label": step_label,
                    "status": "completed",
                    "credits_charged": 0 if is_admin else step_cost,
                    "output": output,
                })
            except Exception as exc:
                refunded_amount = 0
                if tx_id and user_id:
                    rf_ok, _rf_msg, _new_bal = CreditManager.refund_credits(
                        user_id=str(user_id),
                        transaction_id=tx_id,
                        reason=f"Workflow '{wf_key}' step '{step_id}' failed: {exc}",
                    )
                    if rf_ok:
                        refunded_amount = step_cost
                        total_refunded += step_cost
                        total_charged -= step_cost

                step_results.append({
                    "id": step_id,
                    "label": step_label,
                    "status": "failed",
                    "credits_charged": 0,
                    "credits_refunded": refunded_amount,
                    "error": str(exc),
                })
                return {
                    "success": False,
                    "execution_id": execution_id,
                    "workflow_name": wf_key,
                    "failed_step": step_id,
                    "error": f"Step '{step_label}' failed: {exc}" + (
                        f" ({refunded_amount} credits refunded)." if refunded_amount else ""
                    ),
                    "steps": step_results,
                    "credits_charged": total_charged,
                    "credits_refunded": total_refunded,
                }

        report = cls._build_synthesis(wf_key, clean_input, project_id, context, step_results)
        return {
            "success": True,
            "execution_id": execution_id,
            "workflow_name": wf_key,
            "title": wf["title"],
            "input_data": clean_input,
            "project_id": project_id,
            "steps": step_results,
            "report": report,
            "credits_charged": total_charged,
            "credits_refunded": total_refunded,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
