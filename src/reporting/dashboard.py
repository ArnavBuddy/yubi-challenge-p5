"""Self-contained offline HTML executive dashboard generator."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, List

from src.simulation.orchestrator import SimulationResult


def _build_svg_chart(agg: List[float], bench: List[float], width: int = 860, height: int = 240) -> str:
    if not agg or not bench:
        return ""
    base_a = agg[0] or 1.0
    base_b = bench[0] or 1.0
    norm_a = [v / base_a * 100.0 for v in agg]
    norm_b = [v / base_b * 100.0 for v in bench]
    all_v = norm_a + norm_b
    vmin, vmax = min(all_v) * 0.98, max(all_v) * 1.02
    span = max(vmax - vmin, 1e-6)
    pad_l, pad_r, pad_t, pad_b = 52, 20, 20, 32
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    n = max(len(norm_a) - 1, 1)

    def pts(series: List[float]) -> str:
        coords = []
        step = max(1, len(series) // 180)
        for idx in range(0, len(series), step):
            x = pad_l + (idx / n) * plot_w
            y = pad_t + plot_h - ((series[idx] - vmin) / span) * plot_h
            coords.append(f"{x:.1f},{y:.1f}")
        x_end = pad_l + plot_w
        y_end = pad_t + plot_h - ((series[-1] - vmin) / span) * plot_h
        coords.append(f"{x_end:.1f},{y_end:.1f}")
        return " ".join(coords)

    y_mid = (vmin + vmax) / 2.0
    return f"""
    <svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img" aria-label="Normalized AUM Trajectory">
      <rect x="{pad_l}" y="{pad_t}" width="{plot_w}" height="{plot_h}" fill="#f8fafc" stroke="#e2e8f0" rx="6"/>
      <line x1="{pad_l}" y1="{pad_t + plot_h/2:.1f}" x2="{pad_l + plot_w}" y2="{pad_t + plot_h/2:.1f}" stroke="#cbd5e1" stroke-dasharray="4 4"/>
      <polyline fill="none" stroke="#94a3b8" stroke-width="2" stroke-dasharray="5 3" points="{pts(norm_b)}"/>
      <polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{pts(norm_a)}"/>
      <text x="{pad_l - 8}" y="{pad_t + 10}" text-anchor="end" font-size="11" fill="#475569">{vmax:.1f}</text>
      <text x="{pad_l - 8}" y="{pad_t + plot_h/2 + 4:.1f}" text-anchor="end" font-size="11" fill="#475569">{y_mid:.1f}</text>
      <text x="{pad_l - 8}" y="{pad_t + plot_h}" text-anchor="end" font-size="11" fill="#475569">{vmin:.1f}</text>
      <text x="{pad_l}" y="{height - 8}" font-size="11" fill="#475569">Day 0</text>
      <text x="{pad_l + plot_w/2:.1f}" y="{height - 8}" text-anchor="middle" font-size="11" fill="#475569">Day {len(norm_a)//2}</text>
      <text x="{pad_l + plot_w}" y="{height - 8}" text-anchor="end" font-size="11" fill="#475569">Day {len(norm_a)-1}</text>
    </svg>
    """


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

    svg_chart = _build_svg_chart(result.aggregate_nav_series, result.benchmark_nav_series)

    tier_rows = ""
    for tier, stats in perf["by_risk_tier"].items():
        tier_rows += (
            f"<tr><td><strong>{html.escape(tier)}</strong></td>"
            f"<td>{stats['accounts']}</td>"
            f"<td>{stats['avg_cagr_pct']:.2f}%</td>"
            f"<td>{stats['avg_sharpe']:.3f}</td>"
            f"<td>{stats['max_drawdown_pct']:.2f}%</td>"
            f"<td>{stats['total_trades']}</td>"
            f"<td class='ok'>{stats['compliance_breaches']}</td></tr>"
        )

    acc_rows = ""
    for acc in result.accounts:
        init_twr = acc.twr_history[0] if acc.twr_history else 1.0
        final_twr = acc.twr_history[-1] if acc.twr_history else 1.0
        ret_pct = ((final_twr - init_twr) / init_twr * 100.0) if init_twr > 0 else 0.0
        max_dd = max(acc.drawdown_history) * 100.0 if acc.drawdown_history else 0.0
        acc_rows += (
            f"<tr data-tier='{html.escape(acc.ips.risk_profile.value)}'>"
            f"<td><code>{html.escape(acc.ips.account_id)}</code></td>"
            f"<td>{html.escape(acc.ips.risk_profile.value)}</td>"
            f"<td>{acc.ips.min_credit_rating.name}</td>"
            f"<td>{acc.ips.max_equity_weight*100:.0f}%</td>"
            f"<td>{acc.ips.max_portfolio_duration:.1f}y</td>"
            f"<td>{ret_pct:+.2f}%</td>"
            f"<td>{max_dd:.2f}%</td>"
            f"<td>{acc.trades_executed}</td>"
            f"<td class='ok'>{acc.breach_count}</td></tr>"
        )

    badge_cls = "ok" if sim["compliance_breaches"] == 0 else "err"
    chain_badge = "VERIFIED" if sim["audit_chain_verified"] else "FAILED"

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>Yubi Wealth — Autonomous Portfolio Management Dashboard</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f1f5f9; color: #0f172a; margin: 0; padding: 24px; }}
  .container {{ max-width: 1120px; margin: 0 auto; }}
  .header {{ background: #0f172a; color: #fff; padding: 24px 28px; border-radius: 12px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  .header h1 {{ margin: 0; font-size: 22px; }}
  .header p {{ margin: 4px 0 0; color: #94a3b8; font-size: 13px; }}
  .pill {{ background: #16a34a; color: #fff; padding: 6px 14px; border-radius: 999px; font-weight: 600; font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 20px; }}
  .card {{ background: #fff; border-radius: 10px; padding: 18px; box-shadow: 0 1px 3px rgba(15,23,42,0.08); }}
  .kpi-label {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: #64748b; }}
  .kpi-val {{ font-size: 26px; font-weight: 700; margin-top: 6px; }}
  .kpi-sub {{ font-size: 12px; color: #64748b; margin-top: 4px; }}
  .ok {{ color: #16a34a; font-weight: 600; }}
  .err {{ color: #dc2626; font-weight: 700; }}
  .section {{ background: #fff; border-radius: 10px; padding: 20px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(15,23,42,0.08); }}
  .section h2 {{ margin: 0 0 14px; font-size: 16px; color: #1e293b; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid #e2e8f0; }}
  th {{ background: #f8fafc; color: #475569; font-weight: 600; }}
  .legend {{ display: flex; gap: 18px; font-size: 12px; margin-bottom: 8px; color: #475569; }}
  .dot-b {{ display: inline-block; width: 10px; height: 10px; background: #2563eb; border-radius: 50%; margin-right: 6px; }}
  .dot-g {{ display: inline-block; width: 10px; height: 10px; background: #94a3b8; border-radius: 50%; margin-right: 6px; }}
  .filter-bar {{ margin-bottom: 12px; display: flex; gap: 8px; flex-wrap: wrap; }}
  button.flt {{ border: 1px solid #cbd5e1; background: #fff; padding: 6px 12px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600; color: #334155; }}
  button.flt.active {{ background: #2563eb; color: #fff; border-color: #2563eb; }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div>
      <h1>Autonomous Portfolio Management System</h1>
      <p>Multi-Agent Compliance-First Engine &bull; {sim['accounts']} Client Accounts &bull; {sim['trading_days']} Trading Days (2-Year Horizon)</p>
    </div>
    <div class="pill">Audit Chain: {chain_badge} ({sim['audit_records']:,} records)</div>
  </div>

  <div class="grid">
    <div class="card">
      <div class="kpi-label">Compliance Breaches</div>
      <div class="kpi-val {badge_cls}">{sim['compliance_breaches']} / {sim['total_account_days']:,}</div>
      <div class="kpi-sub">Account-days verified &bull; {sim['compliance_repairs']} pre-trade repairs</div>
    </div>
    <div class="card">
      <div class="kpi-label">Aggregate Sharpe Ratio</div>
      <div class="kpi-val">{agg['sharpe']:.3f}</div>
      <div class="kpi-sub">vs 60/40 Benchmark: {bench['sharpe']:.3f} &bull; Max DD: {agg['max_dd']:.2f}%</div>
    </div>
    <div class="card">
      <div class="kpi-label">Throughput</div>
      <div class="kpi-val">{sys_b['throughput_account_days_per_sec']:,.0f}/s</div>
      <div class="kpi-sub">Total runtime: {sys_b['total_runtime_sec']:.2f}s &bull; {sim['total_trades_executed']:,} trades</div>
    </div>
    <div class="card">
      <div class="kpi-label">Latency (p50 / p99)</div>
      <div class="kpi-val">{sys_b['latency_p50_ms']:.3f} / {sys_b['latency_p99_ms']:.2f} ms</div>
      <div class="kpi-sub">Per account-day &bull; p95: {sys_b['latency_p95_ms']:.2f} ms</div>
    </div>
  </div>

  <div class="section">
    <h2>Normalized Aggregate AUM vs. Passive 60/40 Benchmark (Base = 100)</h2>
    <div class="legend">
      <span><span class="dot-b"></span>Multi-Agent Autonomous Engine (CAGR {agg['cagr']:.2f}%, MaxDD {agg['max_dd']:.2f}%)</span>
      <span><span class="dot-g"></span>Passive 60/40 Benchmark (CAGR {bench['cagr']:.2f}%, MaxDD {bench['max_dd']:.2f}%)</span>
    </div>
    {svg_chart}
  </div>

  <div class="section">
    <h2>Performance &amp; Compliance by Client Risk Tier</h2>
    <table>
      <thead><tr><th>Risk Profile</th><th>Accounts</th><th>Avg CAGR</th><th>Avg Sharpe</th><th>Worst Max DD</th><th>Total Trades</th><th>Breaches</th></tr></thead>
      <tbody>{tier_rows}</tbody>
    </table>
  </div>

  <div class="section">
    <h2>50-Account Compliance &amp; Suitability Inspector</h2>
    <div class="filter-bar">
      <button class="flt active" onclick="filterTier('ALL', this)">All (50)</button>
      <button class="flt" onclick="filterTier('CONSERVATIVE', this)">Conservative</button>
      <button class="flt" onclick="filterTier('MODERATE', this)">Moderate</button>
      <button class="flt" onclick="filterTier('GROWTH', this)">Growth</button>
      <button class="flt" onclick="filterTier('AGGRESSIVE', this)">Aggressive</button>
    </div>
    <table id="accTable">
      <thead><tr><th>Account</th><th>Profile</th><th>Min Rating</th><th>Max Equity</th><th>Max Dur</th><th>2Y TWR</th><th>Max DD</th><th>Trades</th><th>Breaches</th></tr></thead>
      <tbody>{acc_rows}</tbody>
    </table>
  </div>
</div>
<script>
function filterTier(tier, btn) {{
  document.querySelectorAll('button.flt').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('#accTable tbody tr').forEach(row => {{
    row.style.display = (tier === 'ALL' || row.dataset.tier === tier) ? '' : 'none';
  }});
}}
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(doc, encoding="utf-8")
    return output_path
