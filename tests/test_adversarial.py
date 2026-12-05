"""Adversarial stress tests: credit downgrades, flash crashes, liquidity double-allocation, and withdrawals."""

from __future__ import annotations

import unittest
from decimal import Decimal

from src.agents.compliance import ComplianceGatekeeperAgent
from src.agents.execution import ExecutionLedgerAgent
from src.agents.market_regime import MarketRegimeAgent
from src.agents.suitability import SuitabilityAgent
from src.models.domain import (
    AccountState,
    AssetClass,
    ClientIPS,
    CreditRating,
    MarketSnapshot,
    OrderSide,
    ProposedOrder,
    RiskProfile,
    ZERO,
    d_money,
    d_units,
)
from src.models.ledger import ImmutableAuditLedger
from src.simulation.market_engine import MarketSimulationEngine
from src.simulation.orchestrator import MultiAgentOrchestrator
from src.simulation.universe import build_default_universe


class TestAdversarialScenarios(unittest.TestCase):
    def _make_conservative_account(self, acc_id: str = "ACC-CONS-1") -> AccountState:
        ips = ClientIPS(
            account_id=acc_id,
            client_name="Conservative Test",
            risk_profile=RiskProfile.CONSERVATIVE,
            risk_aversion=8.0,
            min_credit_rating=CreditRating.AA,
            allowed_asset_classes={
                AssetClass.SOVEREIGN_BOND,
                AssetClass.CORPORATE_BOND,
                AssetClass.MONEY_MARKET,
            },
            restricted_sectors={"ENERGY"},
            max_equity_weight=0.0,
            max_single_issuer_weight=0.25,
            max_sector_weight=0.45,
            max_portfolio_duration=4.0,
            min_cash_weight=0.08,
            max_drawdown_limit=0.06,
        )
        return AccountState(ips=ips, cash=d_money(2_000_000), high_water_mark=d_money(2_000_000))

    def test_credit_downgrade_triggers_immediate_mandatory_liquidation(self) -> None:
        """If an AA bond is downgraded to BB mid-horizon, Conservative accounts must exit to 0 units."""
        assets = build_default_universe()
        acc = self._make_conservative_account()
        # Seed account with 200 units of CORP_NBFC_AA
        acc.holdings["CORP_NBFC_AA"] = d_units(200)
        acc.cash = d_money(1_800_000)

        market = MarketSimulationEngine(assets=assets, days=15, seed=99, enable_adversarial_shocks=False)
        snaps = market.generate_snapshots()

        # Inject sudden AA -> BB downgrade on Day 5
        downgraded_snaps = []
        for s in snaps:
            new_ratings = dict(s.ratings)
            shocks = list(s.shock_events)
            if s.day >= 5:
                new_ratings["CORP_NBFC_AA"] = CreditRating.BB
                if s.day == 5:
                    shocks.append("CREDIT_DOWNGRADE:CORP_NBFC_AA->BB")
            downgraded_snaps.append(
                MarketSnapshot(
                    day=s.day,
                    prices=s.prices,
                    returns=s.returns,
                    ratings=new_ratings,
                    yield_10y=s.yield_10y,
                    shock_events=tuple(shocks),
                )
            )

        res = MultiAgentOrchestrator(assets, [acc], downgraded_snaps).run()
        self.assertEqual(res.total_compliance_breaches, 0)
        self.assertEqual(acc.holdings.get("CORP_NBFC_AA", ZERO), ZERO)

    def test_zero_double_allocation_under_liquidity_contention(self) -> None:
        """Two accounts competing for >100% of daily liquidity must never exceed the pool cap."""
        assets = build_default_universe()
        acc1 = self._make_conservative_account("ACC-A")
        acc2 = self._make_conservative_account("ACC-B")
        acc1.cash = d_money(10_000_000)
        acc2.cash = d_money(10_000_000)

        snap = MarketSimulationEngine(assets=assets, days=2, seed=5).generate_snapshots()[0]
        regime = MarketRegimeAgent(assets).observe(snap)
        suit = SuitabilityAgent(assets)
        gate = ComplianceGatekeeperAgent(assets)
        ledger = ImmutableAuditLedger()
        exec_agent = ExecutionLedgerAgent(assets, ledger)

        # Restrict daily liquidity of CORP_BANK_AAA to exactly 1000 units
        liq_pool = {a.asset_id: a.daily_liquidity_cap for a in assets}
        liq_pool["CORP_BANK_AAA"] = d_units(1000)

        order1 = ProposedOrder("K1", 0, "ACC-A", "CORP_BANK_AAA", OrderSide.BUY, d_units(800), snap.prices["CORP_BANK_AAA"], "TEST")
        order2 = ProposedOrder("K2", 0, "ACC-B", "CORP_BANK_AAA", OrderSide.BUY, d_units(800), snap.prices["CORP_BANK_AAA"], "TEST")

        env1 = suit.evaluate(acc1, snap, regime)
        app1, dec1 = gate.verify_and_repair(acc1, [order1], snap, env1, liq_pool)
        t1 = exec_agent.execute_batch(acc1, app1, dec1, snap, liq_pool)

        env2 = suit.evaluate(acc2, snap, regime)
        app2, dec2 = gate.verify_and_repair(acc2, [order2], snap, env2, liq_pool)
        t2 = exec_agent.execute_batch(acc2, app2, dec2, snap, liq_pool)

        total_allocated = sum((t.units for t in t1 + t2), ZERO)
        self.assertLessEqual(total_allocated, d_units(1000))
        self.assertGreaterEqual(liq_pool["CORP_BANK_AAA"], ZERO)

    def test_drawdown_circuit_breaker_activates_on_crash(self) -> None:
        """Verifies SuitabilityAgent halves equity ceiling when drawdown hits 70% of max limit."""
        assets = build_default_universe()
        ips = ClientIPS(
            account_id="ACC-GRW",
            client_name="Growth Client",
            risk_profile=RiskProfile.GROWTH,
            risk_aversion=2.5,
            min_credit_rating=CreditRating.BBB,
            allowed_asset_classes={AssetClass.EQUITY, AssetClass.SOVEREIGN_BOND, AssetClass.MONEY_MARKET},
            restricted_sectors=set(),
            max_equity_weight=0.60,
            max_single_issuer_weight=0.30,
            max_sector_weight=0.50,
            max_portfolio_duration=6.0,
            min_cash_weight=0.05,
            max_drawdown_limit=0.10,
        )
        # HWM = 1,000,000; current NAV = 910,000 -> 9% drawdown (>= 70% of 10% limit)
        acc = AccountState(ips=ips, cash=d_money(910_000), high_water_mark=d_money(1_000_000))
        snap = MarketSimulationEngine(assets=assets, days=2, seed=11).generate_snapshots()[0]
        signal = MarketRegimeAgent(assets).observe(snap)
        env = SuitabilityAgent(assets).evaluate(acc, snap, signal)

        self.assertTrue(env.circuit_breaker_active)
        self.assertAlmostEqual(env.effective_max_equity, 0.30, places=4)

    def test_large_withdrawal_shock_never_causes_negative_cash(self) -> None:
        """A sudden 20% NAV redemption must liquidate holdings pro-rata without overdraft."""
        assets = build_default_universe()
        acc = self._make_conservative_account("ACC-WDR")
        snaps = MarketSimulationEngine(assets=assets, days=20, seed=17, enable_adversarial_shocks=False).generate_snapshots()
        cashflows = {(10, "ACC-WDR"): -0.20}

        res = MultiAgentOrchestrator(assets, [acc], snaps, cashflows).run()
        self.assertEqual(res.total_compliance_breaches, 0)
        self.assertGreaterEqual(acc.cash, ZERO)
        self.assertGreater(acc.cumulative_outflows, ZERO)


if __name__ == "__main__":
    unittest.main()
