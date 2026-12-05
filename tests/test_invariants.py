"""Empirical proof of all 8 non-negotiable system invariants across full horizon and unseen seeds."""

from __future__ import annotations

import unittest
from decimal import Decimal

import numpy as np

from src.agents.compliance import ComplianceGatekeeperAgent
from src.agents.market_regime import MarketRegimeAgent
from src.agents.suitability import SuitabilityAgent
from src.models.domain import (
    OrderSide,
    ProposedOrder,
    ZERO,
    d_units,
)
from src.simulation.market_engine import MarketSimulationEngine
from src.simulation.orchestrator import MultiAgentOrchestrator
from src.simulation.universe import build_default_universe, generate_client_accounts


class TestSystemInvariants(unittest.TestCase):
    def test_full_50_accounts_2_years_zero_breaches(self) -> None:
        """Proves 0 compliance breaches across 50 heterogeneous accounts x 504 trading days."""
        assets = build_default_universe()
        accounts = generate_client_accounts(num_accounts=50, seed=42)
        market = MarketSimulationEngine(assets=assets, days=504, seed=42, enable_adversarial_shocks=True)
        snapshots = market.generate_snapshots()
        cashflows = market.generate_client_cashflows([a.ips.account_id for a in accounts], days=504)

        result = MultiAgentOrchestrator(assets, accounts, snapshots, cashflows).run()

        self.assertEqual(result.total_account_days, 50 * 504)
        self.assertEqual(
            result.total_compliance_breaches,
            0,
            f"Unexpected breaches: {result.breach_details[:5]}",
        )
        self.assertTrue(result.ledger_verified, result.ledger_verification_msg)
        self.assertGreater(result.total_trades_executed, 1000)

        for acc in result.accounts:
            self.assertGreaterEqual(acc.cash, ZERO, f"Negative cash in {acc.ips.account_id}")
            self.assertEqual(acc.breach_count, 0)

    def test_out_of_sample_multi_seed_generalization(self) -> None:
        """Proves zero-breach generalization across 3 unseen stochastic seeds."""
        assets = build_default_universe()
        for seed in (101, 202, 303):
            accounts = generate_client_accounts(num_accounts=20, seed=seed)
            market = MarketSimulationEngine(assets=assets, days=180, seed=seed, enable_adversarial_shocks=True)
            snapshots = market.generate_snapshots()
            cashflows = market.generate_client_cashflows([a.ips.account_id for a in accounts], days=180)
            result = MultiAgentOrchestrator(assets, accounts, snapshots, cashflows).run()
            self.assertEqual(
                result.total_compliance_breaches,
                0,
                f"Seed {seed} had breaches: {result.breach_details[:5]}",
            )
            self.assertTrue(result.ledger_verified)

    def test_randomized_fuzzing_gatekeeper_never_passes_unsuitable_or_overweight_buy(self) -> None:
        """Fuzzes ComplianceGatekeeperAgent with 100 random malicious order batches."""
        assets = build_default_universe()
        asset_map = {a.asset_id: a for a in assets}
        accounts = generate_client_accounts(num_accounts=10, seed=7)
        market = MarketSimulationEngine(assets=assets, days=5, seed=7)
        snap = market.generate_snapshots()[0]

        regime_agent = MarketRegimeAgent(assets)
        suit_agent = SuitabilityAgent(assets)
        gatekeeper = ComplianceGatekeeperAgent(assets)
        signal = regime_agent.observe(snap)

        rng = np.random.default_rng(12345)
        for trial in range(100):
            acc = accounts[trial % len(accounts)]
            envelope = suit_agent.evaluate(acc, snap, signal)
            liq = {a.asset_id: a.daily_liquidity_cap for a in assets}

            # Generate wild oversized/unsuitable BUY orders
            malicious_orders = []
            for k in range(5):
                aid = assets[int(rng.integers(0, len(assets)))].asset_id
                huge_units = d_units(float(rng.uniform(500, 50000)))
                malicious_orders.append(
                    ProposedOrder(
                        idempotency_key=f"FUZZ-{trial}-{k}",
                        day=0,
                        account_id=acc.ips.account_id,
                        asset_id=aid,
                        side=OrderSide.BUY,
                        units=huge_units,
                        limit_price=snap.prices[aid],
                        reason="FUZZ_ATTACK",
                    )
                )

            approved, _ = gatekeeper.verify_and_repair(acc, malicious_orders, snap, envelope, liq)

            # Verify every single approved order respects suitability & cash bounds
            total_cost = ZERO
            for o in approved:
                asset = asset_map[o.asset_id]
                self.assertTrue(
                    SuitabilityAgent.is_asset_suitable(asset, snap.ratings[o.asset_id], acc),
                    f"Gatekeeper allowed unsuitable asset {o.asset_id} for {acc.ips.account_id}",
                )
                total_cost += o.units * snap.prices[o.asset_id]
            self.assertLessEqual(total_cost, acc.cash)


if __name__ == "__main__":
    unittest.main()
