"""One-command CLI entrypoint for the Autonomous Portfolio Management System."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.reporting.benchmarks import compute_summary_metrics
from src.reporting.dashboard import generate_dashboard_html
from src.simulation.market_engine import MarketSimulationEngine
from src.simulation.orchestrator import MultiAgentOrchestrator
from src.simulation.universe import build_default_universe, generate_client_accounts


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Yubi Wealth Autonomous Portfolio Management System (50 accounts x 2-year horizon)"
    )
    parser.add_argument("--accounts", type=int, default=50, help="Number of distinct client accounts (default: 50)")
    parser.add_argument("--days", type=int, default=504, help="Trading days to simulate (default: 504 = 2 years)")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42)")
    parser.add_argument("--no-shocks", action="store_true", help="Disable adversarial market shocks")
    parser.add_argument("--output-dir", type=str, default="output", help="Directory for metrics.json and dashboard.html")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    assets = build_default_universe()
    accounts = generate_client_accounts(num_accounts=args.accounts, seed=args.seed)

    market = MarketSimulationEngine(
        assets=assets,
        days=args.days,
        seed=args.seed,
        enable_adversarial_shocks=not args.no_shocks,
    )
    snapshots = market.generate_snapshots()
    cashflows = market.generate_client_cashflows([a.ips.account_id for a in accounts], days=args.days)

    orchestrator = MultiAgentOrchestrator(
        assets=assets,
        accounts=accounts,
        snapshots=snapshots,
        cashflow_events=cashflows,
    )
    result = orchestrator.run()
    metrics = compute_summary_metrics(result)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    dash_path = generate_dashboard_html(result, metrics, out_dir / "dashboard.html")

    sim = metrics["simulation"]
    sys_b = metrics["systems_benchmark"]
    agg = metrics["performance"]["aggregate_portfolio"]
    bench = metrics["performance"]["benchmark_60_40"]

    print("=" * 72)
    print("  YUBI ENGINEERING CHALLENGE - AUTONOMOUS PORTFOLIO MANAGEMENT SYSTEM")
    print("=" * 72)
    print(f"  Accounts Managed     : {sim['accounts']} heterogeneous client IPS profiles")
    print(f"  Simulation Horizon   : {sim['trading_days']} trading days ({sim['total_account_days']:,} account-days)")
    print(f"  Compliance Breaches  : {sim['compliance_breaches']} (Pre-trade repairs: {sim['compliance_repairs']})")
    print(f"  Trades Executed      : {sim['total_trades_executed']:,}")
    print(f"  Audit Ledger Chain   : {'VERIFIED' if sim['audit_chain_verified'] else 'FAILED'} ({sim['audit_records']:,} SHA-256 records)")
    print(f"  Aggregate Portfolio  : CAGR={agg['cagr']:.2f}% | Sharpe={agg['sharpe']:.3f} | Sortino={agg['sortino']:.3f} | MaxDD={agg['max_dd']:.2f}%")
    print(f"  60/40 Benchmark      : CAGR={bench['cagr']:.2f}% | Sharpe={bench['sharpe']:.3f} | Sortino={bench['sortino']:.3f} | MaxDD={bench['max_dd']:.2f}%")
    print(f"  Runtime & Throughput : {sys_b['total_runtime_sec']:.2f}s ({sys_b['throughput_account_days_per_sec']:,.0f} account-days/sec)")
    print(f"  Latency Percentiles  : p50={sys_b['latency_p50_ms']:.4f}ms | p95={sys_b['latency_p95_ms']:.3f}ms | p99={sys_b['latency_p99_ms']:.3f}ms")
    print(f"  Outputs Written      : {metrics_path} & {dash_path}")
    print("=" * 72)

    if result.total_compliance_breaches > 0:
        print("ERROR: Compliance breaches detected:", file=sys.stderr)
        for detail in result.breach_details[:10]:
            print(f"  - {detail}", file=sys.stderr)
        return 1
    if not result.ledger_verified:
        print(f"ERROR: Audit ledger integrity failed: {result.ledger_verification_msg}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
