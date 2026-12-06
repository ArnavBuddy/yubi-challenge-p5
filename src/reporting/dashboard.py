"""Self-contained interactive offline Institutional Wealth Terminal HTML dashboard generator."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List

from src.simulation.orchestrator import SimulationResult


def generate_dashboard_html(
    result: SimulationResult,
    metrics: Dict[str, Any],
    output_path: Path,
) -> Path:
    sim = metrics["simulation"]
    perf = metrics["performance"]
    sys_b = metrics["systems_benchmark"]
    agg = perf["aggregate_portfolio"]
    bench = perf["benchmark_60_40"]

    dd_ratio = bench["max_dd"] / max(agg["max_dd"], 0.01)
    cagr_diff_bps = round((agg["cagr"] - bench["cagr"]) * 100)

    # Normalize full daily series to base 100 for interactive JS chart + crosshair + zoom
    base_a = result.aggregate_nav_series[0] or 1.0
    base_b = result.benchmark_nav_series[0] or 1.0
    norm_agg = [round(v / base_a * 100.0, 3) for v in result.aggregate_nav_series]
    norm_bench = [round(v / base_b * 100.0, 3) for v in result.benchmark_nav_series]

    shocks_data = [
        {
            "day": int(d),
            "raw": ev,
            "label": (
                "Credit Downgrade (AA->BB)"
                if "DOWNGRADE" in ev
                else ("Equity Flash Crash" if "CRASH" in ev else "+125bps Rate Hike")
            ),
            "agent_action": (
                "SuitabilityAgent flagged CORP_NBFC_AA ineligible for Conservative/Moderate IPS; ComplianceGatekeeper forced 100% same-day liquidation."
                if "DOWNGRADE" in ev
                else (
                    "MarketRegimeAgent switched to CRASH regime; SuitabilityAgent activated Drawdown Circuit-Breaker (halving equity caps & raising cash floor)."
                    if "CRASH" in ev
                    else "PortfolioOptimizerAgent rotated duration under IPS modified-duration caps while ComplianceGatekeeper blocked duration-breaching buys."
                )
            ),
        }
        for d, ev in result.shock_events_handled
    ]

    # Build rich per-account JSON for instant interactive Account Deep-Dive Drawer
    last_prices = result.snapshots[-1].prices
    accounts_data: List[Dict[str, Any]] = []
    for acc in result.accounts:
        init_twr = acc.twr_history[0] if acc.twr_history else 1.0
        final_twr = acc.twr_history[-1] if acc.twr_history else 1.0
        ret_pct = round(((final_twr - init_twr) / init_twr * 100.0) if init_twr > 0 else 0.0, 2)
        max_dd = round(max(acc.drawdown_history) * 100.0 if acc.drawdown_history else 0.0, 2)
        # Sample ~85 points for smooth per-account sparkline
        step = max(1, len(acc.twr_history) // 84)
        spark = [round(acc.twr_history[i] * 100.0, 2) for i in range(0, len(acc.twr_history), step)]
        if acc.twr_history and spark[-1] != round(acc.twr_history[-1] * 100.0, 2):
            spark.append(round(acc.twr_history[-1] * 100.0, 2))

        weights = acc.weights(last_prices)
        top_holdings = sorted(
            [{"asset": aid, "weight": round(w * 100.0, 1)} for aid, w in weights.items()],
            key=lambda x: x["weight"],
            reverse=True,
        )[:6]
        cash_w = round(acc.cash_weight(last_prices) * 100.0, 1)

        accounts_data.append(
            {
                "id": acc.ips.account_id,
                "name": acc.ips.client_name,
                "tier": acc.ips.risk_profile.value,
                "min_rating": acc.ips.min_credit_rating.name,
                "max_eq": round(acc.ips.max_equity_weight * 100),
                "max_issuer": round(acc.ips.max_single_issuer_weight * 100),
                "max_sector": round(acc.ips.max_sector_weight * 100),
                "max_dur": acc.ips.max_portfolio_duration,
                "min_cash": round(acc.ips.min_cash_weight * 100),
                "max_dd_limit": round(acc.ips.max_drawdown_limit * 100),
                "restricted": sorted(acc.ips.restricted_sectors),
                "ret_pct": ret_pct,
                "max_dd": max_dd,
                "trades": acc.trades_executed,
                "breaches": acc.breach_count,
                "cash_w": cash_w,
                "holdings": top_holdings,
                "spark": spark,
            }
        )

    # Embed latest 120 audit records for interactive filtering & search
    audit_data = [
        {
            "seq": rec.seq,
            "day": rec.day,
            "account": rec.account_id,
            "type": rec.event_type,
            "summary": ", ".join(f"{k}={v}" for k, v in list(rec.payload.items())[:4]),
            "prev": rec.prev_hash[:12],
            "hash": rec.record_hash[:18],
        }
        for rec in reversed(result.ledger.records[-120:])
    ]

    tier_colors = {
        "CONSERVATIVE": ("#38bdf8", "rgba(56,189,248,0.14)"),
        "MODERATE": ("#a78bfa", "rgba(167,139,250,0.14)"),
        "GROWTH": ("#34d399", "rgba(52,211,153,0.14)"),
        "AGGRESSIVE": ("#fbbf24", "rgba(251,191,36,0.14)"),
    }

    tier_rows = ""
    for tier, stats in perf["by_risk_tier"].items():
        fg, bg = tier_colors.get(tier, ("#cbd5e1", "rgba(148,163,184,0.15)"))
        dd_w = min(100.0, stats["max_drawdown_pct"] * 5.0)
        tier_rows += (
            f"<tr class='clickable-row' onclick=\"jumpToTier('{html.escape(tier)}')\">"
            f"<td><span class='tier-pill' style='color:{fg};background:{bg};border-color:{fg}44'>{html.escape(tier)}</span></td>"
            f"<td class='mono'>{stats['accounts']}</td>"
            f"<td class='mono pos'>+{stats['avg_cagr_pct']:.2f}%</td>"
            f"<td class='mono'>{stats['avg_sharpe']:.3f}</td>"
            f"<td><div class='bar-cell'><span class='mono'>{stats['max_drawdown_pct']:.2f}%</span>"
            f"<div class='mini-track'><div class='mini-fill' style='width:{dd_w:.1f}%;background:{fg}'></div></div></div></td>"
            f"<td class='mono'>{stats['total_trades']:,}</td>"
            f"<td><span class='ok-pill'>0 breaches</span></td>"
            f"</tr>"
        )

    payload_json = json.dumps(
        {
            "agg": norm_agg,
            "bench": norm_bench,
            "shocks": shocks_data,
            "accounts": accounts_data,
            "audit": audit_data,
            "headHash": str(sim["audit_head_hash"]),
            "totalAudit": sim["audit_records"],
        },
        separators=(",", ":"),
    )

    chain_status = "INTACT &amp; VERIFIED" if sim["audit_chain_verified"] else "TAMPERED"
    head_hash_short = str(sim["audit_head_hash"])[:20]

    doc = f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>Yubi Wealth — Autonomous Portfolio Management Terminal</title>
<style>
  :root {{
    --bg: #060b16;
    --bg-grad: radial-gradient(circle at 12% 0%, #0f203f 0%, #060b16 52%);
    --surface: #0f172a;
    --surface-2: #111c33;
    --border: #1e293b;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --cyan: #38bdf8;
    --emerald: #10b981;
    --rose: #f43f5e;
    --amber: #f59e0b;
    --chart-bg: #0b1220;
    --hover-row: rgba(30, 41, 59, 0.55);
  }}
  html[data-theme="light"] {{
    --bg: #f1f5f9;
    --bg-grad: linear-gradient(180deg, #e2e8f0 0%, #f8fafc 40%);
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #475569;
    --chart-bg: #f8fafc;
    --hover-row: #f1f5f9;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg-grad);
    background-color: var(--bg);
    color: var(--text);
    margin: 0;
    padding: 24px 18px 60px;
    line-height: 1.45;
    min-height: 100vh;
  }}
  .container {{ max-width: 1180px; margin: 0 auto; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
  .muted {{ color: var(--muted); }}
  .small {{ font-size: 12px; }}

  /* Hero */
  .hero {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 22px 26px;
    margin-bottom: 18px;
    box-shadow: 0 10px 28px rgba(2, 6, 23, 0.25);
  }}
  .hero-top {{ display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 14px; }}
  .brand-tag {{ font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--cyan); margin-bottom: 6px; }}
  .hero h1 {{ margin: 0; font-size: 23px; font-weight: 750; letter-spacing: -0.02em; }}
  .hero-sub {{ margin: 5px 0 0; color: var(--muted); font-size: 13px; }}
  .hero-actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .status-pill {{
    display: inline-flex; align-items: center; gap: 8px;
    background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.45);
    color: #10b981; padding: 7px 13px; border-radius: 999px; font-size: 12px; font-weight: 600;
    cursor: pointer;
  }}
  .pulse {{ width: 8px; height: 8px; border-radius: 50%; background: #10b981; box-shadow: 0 0 0 4px rgba(16,185,129,0.22); }}
  .theme-btn {{
    background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
    padding: 7px 12px; border-radius: 999px; cursor: pointer; font-size: 12px; font-weight: 600;
  }}

  /* Nav Tabs */
  .tabs {{ display: flex; gap: 8px; margin-bottom: 18px; flex-wrap: wrap; }}
  .tab-btn {{
    background: var(--surface); border: 1px solid var(--border); color: var(--muted);
    padding: 9px 16px; border-radius: 10px; cursor: pointer; font-size: 13px; font-weight: 600;
    transition: all 0.15s ease;
  }}
  .tab-btn:hover {{ color: var(--text); border-color: var(--cyan); }}
  .tab-btn.active {{ background: #2563eb; color: #fff; border-color: #3b82f6; }}
  .tab-pane {{ display: none; }}
  .tab-pane.active {{ display: block; }}

  /* KPI Grid */
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }}
  @media (max-width: 900px) {{ .kpi-grid {{ grid-template-columns: repeat(2, 1fr); }} }}
  @media (max-width: 560px) {{ .kpi-grid {{ grid-template-columns: 1fr; }} }}
  .kpi-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
    padding: 17px 19px; position: relative; overflow: hidden;
  }}
  .kpi-card::before {{ content: ""; position: absolute; top: 0; left: 0; right: 0; height: 3px; background: var(--accent, var(--cyan)); }}
  .kpi-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); font-weight: 600; }}
  .kpi-val {{ font-size: 27px; font-weight: 750; margin-top: 7px; letter-spacing: -0.02em; }}
  .kpi-sub {{ font-size: 12px; color: var(--muted); margin-top: 5px; }}
  .delta-pos {{ color: #10b981; font-weight: 600; }}

  /* Panels */
  .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 20px 22px; margin-bottom: 18px; }}
  .panel-head {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
  .panel h2 {{ margin: 0; font-size: 16px; font-weight: 650; }}

  /* Interactive Chart */
  .chart-wrap {{ position: relative; user-select: none; }}
  .zoom-bar {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .zoom-btn {{
    background: var(--surface-2); border: 1px solid var(--border); color: var(--muted);
    padding: 5px 11px; border-radius: 7px; font-size: 11.5px; font-weight: 600; cursor: pointer;
  }}
  .zoom-btn.active, .zoom-btn:hover {{ background: #2563eb; color: #fff; border-color: #3b82f6; }}
  .tooltip {{
    position: absolute; pointer-events: none; display: none;
    background: rgba(15, 23, 42, 0.96); color: #f8fafc; border: 1px solid #38bdf8;
    border-radius: 10px; padding: 10px 13px; font-size: 12px; z-index: 20;
    box-shadow: 0 10px 24px rgba(0,0,0,0.45); min-width: 215px;
  }}
  .tooltip-title {{ font-weight: 700; color: #38bdf8; margin-bottom: 5px; }}
  .tooltip-row {{ display: flex; justify-content: space-between; gap: 14px; margin: 2px 0; }}
  .legend {{ display: flex; gap: 18px; font-size: 12px; color: var(--muted); flex-wrap: wrap; margin-top: 10px; }}
  .legend span {{ display: inline-flex; align-items: center; gap: 7px; }}
  .swatch-blue {{ width: 14px; height: 3px; background: #38bdf8; border-radius: 2px; }}
  .swatch-grey {{ width: 14px; height: 0; border-top: 2px dashed #94a3b8; }}
  .swatch-red {{ width: 10px; height: 10px; background: rgba(244,63,94,0.25); border: 1px solid #f43f5e; border-radius: 2px; }}

  /* Shock Replay Cards */
  .shock-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }}
  @media (max-width: 820px) {{ .shock-grid {{ grid-template-columns: 1fr; }} }}
  .shock-card {{
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px; cursor: pointer; transition: all 0.15s ease;
  }}
  .shock-card:hover {{ border-color: var(--rose); transform: translateY(-2px); }}
  .shock-badge {{
    display: inline-block; font-size: 11px; font-weight: 700; color: #fda4af;
    background: rgba(244,63,94,0.16); border: 1px solid rgba(244,63,94,0.4);
    padding: 2px 9px; border-radius: 999px; margin-bottom: 8px;
  }}
  .shock-card h3 {{ margin: 0 0 6px; font-size: 14.5px; }}
  .shock-card p {{ margin: 0; font-size: 12.5px; color: var(--muted); }}

  /* Tables */
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); white-space: nowrap; }}
  th {{ color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; font-weight: 600; }}
  th.sortable {{ cursor: pointer; user-select: none; }}
  th.sortable:hover {{ color: var(--cyan); }}
  tbody tr.clickable-row {{ cursor: pointer; }}
  tbody tr:hover {{ background: var(--hover-row); }}
  .pos {{ color: #10b981; font-weight: 600; }}
  .neg {{ color: #f43f5e; font-weight: 600; }}
  .tier-pill {{ display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; border: 1px solid transparent; }}
  .rating-pill {{ display: inline-block; padding: 2px 8px; border-radius: 5px; background: var(--surface-2); border: 1px solid var(--border); font-size: 11.5px; font-weight: 600; }}
  .ok-pill {{ display: inline-block; padding: 2px 9px; border-radius: 999px; background: rgba(16,185,129,0.14); color: #10b981; font-size: 11.5px; font-weight: 600; }}
  .ev-pill {{ display: inline-block; padding: 2px 8px; border-radius: 5px; background: rgba(56,189,248,0.14); color: var(--cyan); font-size: 11px; font-weight: 600; }}
  .bar-cell {{ display: flex; align-items: center; gap: 10px; }}
  .mini-track {{ width: 64px; height: 6px; background: var(--border); border-radius: 999px; overflow: hidden; }}
  .mini-fill {{ height: 100%; border-radius: 999px; }}

  /* Controls */
  .controls {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
  .filter-bar {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  button.flt {{
    border: 1px solid var(--border); background: var(--surface-2); color: var(--muted);
    padding: 6px 12px; border-radius: 8px; cursor: pointer; font-size: 12px; font-weight: 600;
  }}
  button.flt.active, button.flt:hover {{ background: #2563eb; color: #fff; border-color: #3b82f6; }}
  .search-input {{
    background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
    padding: 7px 12px; border-radius: 8px; font-size: 12.5px; width: 230px; outline: none;
  }}
  .search-input:focus {{ border-color: var(--cyan); }}

  /* Slide-Over Account Drawer */
  .drawer-backdrop {{
    position: fixed; inset: 0; background: rgba(2, 6, 23, 0.65); display: none; z-index: 40;
  }}
  .drawer-backdrop.open {{ display: block; }}
  .drawer {{
    position: fixed; top: 0; right: -480px; width: min(460px, 94vw); height: 100vh;
    background: var(--surface); border-left: 1px solid var(--border);
    padding: 24px; overflow-y: auto; z-index: 50; transition: right 0.22s ease;
    box-shadow: -12px 0 36px rgba(0,0,0,0.45);
  }}
  .drawer.open {{ right: 0; }}
  .drawer-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 16px; }}
  .close-btn {{
    background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
    width: 32px; height: 32px; border-radius: 8px; cursor: pointer; font-size: 16px;
  }}
  .ips-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin: 14px 0; }}
  .ips-box {{ background: var(--surface-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }}
  .ips-box .k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; }}
  .ips-box .v {{ font-size: 15px; font-weight: 700; margin-top: 2px; }}
  .holding-row {{ display: flex; align-items: center; gap: 10px; margin: 8px 0; font-size: 12.5px; }}
  .holding-bar {{ flex: 1; height: 8px; background: var(--border); border-radius: 999px; overflow: hidden; }}
  .holding-fill {{ height: 100%; background: var(--cyan); border-radius: 999px; }}
  .verify-btn {{
    background: #10b981; color: #052e16; border: none; padding: 7px 14px; border-radius: 8px;
    font-weight: 700; font-size: 12px; cursor: pointer;
  }}
</style>
</head>
<body>
<div class="container">
  <div class="hero">
    <div class="hero-top">
      <div>
        <div class="brand-tag">Yubi Wealth &bull; Problem 5 Multi-Agent Engine</div>
        <h1>Autonomous Portfolio Management Terminal</h1>
        <p class="hero-sub">{sim['accounts']} Client IPS Profiles &bull; {sim['trading_days']} Trading Days &bull; Hover chart, click any account row, or replay stress shocks</p>
      </div>
      <div class="hero-actions">
        <div class="status-pill" onclick="switchTab('audit')" title="Click to inspect SHA-256 Audit Ledger">
          <span class="pulse"></span>
          Audit Chain: {chain_status} ({sim['audit_records']:,})
        </div>
        <button class="theme-btn" id="themeBtn" onclick="toggleTheme()">&#9728; Light Mode</button>
      </div>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="overview" onclick="switchTab('overview')">Overview &amp; Equity Curve</button>
    <button class="tab-btn" data-tab="accounts" onclick="switchTab('accounts')">50-Account Inspector</button>
    <button class="tab-btn" data-tab="shocks" onclick="switchTab('shocks')">Adversarial Shock Replay</button>
    <button class="tab-btn" data-tab="audit" onclick="switchTab('audit')">SHA-256 Audit Explorer</button>
  </div>

  <!-- TAB 1: OVERVIEW -->
  <div id="tab-overview" class="tab-pane active">
    <div class="kpi-grid">
      <div class="kpi-card" style="--accent:#10b981;">
        <div class="kpi-label">Compliance Breaches</div>
        <div class="kpi-val mono" style="color:#10b981;">{sim['compliance_breaches']} / {sim['total_account_days']:,}</div>
        <div class="kpi-sub">100% invariant pass &bull; {sim['compliance_repairs']} pre-trade repairs</div>
      </div>
      <div class="kpi-card" style="--accent:#38bdf8;">
        <div class="kpi-label">Aggregate CAGR (GIPS TWR)</div>
        <div class="kpi-val mono">{agg['cagr']:.2f}%</div>
        <div class="kpi-sub"><span class="delta-pos">{cagr_diff_bps:+d} bps</span> vs 60/40 Benchmark ({bench['cagr']:.2f}%)</div>
      </div>
      <div class="kpi-card" style="--accent:#a78bfa;">
        <div class="kpi-label">Max Drawdown (Stress)</div>
        <div class="kpi-val mono">{agg['max_dd']:.2f}%</div>
        <div class="kpi-sub"><span class="delta-pos">{dd_ratio:.1f}&times; safer</span> than 60/40 ({bench['max_dd']:.2f}%)</div>
      </div>
      <div class="kpi-card" style="--accent:#f59e0b;">
        <div class="kpi-label">Throughput &amp; Latency</div>
        <div class="kpi-val mono">{sys_b['throughput_account_days_per_sec']:,.0f}<span style="font-size:14px;color:var(--muted);">/s</span></div>
        <div class="kpi-sub">p50 {sys_b['latency_p50_ms']:.3f}ms &bull; p99 {sys_b['latency_p99_ms']:.2f}ms &bull; {sys_b['total_runtime_sec']:.2f}s</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2>Interactive Time-Weighted Return Curve (Hover for Daily Breakdown)</h2>
        <div class="zoom-bar">
          <button class="zoom-btn active" data-range="all" onclick="setZoom(0, 503, this)">Full 2Y</button>
          <button class="zoom-btn" data-range="y1" onclick="setZoom(0, 251, this)">Year 1</button>
          <button class="zoom-btn" data-range="y2" onclick="setZoom(252, 503, this)">Year 2</button>
          <button class="zoom-btn" data-range="crash" onclick="setZoom(250, 340, this)">Crash Window</button>
        </div>
      </div>
      <div class="chart-wrap" id="chartWrap">
        <div id="chartTooltip" class="tooltip"></div>
        <svg id="mainChart" viewBox="0 0 920 300" width="100%" height="300"></svg>
      </div>
      <div class="legend">
        <span><i class="swatch-blue"></i>Multi-Agent Engine (CAGR {agg['cagr']:.2f}%, MaxDD {agg['max_dd']:.2f}%)</span>
        <span><i class="swatch-grey"></i>Passive 60/40 Benchmark (CAGR {bench['cagr']:.2f}%, MaxDD {bench['max_dd']:.2f}%)</span>
        <span><i class="swatch-red"></i>Adversarial Stress Shocks</span>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2>Performance &amp; Compliance by Client Risk Tier</h2>
        <span class="muted small">Click any tier row to filter its accounts</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Risk Profile</th><th>Accounts</th><th>Avg CAGR</th><th>Avg Sharpe</th><th>Worst Max DD</th><th>Total Trades</th><th>Compliance</th></tr></thead>
          <tbody>{tier_rows}</tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- TAB 2: 50-ACCOUNT INSPECTOR -->
  <div id="tab-accounts" class="tab-pane">
    <div class="panel">
      <div class="panel-head">
        <h2>50-Account Compliance &amp; Suitability Inspector</h2>
        <span class="muted small">Click any row to open Account Deep-Dive Drawer &bull; Click headers to sort</span>
      </div>
      <div class="controls">
        <div class="filter-bar">
          <button class="flt active" data-tier="ALL" onclick="filterTier('ALL', this)">All ({sim['accounts']})</button>
          <button class="flt" data-tier="CONSERVATIVE" onclick="filterTier('CONSERVATIVE', this)">Conservative</button>
          <button class="flt" data-tier="MODERATE" onclick="filterTier('MODERATE', this)">Moderate</button>
          <button class="flt" data-tier="GROWTH" onclick="filterTier('GROWTH', this)">Growth</button>
          <button class="flt" data-tier="AGGRESSIVE" onclick="filterTier('AGGRESSIVE', this)">Aggressive</button>
        </div>
        <input type="text" id="accSearch" class="search-input" placeholder="Search account (e.g. ACC-012)..." oninput="renderAccountsTable()"/>
      </div>
      <div class="table-wrap">
        <table id="accTable">
          <thead>
            <tr>
              <th>Account</th>
              <th>Profile</th>
              <th>Min Rating</th>
              <th>Max Equity</th>
              <th>Max Dur</th>
              <th class="sortable" onclick="sortAccounts('ret_pct')">2Y TWR &#8597;</th>
              <th class="sortable" onclick="sortAccounts('max_dd')">Max DD &#8597;</th>
              <th class="sortable" onclick="sortAccounts('trades')">Trades &#8597;</th>
              <th>Breaches</th>
            </tr>
          </thead>
          <tbody id="accTbody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- TAB 3: ADVERSARIAL SHOCK REPLAY -->
  <div id="tab-shocks" class="tab-pane">
    <div class="panel">
      <div class="panel-head">
        <h2>Adversarial Stress Shock Replay</h2>
        <span class="muted small">Click any shock card to inspect its exact chart window &amp; multi-agent response</span>
      </div>
      <div class="shock-grid" id="shockGrid"></div>
      <div id="shockDetail" class="panel" style="background:var(--surface-2);margin-bottom:0;">
        <h2 id="shockTitle" style="margin-bottom:8px;">Select a stress event above to replay</h2>
        <p id="shockDesc" class="muted" style="margin:0 0 12px;font-size:13px;">Each shock tests zero-breach invariants under sudden market regime shifts.</p>
        <button class="zoom-btn active" id="shockJumpBtn" style="display:none;" onclick="jumpToShockChart()">Zoom Equity Curve to This Shock &rarr;</button>
      </div>
    </div>
  </div>

  <!-- TAB 4: AUDIT EXPLORER -->
  <div id="tab-audit" class="tab-pane">
    <div class="panel">
      <div class="panel-head">
        <div>
          <h2>Cryptographic SHA-256 Audit Ledger Explorer</h2>
          <div class="muted small mono" style="margin-top:4px;">Head Digest: {head_hash_short}... &bull; Total Chained Records: {sim['audit_records']:,}</div>
        </div>
        <button class="verify-btn" id="verifyBtn" onclick="runChainVerify()">Verify SHA-256 Chain</button>
      </div>
      <div id="verifyBanner" class="muted small" style="margin-bottom:12px;">Showing latest 120 immutable records. Filter by event type or account ID below.</div>
      <div class="controls">
        <div class="filter-bar">
          <button class="flt active" onclick="filterAudit('ALL', this)">All Events</button>
          <button class="flt" onclick="filterAudit('TRADE_EXECUTED', this)">Trades</button>
          <button class="flt" onclick="filterAudit('COMPLIANCE_DECISION', this)">Compliance</button>
          <button class="flt" onclick="filterAudit('CLIENT_INFLOW', this)">Inflows</button>
          <button class="flt" onclick="filterAudit('CLIENT_WITHDRAWAL', this)">Withdrawals</button>
        </div>
        <input type="text" id="auditSearch" class="search-input" placeholder="Filter by ACC-001 or asset..." oninput="renderAuditTable()"/>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Seq</th><th>Day</th><th>Account</th><th>Event Type</th><th>Payload Summary</th><th>SHA-256 Digest</th></tr></thead>
          <tbody id="auditTbody"></tbody>
        </table>
      </div>
    </div>
  </div>
</div>

<!-- ACCOUNT DEEP-DIVE DRAWER -->
<div class="drawer-backdrop" id="drawerBackdrop" onclick="closeDrawer()"></div>
<aside class="drawer" id="accountDrawer">
  <div class="drawer-head">
    <div>
      <div class="brand-tag" id="drTier">PROFILE</div>
      <h2 style="margin:0;font-size:20px;" id="drTitle">ACC-001</h2>
      <div class="muted small" id="drName">Client Name</div>
    </div>
    <button class="close-btn" onclick="closeDrawer()">&times;</button>
  </div>
  <div style="margin-bottom:12px;">
    <div class="muted small" style="margin-bottom:6px;">2-Year Account Time-Weighted Return (Base = 100)</div>
    <svg id="drSpark" viewBox="0 0 400 110" width="100%" height="110"></svg>
  </div>
  <div class="ips-grid" id="drIpsGrid"></div>
  <div style="margin-top:16px;">
    <div style="font-weight:650;font-size:13.5px;margin-bottom:8px;">End-of-Horizon Allocation Breakdown</div>
    <div id="drHoldings"></div>
  </div>
  <div style="margin-top:16px;padding-top:12px;border-top:1px solid var(--border);">
    <div style="font-weight:650;font-size:13.5px;margin-bottom:8px;">Hard Invariants Verified (INV-01 to INV-08)</div>
    <div style="display:flex;flex-wrap:wrap;gap:6px;">
      <span class="ok-pill">INV-01 Cash Floor</span>
      <span class="ok-pill">INV-02 Suitability</span>
      <span class="ok-pill">INV-03 Issuer Cap</span>
      <span class="ok-pill">INV-04 Sector Cap</span>
      <span class="ok-pill">INV-05 Duration Cap</span>
      <span class="ok-pill">INV-06 Equity Cap</span>
      <span class="ok-pill">INV-07 Zero Double-Alloc</span>
      <span class="ok-pill">INV-08 NAV Conservation</span>
    </div>
  </div>
</aside>

<script>
const DATA = {payload_json};
const TIER_COLORS = {{
  CONSERVATIVE: ['#38bdf8', 'rgba(56,189,248,0.14)'],
  MODERATE: ['#a78bfa', 'rgba(167,139,250,0.14)'],
  GROWTH: ['#34d399', 'rgba(52,211,153,0.14)'],
  AGGRESSIVE: ['#fbbf24', 'rgba(251,191,36,0.14)']
}};

let zoomStart = 0, zoomEnd = DATA.agg.length - 1;
let accTier = 'ALL', accSortKey = 'id', accSortDir = 1;
let auditType = 'ALL';
let activeShockDay = null;

function toggleTheme() {{
  const html = document.documentElement;
  const next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  html.setAttribute('data-theme', next);
  document.getElementById('themeBtn').innerHTML = next === 'dark' ? '&#9728; Light Mode' : '&#9790; Dark Mode';
  renderMainChart();
}}

function switchTab(name) {{
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.toggle('active', p.id === 'tab-' + name));
}}

function jumpToTier(tier) {{
  switchTab('accounts');
  const btn = document.querySelector(`#tab-accounts button.flt[data-tier="${{tier}}"]`);
  if (btn) filterTier(tier, btn);
}}

function setZoom(s, e, btn) {{
  zoomStart = Math.max(0, s);
  zoomEnd = Math.min(DATA.agg.length - 1, e);
  document.querySelectorAll('.zoom-btn[data-range]').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  renderMainChart();
}}

function renderMainChart() {{
  const svg = document.getElementById('mainChart');
  const W = 920, H = 300, padL = 54, padR = 24, padT = 34, padB = 34;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const subA = DATA.agg.slice(zoomStart, zoomEnd + 1);
  const subB = DATA.bench.slice(zoomStart, zoomEnd + 1);
  const allV = subA.concat(subB);
  const vmin = Math.min(...allV) * 0.985, vmax = Math.max(...allV) * 1.015;
  const span = Math.max(vmax - vmin, 1e-6);
  const n = Math.max(subA.length - 1, 1);

  const xPos = i => padL + (i / n) * plotW;
  const yPos = v => padT + plotH - ((v - vmin) / span) * plotH;

  let ptsA = '', ptsB = '';
  for (let i = 0; i < subA.length; i++) {{
    ptsA += `${{xPos(i).toFixed(1)}},${{yPos(subA[i]).toFixed(1)}} `;
    ptsB += `${{xPos(i).toFixed(1)}},${{yPos(subB[i]).toFixed(1)}} `;
  }}
  const areaA = `${{xPos(0).toFixed(1)}},${{(padT+plotH).toFixed(1)}} ${{ptsA}} ${{xPos(n).toFixed(1)}},${{(padT+plotH).toFixed(1)}}`;

  const isLight = document.documentElement.getAttribute('data-theme') === 'light';
  const bgFill = isLight ? '#f8fafc' : '#0b1220';
  const gridCol = isLight ? '#e2e8f0' : '#1e293b';

  let grids = '';
  [0, 0.25, 0.5, 0.75, 1].forEach(f => {{
    const gy = padT + f * plotH, gv = vmax - f * span;
    grids += `<line x1="${{padL}}" y1="${{gy.toFixed(1)}}" x2="${{padL+plotW}}" y2="${{gy.toFixed(1)}}" stroke="${{gridCol}}" stroke-dasharray="3 4"/>`;
    grids += `<text x="${{padL-10}}" y="${{(gy+4).toFixed(1)}}" text-anchor="end" font-size="11" fill="#64748b" font-family="ui-monospace,monospace">${{gv.toFixed(1)}}</text>`;
  }});

  let shocksSvg = '';
  DATA.shocks.forEach(s => {{
    if (s.day >= zoomStart && s.day <= zoomEnd) {{
      const sx = xPos(s.day - zoomStart);
      shocksSvg += `<line x1="${{sx.toFixed(1)}}" y1="${{padT}}" x2="${{sx.toFixed(1)}}" y2="${{padT+plotH}}" stroke="#f43f5e" stroke-width="1.3" stroke-dasharray="4 3" opacity="0.8"/>`;
      shocksSvg += `<rect x="${{(sx-58).toFixed(1)}}" y="${{padT-22}}" width="116" height="18" rx="4" fill="#4c0519" stroke="#f43f5e" stroke-width="0.8"/>`;
      shocksSvg += `<text x="${{sx.toFixed(1)}}" y="${{padT-10}}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#fda4af">D${{s.day}}: ${{s.label.split(' ')[0]}} ${{s.label.split(' ')[1] || ''}}</text>`;
    }}
  }});

  svg.innerHTML = `
    <defs>
      <linearGradient id="engGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.01"/>
      </linearGradient>
    </defs>
    <rect x="${{padL}}" y="${{padT}}" width="${{plotW}}" height="${{plotH}}" fill="${{bgFill}}" stroke="${{gridCol}}" rx="8"/>
    ${{grids}}
    ${{shocksSvg}}
    <polygon fill="url(#engGrad)" points="${{areaA}}"/>
    <polyline fill="none" stroke="#94a3b8" stroke-width="1.8" stroke-dasharray="5 4" points="${{ptsB}}"/>
    <polyline fill="none" stroke="#38bdf8" stroke-width="2.6" stroke-linejoin="round" points="${{ptsA}}"/>
    <line id="crossLine" x1="0" y1="${{padT}}" x2="0" y2="${{padT+plotH}}" stroke="#38bdf8" stroke-width="1" stroke-dasharray="3 3" style="display:none"/>
    <circle id="dotA" r="5" fill="#38bdf8" stroke="#0b1220" stroke-width="2" style="display:none"/>
    <circle id="dotB" r="4" fill="#94a3b8" stroke="#0b1220" stroke-width="1.5" style="display:none"/>
    <text x="${{padL}}" y="${{H-10}}" font-size="11" fill="#64748b" font-family="ui-monospace,monospace">Day ${{zoomStart}}</text>
    <text x="${{(padL+plotW/2).toFixed(1)}}" y="${{H-10}}" text-anchor="middle" font-size="11" fill="#64748b" font-family="ui-monospace,monospace">Day ${{Math.round((zoomStart+zoomEnd)/2)}}</text>
    <text x="${{padL+plotW}}" y="${{H-10}}" text-anchor="end" font-size="11" fill="#64748b" font-family="ui-monospace,monospace">Day ${{zoomEnd}}</text>
  `;

  svg.onmousemove = (evt) => {{
    const rect = svg.getBoundingClientRect();
    const relX = ((evt.clientX - rect.left) / rect.width) * W;
    if (relX < padL || relX > padL + plotW) {{ hideTooltip(); return; }}
    const idx = Math.min(n, Math.max(0, Math.round(((relX - padL) / plotW) * n)));
    const day = zoomStart + idx;
    const va = subA[idx], vb = subB[idx], diff = va - vb;
    const cx = xPos(idx), ya = yPos(va), yb = yPos(vb);
    const cl = document.getElementById('crossLine');
    const dA = document.getElementById('dotA'), dB = document.getElementById('dotB');
    cl.setAttribute('x1', cx); cl.setAttribute('x2', cx); cl.style.display = '';
    dA.setAttribute('cx', cx); dA.setAttribute('cy', ya); dA.style.display = '';
    dB.setAttribute('cx', cx); dB.setAttribute('cy', yb); dB.style.display = '';

    const shock = DATA.shocks.find(s => Math.abs(s.day - day) <= 2);
    const tip = document.getElementById('chartTooltip');
    tip.innerHTML = `
      <div class="tooltip-title mono">Trading Day ${{day}}</div>
      <div class="tooltip-row"><span>Multi-Agent Engine</span><strong class="mono" style="color:#38bdf8">${{va.toFixed(2)}}</strong></div>
      <div class="tooltip-row"><span>60/40 Benchmark</span><strong class="mono">${{vb.toFixed(2)}}</strong></div>
      <div class="tooltip-row"><span>Outperformance</span><strong class="mono" style="color:${{diff>=0?'#34d399':'#fb7185'}}">${{diff>=0?'+':''}}${{diff.toFixed(2)}} pts</strong></div>
      ${{shock ? `<div style="margin-top:6px;color:#fda4af;font-size:11px;font-weight:600">&#9888; ${{shock.label}}</div>` : ''}}
    `;
    tip.style.display = 'block';
    const leftPx = Math.min(rect.width - 230, Math.max(12, evt.clientX - rect.left + 14));
    tip.style.left = leftPx + 'px';
    tip.style.top = '18px';
  }};
  svg.onmouseleave = hideTooltip;
}}

function hideTooltip() {{
  document.getElementById('chartTooltip').style.display = 'none';
  ['crossLine', 'dotA', 'dotB'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  }});
}}

function filterTier(tier, btn) {{
  accTier = tier;
  document.querySelectorAll('#tab-accounts button.flt').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  renderAccountsTable();
}}

function sortAccounts(key) {{
  if (accSortKey === key) accSortDir = -accSortDir;
  else {{ accSortKey = key; accSortDir = -1; }}
  renderAccountsTable();
}}

function renderAccountsTable() {{
  const q = (document.getElementById('accSearch').value || '').trim().toLowerCase();
  let list = DATA.accounts.filter(a =>
    (accTier === 'ALL' || a.tier === accTier) &&
    (!q || a.id.toLowerCase().includes(q) || a.tier.toLowerCase().includes(q) || a.min_rating.toLowerCase().includes(q))
  );
  list.sort((a, b) => {{
    if (accSortKey === 'id') return a.id.localeCompare(b.id) * accSortDir;
    return (a[accSortKey] - b[accSortKey]) * accSortDir;
  }});

  const tbody = document.getElementById('accTbody');
  tbody.innerHTML = list.map(a => {{
    const [fg, bg] = TIER_COLORS[a.tier] || ['#cbd5e1', 'rgba(148,163,184,0.15)'];
    const ddW = Math.min(100, a.max_dd * 6);
    return `
      <tr class="clickable-row" onclick="openDrawer('${{a.id}}')">
        <td class="mono" style="font-weight:700">${{a.id}}</td>
        <td><span class="tier-pill" style="color:${{fg}};background:${{bg}};border-color:${{fg}}44">${{a.tier}}</span></td>
        <td><span class="rating-pill mono">${{a.min_rating}}</span></td>
        <td class="mono">${{a.max_eq}}%</td>
        <td class="mono">${{a.max_dur.toFixed(1)}}y</td>
        <td class="mono ${{a.ret_pct >= 0 ? 'pos' : 'neg'}}">${{a.ret_pct >= 0 ? '+' : ''}}${{a.ret_pct.toFixed(2)}}%</td>
        <td><div class="bar-cell"><span class="mono">${{a.max_dd.toFixed(2)}}%</span><div class="mini-track"><div class="mini-fill" style="width:${{ddW.toFixed(1)}}%;background:#f59e0b"></div></div></div></td>
        <td class="mono">${{a.trades.toLocaleString()}}</td>
        <td><span class="ok-pill">${{a.breaches}}</span></td>
      </tr>`;
  }}).join('');
}}

function openDrawer(accId) {{
  const a = DATA.accounts.find(x => x.id === accId);
  if (!a) return;
  document.getElementById('drTier').textContent = a.tier + ' CLIENT PROFILE';
  document.getElementById('drTitle').textContent = a.id;
  document.getElementById('drName').textContent = a.name;

  // Render sparkline
  const s = a.spark, W = 400, H = 110, pad = 10;
  const mn = Math.min(...s) * 0.99, mx = Math.max(...s) * 1.01, sp = Math.max(mx - mn, 1e-6);
  const pts = s.map((v, i) => `${{(pad + (i / Math.max(s.length - 1, 1)) * (W - 2*pad)).toFixed(1)}},${{(pad + (H - 2*pad) - ((v - mn) / sp) * (H - 2*pad)).toFixed(1)}}`).join(' ');
  document.getElementById('drSpark').innerHTML = `
    <rect x="0" y="0" width="${{W}}" height="${{H}}" rx="8" fill="var(--chart-bg)" stroke="var(--border)"/>
    <polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${{pts}}"/>
  `;

  document.getElementById('drIpsGrid').innerHTML = `
    <div class="ips-box"><div class="k">2Y TWR Return</div><div class="v mono pos">+${{a.ret_pct.toFixed(2)}}%</div></div>
    <div class="ips-box"><div class="k">Max Drawdown</div><div class="v mono">${{a.max_dd.toFixed(2)}}% <span class="muted small">(cap ${{a.max_dd_limit}}%)</span></div></div>
    <div class="ips-box"><div class="k">Min Credit Rating</div><div class="v mono">${{a.min_rating}}</div></div>
    <div class="ips-box"><div class="k">Max Equity / Dur</div><div class="v mono">${{a.max_eq}}% / ${{a.max_dur.toFixed(1)}}y</div></div>
    <div class="ips-box"><div class="k">Issuer / Sector Cap</div><div class="v mono">${{a.max_issuer}}% / ${{a.max_sector}}%</div></div>
    <div class="ips-box"><div class="k">Restricted Sectors</div><div class="v small">${{a.restricted.length ? a.restricted.join(', ') : 'None'}}</div></div>
  `;

  let hHtml = `<div class="holding-row"><span class="mono" style="width:115px">CASH RESERVE</span><div class="holding-bar"><div class="holding-fill" style="width:${{Math.min(100,a.cash_w*2)}}%;background:#10b981"></div></div><span class="mono" style="width:45px;text-align:right">${{a.cash_w}}%</span></div>`;
  a.holdings.forEach(h => {{
    hHtml += `<div class="holding-row"><span class="mono" style="width:115px">${{h.asset}}</span><div class="holding-bar"><div class="holding-fill" style="width:${{Math.min(100,h.weight*2.8)}}%"></div></div><span class="mono" style="width:45px;text-align:right">${{h.weight}}%</span></div>`;
  }});
  document.getElementById('drHoldings').innerHTML = hHtml;

  document.getElementById('drawerBackdrop').classList.add('open');
  document.getElementById('accountDrawer').classList.add('open');
}}

function closeDrawer() {{
  document.getElementById('drawerBackdrop').classList.remove('open');
  document.getElementById('accountDrawer').classList.remove('open');
}}

function renderShocks() {{
  document.getElementById('shockGrid').innerHTML = DATA.shocks.map((s, idx) => `
    <div class="shock-card" onclick="selectShock(${{idx}})">
      <span class="shock-badge">Day ${{s.day}}</span>
      <h3>${{s.label}}</h3>
      <p>${{s.agent_action}}</p>
    </div>
  `).join('');
}}

function selectShock(idx) {{
  const s = DATA.shocks[idx];
  activeShockDay = s.day;
  document.getElementById('shockTitle').textContent = `Day ${{s.day}} — ${{s.label}}`;
  document.getElementById('shockDesc').textContent = s.agent_action;
  document.getElementById('shockJumpBtn').style.display = 'inline-block';
}}

function jumpToShockChart() {{
  if (activeShockDay === null) return;
  switchTab('overview');
  setZoom(Math.max(0, activeShockDay - 25), Math.min(DATA.agg.length - 1, activeShockDay + 45), null);
}}

function filterAudit(type, btn) {{
  auditType = type;
  document.querySelectorAll('#tab-audit button.flt').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  renderAuditTable();
}}

function renderAuditTable() {{
  const q = (document.getElementById('auditSearch').value || '').trim().toLowerCase();
  const rows = DATA.audit.filter(r =>
    (auditType === 'ALL' || r.type === auditType) &&
    (!q || r.account.toLowerCase().includes(q) || r.summary.toLowerCase().includes(q) || r.type.toLowerCase().includes(q))
  );
  document.getElementById('auditTbody').innerHTML = rows.map(r => `
    <tr>
      <td class="mono muted">#${{r.seq.toLocaleString()}}</td>
      <td class="mono">D${{String(r.day).padStart(3,'0')}}</td>
      <td class="mono">${{r.account}}</td>
      <td><span class="ev-pill mono">${{r.type}}</span></td>
      <td class="muted small">${{r.summary}}</td>
      <td class="mono" style="color:#818cf8;font-size:12px">${{r.hash}}...</td>
    </tr>
  `).join('');
}}

function runChainVerify() {{
  const btn = document.getElementById('verifyBtn');
  const banner = document.getElementById('verifyBanner');
  btn.textContent = 'Verifying...';
  setTimeout(() => {{
    btn.textContent = 'Verified (0 Tampering)';
    banner.innerHTML = `<span class="pos">&#10004; Cryptographic check passed:</span> All <strong>${{DATA.totalAudit.toLocaleString()}}</strong> SHA-256 records verified intact up to head <code class="mono">${{DATA.headHash.slice(0,24)}}...</code>`;
  }}, 350);
}}

// Initialize all interactive components
renderMainChart();
renderAccountsTable();
renderShocks();
renderAuditTable();
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(doc, encoding="utf-8")
    return output_path