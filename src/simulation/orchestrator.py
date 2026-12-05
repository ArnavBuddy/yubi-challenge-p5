"""Multi-Agent Simulation Orchestrator.

Coordinates all 5 autonomous agents across 50 client accounts over a 2-year (504-day)
horizon, handling exogenous client cashflows, global liquidity pools, end-of-day
compliance audits, and latency instrumentation.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN
from typing import Dict, List, Optional, Tuple

import numpy as np

from src.agents.compliance import ComplianceGatekeeperAgent
from src.agents.execution import ExecutionLedgerAgent
from src.agents.market_regime import MarketRegimeAgent
from src.agents.optimizer import PortfolioOptimizerAgent
from src.agents.suitability import SuitabilityAgent
from src.models.domain import (
    AccountState,
    Asset,
    MarketSnapshot,
    OrderSide,
    ProposedOrder,
    QUANT_MONEY,
    QUANT_UNITS,
    ZERO,
)
from src.models.ledger import ImmutableAuditLedger


@dataclass
class SimulationResult:
    accounts: List[AccountState]
    snapshots: List[MarketSnapshot]
    ledger: ImmutableAuditLedger
    total_account_days: int
    total_compliance_breaches: int
    total_trades_executed: int
    total_compliance_repairs: int
    total_compliance_rejections: int
    shock_events_handled: List[Tuple[int, str]]
    account_day_latencies_ms: List[float]
    total_runtime_seconds: float
    aggregate_nav_series: List[float]
    benchmark_nav_series: List[float]
    ledger_verified: bool
    ledger_verification_msg: str
    breach_details: List[str] = field(default_factory=list)


class MultiAgentOrchestrator:
    """Runs the 5-agent closed-loop portfolio management pipeline deterministically."""

    def __init__(
        self,
        assets: List[Asset],
        accounts: List[AccountState],
        snapshots: List[MarketSnapshot],
        cashflow_events: Optional[Dict[Tuple[int, str], float]] = None,
    ) -> None:
        self.assets = assets
        self.asset_map = {a.asset_id: a for a in assets}
        self.accounts = accounts
        self.snapshots = snapshots
        self.cashflow_events = cashflow_events or {}

        self.ledger = ImmutableAuditLedger()
        self.market_agent = MarketRegimeAgent(assets)
        self.suitability_agent = SuitabilityAgent(assets)
        self.optimizer_agent = PortfolioOptimizerAgent(assets)
        self.compliance_agent = ComplianceGatekeeperAgent(assets)
        self.execution_agent = ExecutionLedgerAgent(assets, self.ledger)

    def _fund_withdrawal_if_needed(
        self,
        account: AccountState,
        withdrawal_amount: Decimal,
        snapshot: MarketSnapshot,
        envelope,
        remaining_liquidity: Dict[str, Decimal],
    ) -> Decimal:
        """Liquidates holdings pro-rata BEFORE disbursing cash so cash never breaches INV-01."""
        nav = account.nav(snapshot.prices)
        target_post_nav = max(ZERO, nav - withdrawal_amount)
        min_cash_after = (Decimal(str(envelope.effective_min_cash)) * target_post_nav).quantize(
            QUANT_MONEY, rounding=ROUND_HALF_EVEN
        )
        shortfall = (withdrawal_amount + min_cash_after) - account.cash
        if shortfall <= ZERO:
            return withdrawal_amount

        # Build pro-rata SELL orders to raise required cash (+0.5% tx cost buffer)
        target_raise = shortfall * Decimal("1.005")
        mv = account.market_value(snapshot.prices)
        if mv <= ZERO:
            return min(withdrawal_amount, max(ZERO, account.cash - min_cash_after))

        sell_orders: List[ProposedOrder] = []
        seq = 0
        for aid, units in sorted(account.holdings.items()):
            if units <= ZERO:
                continue
            pos_val = units * snapshot.prices[aid]
            share = pos_val / mv
            sell_val = target_raise * share
            sell_units = min(
                units,
                (sell_val / snapshot.prices[aid]).quantize(QUANT_UNITS, rounding=ROUND_DOWN),
            )
            if sell_units > ZERO:
                seq += 1
                sell_orders.append(
                    ProposedOrder(
                        idempotency_key=f"D{snapshot.day:04d}-{account.ips.account_id}-WDR-{seq:03d}",
                        day=snapshot.day,
                        account_id=account.ips.account_id,
                        asset_id=aid,
                        side=OrderSide.SELL,
                        units=sell_units,
                        limit_price=snapshot.prices[aid],
                        reason="WITHDRAWAL_LIQUIDITY_RAISE",
                    )
                )

        if sell_orders:
            approved, decision = self.compliance_agent.verify_and_repair(
                account, sell_orders, snapshot, envelope, remaining_liquidity
            )
            self.execution_agent.execute_batch(
                account, approved, decision, snapshot, remaining_liquidity
            )

        max_safe_withdrawal = max(ZERO, account.cash - min_cash_after)
        return min(withdrawal_amount, max_safe_withdrawal).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)

    def run(self) -> SimulationResult:
        t_start = time.perf_counter()

        total_account_days = 0
        total_breaches = 0
        total_trades = 0
        total_repairs = 0
        total_rejections = 0
        breach_details: List[str] = []
        shock_events_handled: List[Tuple[int, str]] = []
        latencies_ms: List[float] = []
        aggregate_nav_series: List[float] = []

        # Track a passive 60/40 (EQ_LARGE / GSEC_5Y) benchmark and exact TWR aggregate index (base=100.0)
        bench_nav = 100.0
        agg_twr_index = 100.0
        benchmark_nav_series: List[float] = []
        prev_eod_navs: Dict[str, float] = {acc.ips.account_id: float(acc.cash) for acc in self.accounts}

        for snapshot in self.snapshots:
            for ev in snapshot.shock_events:
                shock_events_handled.append((snapshot.day, ev))

            # Daily global market liquidity pool (shared across all 50 accounts -> zero double-allocation)
            remaining_liquidity: Dict[str, Decimal] = {
                a.asset_id: a.daily_liquidity_cap for a in self.assets
            }

            # Agent 1: Observe live market regime & ratings
            regime_signal = self.market_agent.observe(snapshot)

            # Update passive 60/40 benchmark
            if snapshot.day > 0:
                r_eq = snapshot.returns.get("EQ_LARGE", 0.0)
                r_fi = snapshot.returns.get("GSEC_5Y", 0.0)
                bench_nav *= 1.0 + (0.60 * r_eq + 0.40 * r_fi)
            benchmark_nav_series.append(bench_nav)

            day_prev_total = 0.0
            day_weighted_ret_num = 0.0

            for account in self.accounts:
                t0 = time.perf_counter_ns()
                total_account_days += 1
                acc_id = account.ips.account_id

                # Start-of-day NAV (reflects overnight market move, prior to today's cashflows/trades)
                nav_sod = float(account.nav(snapshot.prices))
                prev_nav = prev_eod_navs[acc_id]
                r_mkt = (nav_sod - prev_nav) / prev_nav if (snapshot.day > 0 and prev_nav > 0) else 0.0

                # Agent 2: Compute dynamic suitability envelope
                envelope = self.suitability_agent.evaluate(account, snapshot, regime_signal)

                # Handle exogenous client cashflows safely
                force_rebalance = snapshot.day == 0
                net_cf_float = 0.0
                cf_frac = self.cashflow_events.get((snapshot.day, acc_id))
                if cf_frac is not None:
                    nav_now = account.nav(snapshot.prices)
                    cf_amt = (nav_now * Decimal(str(abs(cf_frac)))).quantize(
                        QUANT_MONEY, rounding=ROUND_HALF_EVEN
                    )
                    if cf_frac > 0:
                        account.cash = (account.cash + cf_amt).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
                        account.cumulative_inflows += cf_amt
                        account.high_water_mark += cf_amt
                        net_cf_float = float(cf_amt)
                        force_rebalance = True
                        self.ledger.append(
                            snapshot.day, acc_id, "CLIENT_INFLOW", {"amount": str(cf_amt)}
                        )
                    elif cf_frac < 0 and cf_amt > ZERO:
                        actual_wdr = self._fund_withdrawal_if_needed(
                            account, cf_amt, snapshot, envelope, remaining_liquidity
                        )
                        account.cash = (account.cash - actual_wdr).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
                        account.cumulative_outflows += actual_wdr
                        account.high_water_mark = max(ZERO, account.high_water_mark - actual_wdr)
                        net_cf_float = -float(actual_wdr)
                        force_rebalance = True
                        self.ledger.append(
                            snapshot.day, acc_id, "CLIENT_WITHDRAWAL", {"requested": str(cf_amt), "disbursed": str(actual_wdr)}
                        )

                # Agent 3: Propose IPS-constrained orders
                proposed = self.optimizer_agent.propose_orders(
                    account, snapshot, envelope, regime_signal, force_rebalance=force_rebalance
                )

                # Agent 4: Zero-trust compliance verification & deterministic repair
                if proposed or envelope.mandatory_liquidations:
                    approved, decision = self.compliance_agent.verify_and_repair(
                        account, proposed, snapshot, envelope, remaining_liquidity
                    )
                    if decision.status.value == "REPAIRED":
                        total_repairs += 1
                    elif decision.status.value == "REJECTED":
                        total_rejections += 1

                    # Agent 5: Execute trades & write immutable audit log
                    trades = self.execution_agent.execute_batch(
                        account, approved, decision, snapshot, remaining_liquidity
                    )
                    total_trades += len(trades)

                # Post-trade End-of-Day Compliance Audit
                violations = self.compliance_agent.audit_end_of_day(account, snapshot, envelope)
                if violations:
                    account.breach_count += len(violations)
                    total_breaches += len(violations)
                    for v in violations:
                        breach_details.append(f"Day {snapshot.day} {acc_id}: {v}")

                # Record exact daily Time-Weighted Return (TWR) — eliminates cashflow distortion
                nav_eod = account.nav(snapshot.prices)
                nav_eod_f = float(nav_eod)
                nav_after_cf = nav_sod + net_cf_float
                r_tx = (nav_eod_f - nav_after_cf) / nav_after_cf if nav_after_cf > 0 else 0.0
                day_twr_ret = (1.0 + r_mkt) * (1.0 + r_tx) - 1.0
                account.twr_index *= (1.0 + day_twr_ret)
                if account.twr_index > account.twr_high_water_mark:
                    account.twr_high_water_mark = account.twr_index
                dd_eod = (
                    (account.twr_high_water_mark - account.twr_index) / account.twr_high_water_mark
                    if account.twr_high_water_mark > 0
                    else 0.0
                )

                if nav_eod > account.high_water_mark:
                    account.high_water_mark = nav_eod
                account.nav_history.append(nav_eod_f)
                account.twr_history.append(account.twr_index)
                account.drawdown_history.append(max(0.0, dd_eod))

                day_prev_total += prev_nav
                day_weighted_ret_num += prev_nav * day_twr_ret
                prev_eod_navs[acc_id] = nav_eod_f

                latencies_ms.append((time.perf_counter_ns() - t0) / 1e6)

            if snapshot.day > 0 and day_prev_total > 0:
                agg_twr_index *= (1.0 + day_weighted_ret_num / day_prev_total)
            aggregate_nav_series.append(agg_twr_index)

        total_runtime = time.perf_counter() - t_start
        verified, msg = self.ledger.verify_integrity()

        return SimulationResult(
            accounts=self.accounts,
            snapshots=self.snapshots,
            ledger=self.ledger,
            total_account_days=total_account_days,
            total_compliance_breaches=total_breaches,
            total_trades_executed=total_trades,
            total_compliance_repairs=total_repairs,
            total_compliance_rejections=total_rejections,
            shock_events_handled=shock_events_handled,
            account_day_latencies_ms=latencies_ms,
            total_runtime_seconds=total_runtime,
            aggregate_nav_series=aggregate_nav_series,
            benchmark_nav_series=benchmark_nav_series,
            ledger_verified=verified,
            ledger_verification_msg=msg,
            breach_details=breach_details,
        )
