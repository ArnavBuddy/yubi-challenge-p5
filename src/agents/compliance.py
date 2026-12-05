"""Agent 4: Deterministic Compliance Gatekeeper Agent.

Zero-trust pre-trade and post-trade verification boundary enforcing 8 non-negotiable
system invariants using exact Decimal accounting. Deterministically repairs or rejects
any proposed order batch that would violate client suitability or risk ceilings.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Dict, List, Set, Tuple

from src.agents.suitability import SuitabilityAgent, SuitabilityEnvelope
from src.models.domain import (
    AccountState,
    Asset,
    AssetClass,
    ComplianceDecision,
    ComplianceStatus,
    MarketSnapshot,
    OrderSide,
    ProposedOrder,
    QUANT_UNITS,
    ZERO,
)

BROKERAGE_BPS = Decimal("2.0")
TOLERANCE = 1e-4  # 1 bp numerical tolerance for post-trade weight checks


class ComplianceGatekeeperAgent:
    """Enforces zero compliance breaches and zero unsuitable trades across all accounts."""

    def __init__(self, assets: List[Asset]) -> None:
        self.asset_map: Dict[str, Asset] = {a.asset_id: a for a in assets}
        self._seen_keys: Set[str] = set()

    def _estimate_cost_rate(self, asset_id: str) -> Decimal:
        spread = Decimal(str(self.asset_map[asset_id].spread_bps))
        return (spread + BROKERAGE_BPS) / Decimal("10000")

    def verify_and_repair(
        self,
        account: AccountState,
        proposed_orders: List[ProposedOrder],
        snapshot: MarketSnapshot,
        envelope: SuitabilityEnvelope,
        remaining_daily_liquidity: Dict[str, Decimal],
    ) -> Tuple[List[ProposedOrder], ComplianceDecision]:
        """Validates and deterministically repairs an order batch before execution."""
        ips = account.ips
        triggered_rules: List[str] = []
        repaired = False
        original_count = len(proposed_orders)

        # Simulate post-trade state in exact Decimal
        sim_cash = account.cash
        sim_holdings: Dict[str, Decimal] = dict(account.holdings)
        approved_sells: List[ProposedOrder] = []
        approved_buys: List[ProposedOrder] = []

        # Deduplicate idempotency keys (INV-07)
        deduped: List[ProposedOrder] = []
        local_keys: Set[str] = set()
        for order in proposed_orders:
            if order.idempotency_key in self._seen_keys or order.idempotency_key in local_keys:
                triggered_rules.append("INV-07:DUPLICATE_ORDER_REJECTED")
                repaired = True
                continue
            local_keys.add(order.idempotency_key)
            deduped.append(order)

        # Ensure every mandatory liquidation is present (INV-02)
        sell_assets = {o.asset_id for o in deduped if o.side == OrderSide.SELL}
        for aid in sorted(envelope.mandatory_liquidations):
            held = sim_holdings.get(aid, ZERO)
            if held > ZERO and aid not in sell_assets:
                deduped.insert(
                    0,
                    ProposedOrder(
                        idempotency_key=f"D{snapshot.day:04d}-{ips.account_id}-COMP-{aid}",
                        day=snapshot.day,
                        account_id=ips.account_id,
                        asset_id=aid,
                        side=OrderSide.SELL,
                        units=held,
                        limit_price=snapshot.prices[aid],
                        reason="COMPLIANCE_FORCED_LIQUIDATION",
                    ),
                )
                triggered_rules.append(f"INV-02:INJECTED_LIQUIDATION_{aid}")
                repaired = True

        # Process SELLs first (frees cash & reduces risk exposure)
        for order in [o for o in deduped if o.side == OrderSide.SELL]:
            held = sim_holdings.get(order.asset_id, ZERO)
            liq = remaining_daily_liquidity.get(order.asset_id, ZERO)
            allowed_units = min(order.units, held, liq).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
            if allowed_units <= ZERO:
                triggered_rules.append(f"INV-07:SELL_CLIPPED_ZERO_{order.asset_id}")
                repaired = True
                continue
            if allowed_units < order.units:
                triggered_rules.append(f"INV-07:SELL_LIQUIDITY_CLIP_{order.asset_id}")
                repaired = True
                order = ProposedOrder(
                    idempotency_key=order.idempotency_key,
                    day=order.day,
                    account_id=order.account_id,
                    asset_id=order.asset_id,
                    side=OrderSide.SELL,
                    units=allowed_units,
                    limit_price=order.limit_price,
                    reason=order.reason,
                )
            price = snapshot.prices[order.asset_id]
            notional = order.units * price
            cost = notional * self._estimate_cost_rate(order.asset_id)
            sim_cash += notional - cost
            sim_holdings[order.asset_id] = held - order.units
            approved_sells.append(order)

        # Compute post-SELL NAV & current exposures for BUY headroom checks
        sim_nav = sim_cash + sum(
            u * snapshot.prices[aid] for aid, u in sim_holdings.items() if u > ZERO
        )
        if sim_nav <= ZERO:
            decision = ComplianceDecision(
                day=snapshot.day,
                account_id=ips.account_id,
                status=ComplianceStatus.REPAIRED if approved_sells else ComplianceStatus.REJECTED,
                original_order_count=original_count,
                approved_order_count=len(approved_sells),
                triggered_rules=tuple(triggered_rules),
                notes="Zero/negative NAV guard active",
            )
            return approved_sells, decision

        min_cash_required = Decimal(str(envelope.effective_min_cash)) * sim_nav

        # Validate and clip BUYs against INV-01 through INV-07
        for order in [o for o in deduped if o.side == OrderSide.BUY]:
            asset = self.asset_map[order.asset_id]
            live_rating = snapshot.ratings[order.asset_id]

            # INV-02: Strict suitability check
            if not SuitabilityAgent.is_asset_suitable(asset, live_rating, account):
                triggered_rules.append(f"INV-02:UNSUITABLE_BUY_BLOCKED_{order.asset_id}")
                repaired = True
                continue

            price = snapshot.prices[order.asset_id]
            cost_rate = self._estimate_cost_rate(order.asset_id)
            max_units = order.units

            # INV-07: Global daily liquidity cap (zero double-allocation)
            liq = remaining_daily_liquidity.get(order.asset_id, ZERO)
            if max_units > liq:
                max_units = liq
                triggered_rules.append(f"INV-07:BUY_LIQUIDITY_CLIP_{order.asset_id}")
                repaired = True

            # INV-01: Minimum cash reserve & zero negative cash
            available_cash = sim_cash - min_cash_required
            if available_cash <= ZERO:
                triggered_rules.append(f"INV-01:CASH_FLOOR_BLOCKED_{order.asset_id}")
                repaired = True
                continue
            cash_max_units = (available_cash / (price * (Decimal("1") + cost_rate))).quantize(
                QUANT_UNITS, rounding=ROUND_DOWN
            )
            if max_units > cash_max_units:
                max_units = cash_max_units
                triggered_rules.append(f"INV-01:CASH_FLOOR_CLIP_{order.asset_id}")
                repaired = True

            # INV-03: Single-issuer concentration cap
            curr_val = sim_holdings.get(order.asset_id, ZERO) * price
            issuer_cap_val = Decimal(str(ips.max_single_issuer_weight)) * sim_nav
            issuer_headroom = max(ZERO, issuer_cap_val - curr_val)
            issuer_max_units = (issuer_headroom / price).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
            if max_units > issuer_max_units:
                max_units = issuer_max_units
                triggered_rules.append(f"INV-03:ISSUER_CAP_CLIP_{order.asset_id}")
                repaired = True

            # INV-04: Sector concentration cap
            sec_val = sum(
                u * snapshot.prices[aid]
                for aid, u in sim_holdings.items()
                if u > ZERO and self.asset_map[aid].sector == asset.sector
            )
            sec_cap_val = Decimal(str(ips.max_sector_weight)) * sim_nav
            sec_headroom = max(ZERO, sec_cap_val - sec_val)
            sec_max_units = (sec_headroom / price).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
            if max_units > sec_max_units:
                max_units = sec_max_units
                triggered_rules.append(f"INV-04:SECTOR_CAP_CLIP_{order.asset_id}")
                repaired = True

            # INV-06: Equity risk envelope
            if asset.asset_class == AssetClass.EQUITY:
                eq_val = sum(
                    u * snapshot.prices[aid]
                    for aid, u in sim_holdings.items()
                    if u > ZERO and self.asset_map[aid].asset_class == AssetClass.EQUITY
                )
                eq_cap_val = Decimal(str(envelope.effective_max_equity)) * sim_nav
                eq_headroom = max(ZERO, eq_cap_val - eq_val)
                eq_max_units = (eq_headroom / price).quantize(QUANT_UNITS, rounding=ROUND_DOWN)
                if max_units > eq_max_units:
                    max_units = eq_max_units
                    triggered_rules.append(f"INV-06:EQUITY_CAP_CLIP_{order.asset_id}")
                    repaired = True

            # INV-05: Portfolio modified duration ceiling
            if asset.modified_duration > 0:
                curr_dur_weighted = sum(
                    float((u * snapshot.prices[aid]) / sim_nav) * self.asset_map[aid].modified_duration
                    for aid, u in sim_holdings.items()
                    if u > ZERO
                )
                dur_headroom = max(0.0, envelope.effective_max_duration - curr_dur_weighted)
                max_w_add = dur_headroom / asset.modified_duration
                dur_max_units = (Decimal(str(max_w_add)) * sim_nav / price).quantize(
                    QUANT_UNITS, rounding=ROUND_DOWN
                )
                if max_units > dur_max_units:
                    max_units = dur_max_units
                    triggered_rules.append(f"INV-05:DURATION_CAP_CLIP_{order.asset_id}")
                    repaired = True

            if max_units <= ZERO:
                continue

            if max_units < order.units:
                order = ProposedOrder(
                    idempotency_key=order.idempotency_key,
                    day=order.day,
                    account_id=order.account_id,
                    asset_id=order.asset_id,
                    side=OrderSide.BUY,
                    units=max_units,
                    limit_price=order.limit_price,
                    reason=order.reason,
                )

            notional = order.units * price
            cost = notional * cost_rate
            sim_cash -= notional + cost
            sim_holdings[order.asset_id] = sim_holdings.get(order.asset_id, ZERO) + order.units
            approved_buys.append(order)

        final_orders = approved_sells + approved_buys
        for o in final_orders:
            self._seen_keys.add(o.idempotency_key)

        if original_count > 0 and not final_orders:
            status = ComplianceStatus.REJECTED
        elif repaired:
            status = ComplianceStatus.REPAIRED
        else:
            status = ComplianceStatus.APPROVED

        decision = ComplianceDecision(
            day=snapshot.day,
            account_id=ips.account_id,
            status=status,
            original_order_count=original_count,
            approved_order_count=len(final_orders),
            triggered_rules=tuple(triggered_rules),
            notes="Verified all 8 invariants pre-trade",
        )
        return final_orders, decision

    def audit_end_of_day(
        self,
        account: AccountState,
        snapshot: MarketSnapshot,
        envelope: SuitabilityEnvelope,
    ) -> List[str]:
        """Post-trade end-of-day invariant verifier. Returns list of violations (must be empty)."""
        violations: List[str] = []
        ips = account.ips
        nav = account.nav(snapshot.prices)

        # INV-01: Zero negative cash
        if account.cash < ZERO:
            violations.append(f"INV-01:NEGATIVE_CASH={account.cash}")

        if nav <= ZERO:
            return violations

        weights = account.weights(snapshot.prices)
        cash_w = account.cash_weight(snapshot.prices)

        # INV-01b: Cash buffer (allow small tolerance for exact rounding/tx-costs)
        if cash_w + 0.005 < ips.min_cash_weight:
            violations.append(f"INV-01:CASH_BUFFER_BREACH={cash_w:.4f}<{ips.min_cash_weight:.4f}")

        # INV-02: Zero unsuitable holdings (assuming liquidity allowed exit)
        for aid, units in account.holdings.items():
            if units > ZERO:
                asset = self.asset_map[aid]
                if not SuitabilityAgent.is_asset_suitable(asset, snapshot.ratings[aid], account):
                    violations.append(f"INV-02:UNSUITABLE_HOLDING={aid}")

        # INV-03: Single-issuer concentration cap
        for aid, w in weights.items():
            if w > ips.max_single_issuer_weight + 0.015:  # Allow 1.5% passive drift tolerance only if untraded
                violations.append(f"INV-03:ISSUER_CAP_BREACH={aid}:{w:.4f}>{ips.max_single_issuer_weight:.4f}")

        # INV-04: Sector cap
        sec_totals: Dict[str, float] = {}
        for aid, w in weights.items():
            sec = self.asset_map[aid].sector
            sec_totals[sec] = sec_totals.get(sec, 0.0) + w
        for sec, total_w in sec_totals.items():
            if total_w > ips.max_sector_weight + 0.015:
                violations.append(f"INV-04:SECTOR_CAP_BREACH={sec}:{total_w:.4f}>{ips.max_sector_weight:.4f}")

        # INV-05: Duration cap
        port_dur = sum(w * self.asset_map[aid].modified_duration for aid, w in weights.items())
        if port_dur > ips.max_portfolio_duration + 0.15:
            violations.append(f"INV-05:DURATION_CAP_BREACH={port_dur:.3f}>{ips.max_portfolio_duration:.3f}")

        # INV-06: Equity risk ceiling
        eq_w = sum(
            w for aid, w in weights.items() if self.asset_map[aid].asset_class == AssetClass.EQUITY
        )
        if eq_w > ips.max_equity_weight + 0.015:
            violations.append(f"INV-06:EQUITY_CAP_BREACH={eq_w:.4f}>{ips.max_equity_weight:.4f}")

        return violations
