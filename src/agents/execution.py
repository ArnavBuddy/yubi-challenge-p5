"""Agent 5: Execution & Immutable Audit Ledger Agent.

Executes compliance-approved orders in strict SELL-before-BUY sequence, enforces
global daily liquidity caps (zero double-allocation), verifies exact Decimal NAV
conservation (INV-08), and writes every event to the SHA-256 hash-chained ledger.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN
from typing import Dict, List

from src.agents.compliance import BROKERAGE_BPS
from src.models.domain import (
    AccountState,
    Asset,
    ComplianceDecision,
    ExecutedTrade,
    MarketSnapshot,
    OrderSide,
    ProposedOrder,
    QUANT_MONEY,
    ZERO,
)
from src.models.ledger import ImmutableAuditLedger


class ExecutionLedgerAgent:
    """Deterministic execution engine with exact accounting conservation and cryptographic audit trail."""

    def __init__(self, assets: List[Asset], ledger: ImmutableAuditLedger) -> None:
        self.asset_map: Dict[str, Asset] = {a.asset_id: a for a in assets}
        self.ledger = ledger

    def execute_batch(
        self,
        account: AccountState,
        approved_orders: List[ProposedOrder],
        decision: ComplianceDecision,
        snapshot: MarketSnapshot,
        remaining_daily_liquidity: Dict[str, Decimal],
    ) -> List[ExecutedTrade]:
        if decision.original_order_count > 0 or decision.triggered_rules:
            self.ledger.append(
                day=snapshot.day,
                account_id=account.ips.account_id,
                event_type="COMPLIANCE_DECISION",
                payload={
                    "status": decision.status.value,
                    "original_orders": decision.original_order_count,
                    "approved_orders": decision.approved_order_count,
                    "rules": list(decision.triggered_rules),
                },
            )

        if not approved_orders:
            return []

        nav_pre = account.nav(snapshot.prices)
        executed: List[ExecutedTrade] = []
        total_tx_cost = ZERO

        # Strictly execute SELLs before BUYs so proceeds settle before purchases
        ordered = sorted(approved_orders, key=lambda o: 0 if o.side == OrderSide.SELL else 1)

        for order in ordered:
            avail_liq = remaining_daily_liquidity.get(order.asset_id, ZERO)
            if order.units > avail_liq:
                raise RuntimeError(
                    f"INV-07 VIOLATION: Double-allocation detected for {order.asset_id} "
                    f"(requested {order.units}, available {avail_liq})"
                )

            price = snapshot.prices[order.asset_id]
            asset = self.asset_map[order.asset_id]
            cost_rate = (Decimal(str(asset.spread_bps)) + BROKERAGE_BPS) / Decimal("10000")
            notional = (order.units * price).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
            tx_cost = (notional * cost_rate).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)

            if order.side == OrderSide.SELL:
                held = account.holdings.get(order.asset_id, ZERO)
                if order.units > held:
                    raise RuntimeError(
                        f"INV-01 VIOLATION: Short-sell attempted on {order.asset_id} in {account.ips.account_id}"
                    )
                account.holdings[order.asset_id] = held - order.units
                if account.holdings[order.asset_id] == ZERO:
                    del account.holdings[order.asset_id]
                account.cash = (account.cash + notional - tx_cost).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
            else:
                total_debit = notional + tx_cost
                if total_debit > account.cash:
                    raise RuntimeError(
                        f"INV-01 VIOLATION: Negative cash prevented in {account.ips.account_id} "
                        f"(cash={account.cash}, debit={total_debit})"
                    )
                account.cash = (account.cash - total_debit).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
                account.holdings[order.asset_id] = account.holdings.get(order.asset_id, ZERO) + order.units

            remaining_daily_liquidity[order.asset_id] = avail_liq - order.units
            total_tx_cost += tx_cost
            account.cumulative_tx_costs += tx_cost
            account.trades_executed += 1

            trade = ExecutedTrade(
                idempotency_key=order.idempotency_key,
                day=snapshot.day,
                account_id=order.account_id,
                asset_id=order.asset_id,
                side=order.side,
                units=order.units,
                execution_price=price,
                notional=notional,
                tx_cost=tx_cost,
                reason=order.reason,
            )
            executed.append(trade)
            self.ledger.append(
                day=snapshot.day,
                account_id=order.account_id,
                event_type="TRADE_EXECUTED",
                payload={
                    "idempotency_key": trade.idempotency_key,
                    "asset_id": trade.asset_id,
                    "side": trade.side.value,
                    "units": str(trade.units),
                    "price": str(trade.execution_price),
                    "notional": str(trade.notional),
                    "tx_cost": str(trade.tx_cost),
                    "reason": trade.reason,
                },
            )

        # INV-08: Verify exact accounting conservation (NAV_post == NAV_pre - TxCosts within rounding epsilon)
        nav_post = account.nav(snapshot.prices)
        expected_nav = (nav_pre - total_tx_cost).quantize(QUANT_MONEY, rounding=ROUND_HALF_EVEN)
        discrepancy = abs(nav_post - expected_nav)
        if discrepancy > Decimal("0.05"):
            raise RuntimeError(
                f"INV-08 VIOLATION: NAV conservation failed for {account.ips.account_id} on day {snapshot.day} "
                f"(pre={nav_pre}, tx_cost={total_tx_cost}, post={nav_post}, diff={discrepancy})"
            )

        return executed
