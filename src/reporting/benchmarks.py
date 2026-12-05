"""Quantitative performance and systems benchmarking utilities."""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np

from src.models.domain import RiskProfile
from src.simulation.orchestrator import SimulationResult

RISK_FREE_RATE = 0.065  # 6.5% annualized sovereign T-bill benchmark


def _series_metrics(nav_series: List[float], rf: float = RISK_FREE_RATE) -> Dict[str, float]:
    arr = np.asarray(nav_series, dtype=np.float64)
    if len(arr) < 2 or arr[0] <= 0:
        return {"cagr": 0.0, "vol": 0.0, "sharpe": 0.0, "sortino": 0.0, "max_dd": 0.0}

    rets = np.diff(arr) / np.maximum(arr[:-1], 1e-9)
    years = max(len(rets) / 252.0, 1e-6)
    cagr = float((arr[-1] / arr[0]) ** (1.0 / years) - 1.0)
    vol = float(np.std(rets, ddof=1) * np.sqrt(252.0)) if len(rets) > 1 else 0.0
    ann_ret = float(np.mean(rets) * 252.0)
    sharpe = (ann_ret - rf) / vol if vol > 1e-9 else 0.0

    downside = rets[rets < 0.0]
    down_vol = float(np.std(downside, ddof=1) * np.sqrt(252.0)) if len(downside) > 1 else 1e-9
    sortino = (ann_ret - rf) / down_vol if down_vol > 1e-9 else 0.0

    peaks = np.maximum.accumulate(arr)
    dds = (peaks - arr) / np.maximum(peaks, 1e-9)
    max_dd = float(np.max(dds))

    return {
        "cagr": round(cagr * 100.0, 2),
        "vol": round(vol * 100.0, 2),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "max_dd": round(max_dd * 100.0, 2),
    }


def compute_summary_metrics(result: SimulationResult) -> Dict[str, Any]:
    lat = np.asarray(result.account_day_latencies_ms, dtype=np.float64)
    throughput = (
        result.total_account_days / result.total_runtime_seconds
        if result.total_runtime_seconds > 0
        else 0.0
    )

    agg_metrics = _series_metrics(result.aggregate_nav_series)
    bench_metrics = _series_metrics(result.benchmark_nav_series)

    tier_summary: Dict[str, Dict[str, Any]] = {}
    for profile in RiskProfile:
        accs = [a for a in result.accounts if a.ips.risk_profile == profile]
        if not accs:
            continue
        sharpes = []
        cagrs = []
        max_dds = []
        breaches = 0
        trades = 0
        for a in accs:
            m = _series_metrics(a.twr_history)
            sharpes.append(m["sharpe"])
            cagrs.append(m["cagr"])
            max_dds.append(max(a.drawdown_history) * 100.0 if a.drawdown_history else 0.0)
            breaches += a.breach_count
            trades += a.trades_executed
        tier_summary[profile.value] = {
            "accounts": len(accs),
            "avg_cagr_pct": round(float(np.mean(cagrs)), 2),
            "avg_sharpe": round(float(np.mean(sharpes)), 3),
            "max_drawdown_pct": round(float(np.max(max_dds)), 2),
            "total_trades": trades,
            "compliance_breaches": breaches,
        }

    return {
        "simulation": {
            "accounts": len(result.accounts),
            "trading_days": len(result.snapshots),
            "total_account_days": result.total_account_days,
            "total_trades_executed": result.total_trades_executed,
            "compliance_breaches": result.total_compliance_breaches,
            "compliance_repairs": result.total_compliance_repairs,
            "compliance_rejections": result.total_compliance_rejections,
            "shock_events_handled": [{"day": d, "event": e} for d, e in result.shock_events_handled],
            "audit_records": len(result.ledger),
            "audit_chain_verified": result.ledger_verified,
            "audit_head_hash": result.ledger.head_hash,
        },
        "performance": {
            "aggregate_portfolio": agg_metrics,
            "benchmark_60_40": bench_metrics,
            "by_risk_tier": tier_summary,
        },
        "systems_benchmark": {
            "total_runtime_sec": round(result.total_runtime_seconds, 3),
            "throughput_account_days_per_sec": round(throughput, 1),
            "latency_p50_ms": round(float(np.percentile(lat, 50)), 4),
            "latency_p95_ms": round(float(np.percentile(lat, 95)), 4),
            "latency_p99_ms": round(float(np.percentile(lat, 99)), 4),
            "latency_max_ms": round(float(np.max(lat)), 4),
        },
    }
